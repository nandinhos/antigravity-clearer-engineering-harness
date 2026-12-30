#!/usr/bin/env python3
# ==============================================================================
# ceh_output_filter.py — Truncamento UTF-8 Head-Tail, Spill Seguro e Error-Hydrate
# ==============================================================================
"""
Biblioteca e CLI para reduzir saída inline de testes preservando o início (erro
raiz) e o fim (resumo), gravando spill integral com permissão 0600 e anexando
contexto ±2 linhas de arquivos-fonte seguros dentro de `cwd`.

Invariantes:
- Nunca modifica o log bruto original (ex.: `.ceh/last-ci-run.log`).
- Cortes UTF-8 sempre válidos em fronteiras de codepoint.
- Spill com verificação `lstat`, `st_uid == os.getuid()`, `O_NOFOLLOW` e `0o600`.
- `hydrate_error_context` bloqueia paths fora de `cwd`, binários e segredos.
- Zero dependências externas (Python 3.9+ stdlib).
"""

from __future__ import annotations

import argparse
import datetime
import os
import re
import secrets
import stat
import sys
import time
from pathlib import Path
from typing import Optional

DEFAULT_INLINE_MAX_BYTES = 8_800
MIN_INLINE_MAX_BYTES = 500
SPILL_MAX_FILE_BYTES = 2 * 1024 * 1024
SPILL_MAX_FILES = 20
SPILL_TTL_SECONDS = 86_400
MAX_HYDRATE_SITES = 3
HYDRATE_RADIUS = 2
MAX_SOURCE_BYTES = 512 * 1024

_LABEL_CLEAN_RE = re.compile(r"[^A-Za-z0-9_-]+")
_EXISTING_FRAME_RE = re.compile(r"(?m)(?:^\s*>?\s*\d+\s*\||^\s*-->\s+\S+:\d+:\d+)")
_TS_ERROR_RE = re.compile(r"([^\s():\"']+)\((\d+),\d+\):\s*error\b")
_PY_TRACE_RE = re.compile(r'File\s+"([^"]+)",\s+line\s+(\d+)')
_COLON_ERR_RE = re.compile(
    r"(?im)(?:error|fail|exception|traceback|at\s+).*?"
    r"(?<![A-Za-z0-9_./-])([A-Za-z0-9_./-]+\.[A-Za-z0-9]{1,8}):(\d+)(?::\d+)?"
)
_COLON_START_RE = re.compile(
    r"(?m)^\s*(?:-->\s*)?([A-Za-z0-9_./-]+\.[A-Za-z0-9]{1,8}):(\d+)(?::\d+)?\b"
)

_SENSITIVE_EXACT = frozenset({".env", ".npmrc", ".netrc"})
_SENSITIVE_PREFIXES = (".env.", "id_rsa", "id_ed25519")
_SENSITIVE_SUFFIXES = (".pem", ".key", ".p12", ".pfx")


def slice_utf8_head(text: str, max_bytes: int) -> str:
    """Retorna prefixo de `text` com no máximo `max_bytes` bytes UTF-8 válidos."""
    if max_bytes <= 0 or not text:
        return ""
    raw = text.encode("utf-8")
    if len(raw) <= max_bytes:
        return text
    return raw[:max_bytes].decode("utf-8", errors="ignore")


def slice_utf8_tail(text: str, max_bytes: int) -> str:
    """Retorna sufixo de `text` com no máximo `max_bytes` bytes UTF-8 válidos."""
    if max_bytes <= 0 or not text:
        return ""
    raw = text.encode("utf-8")
    if len(raw) <= max_bytes:
        return text
    start = len(raw) - max_bytes
    while start < len(raw) and (raw[start] & 0xC0) == 0x80:
        start += 1
    return raw[start:].decode("utf-8", errors="strict")


def water_fill_budgets(needs: list[int], total: int) -> list[int]:
    """Distribui `total` bytes de forma justa usando water-filling."""
    count = len(needs)
    if count == 0:
        return []
    safe_needs = [max(0, int(n)) for n in needs]
    if total <= 0:
        return [0] * count
    if sum(safe_needs) <= total:
        return safe_needs

    alloc = [0] * count
    remaining = int(total)
    active = [i for i, n in enumerate(safe_needs) if n > 0]

    while active and remaining > 0:
        share = remaining // len(active)
        if share == 0:
            for idx in active:
                if remaining <= 0:
                    break
                alloc[idx] += 1
                remaining -= 1
            break
        satisfied = [i for i in active if safe_needs[i] <= share]
        if not satisfied:
            for idx in active:
                alloc[idx] += share
                remaining -= share
            for idx in active:
                if remaining <= 0:
                    break
                if alloc[idx] < safe_needs[idx]:
                    alloc[idx] += 1
                    remaining -= 1
            break
        for idx in satisfied:
            alloc[idx] = safe_needs[idx]
            remaining -= safe_needs[idx]
        active = [i for i in active if safe_needs[i] > share]
    return alloc


def truncate_head_tail(text: str, max_bytes: int) -> tuple[str, bool]:
    """Trunca texto preservando início e fim dentro de `max_bytes` bytes UTF-8."""
    raw = text.encode("utf-8")
    if max_bytes <= 0:
        return "", bool(raw)
    if len(raw) <= max_bytes:
        return text, False

    placeholder = "\n... [truncated 0 bytes] ...\n"
    if max_bytes <= len(placeholder.encode("utf-8")) + 4:
        return slice_utf8_head(text, max_bytes), True

    # Ajusta espaço do marcador contando os dígitos reais de bytes omitidos.
    omitted_est = len(raw) - max_bytes
    marker = f"\n... [truncated {omitted_est} bytes] ...\n"
    available = max_bytes - len(marker.encode("utf-8"))
    head_budget = (available * 4) // 10
    tail_budget = available - head_budget
    head = slice_utf8_head(text, head_budget)
    tail = slice_utf8_tail(text, tail_budget)

    actual_omitted = max(0, len(raw) - len(head.encode("utf-8")) - len(tail.encode("utf-8")))
    marker = f"\n... [truncated {actual_omitted} bytes] ...\n"
    combined = head + marker + tail

    while len(combined.encode("utf-8")) > max_bytes:
        overflow = len(combined.encode("utf-8")) - max_bytes
        if len(head.encode("utf-8")) >= len(tail.encode("utf-8")):
            head = slice_utf8_head(head, max(0, len(head.encode("utf-8")) - overflow))
        else:
            tail = slice_utf8_tail(tail, max(0, len(tail.encode("utf-8")) - overflow))
        actual_omitted = max(0, len(raw) - len(head.encode("utf-8")) - len(tail.encode("utf-8")))
        marker = f"\n... [truncated {actual_omitted} bytes] ...\n"
        combined = head + marker + tail

    return combined, True


def _ensure_safe_dir(path: Path) -> bool:
    """Cria ou valida diretório sem symlink e pertencente ao usuário atual."""
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        try:
            path.mkdir(parents=False, exist_ok=True, mode=0o700)
            st = os.lstat(path)
        except OSError:
            return False
    except OSError:
        return False
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode):
        return False
    if hasattr(os, "getuid") and st.st_uid != os.getuid():
        return False
    return True


def _ensure_safe_cache_tree(base_dir: Path) -> Optional[Path]:
    """Valida/cria hierarquia até `base_dir/spills` evitando symlinks em segmentos criados."""
    missing: list[Path] = []
    cur = base_dir
    while not cur.exists() and not cur.is_symlink():
        missing.append(cur)
        parent = cur.parent
        if parent == cur:
            return None
        cur = parent
    for seg in reversed(missing):
        if not _ensure_safe_dir(seg):
            return None
    if not _ensure_safe_dir(base_dir):
        return None
    spills_dir = base_dir / "spills"
    if not _ensure_safe_dir(spills_dir):
        return None
    return spills_dir


def _prune_spills(spills_dir: Path) -> None:
    """Aplica TTL (24h) e rotação FIFO mantendo espaço para um novo arquivo (<= 20)."""
    now = time.time()
    uid = os.getuid() if hasattr(os, "getuid") else None
    regulars: list[tuple[float, str, Path]] = []

    try:
        with os.scandir(spills_dir) as entries:
            for entry in entries:
                if not entry.name.endswith(".log"):
                    continue
                p = Path(entry.path)
                try:
                    st = os.lstat(p)
                except OSError:
                    continue
                if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
                    continue
                if uid is not None and st.st_uid != uid:
                    continue
                if now - st.st_mtime > SPILL_TTL_SECONDS:
                    try:
                        p.unlink()
                    except OSError:
                        pass
                    continue
                regulars.append((st.st_mtime, entry.name, p))
    except OSError:
        return

    regulars.sort(key=lambda item: (item[0], item[1]))
    excess = len(regulars) - (SPILL_MAX_FILES - 1)
    for _, _, old_path in regulars[: max(0, excess)]:
        try:
            old_path.unlink()
        except OSError:
            pass


def write_spill(text: str, label: str, cache_dir: Optional[Path] = None) -> Optional[Path]:
    """Grava saída completa (teto 2 MiB) em `cache/spills/` com O_NOFOLLOW e mode 0600."""
    env_cache = os.environ.get("CEH_CACHE_DIR")
    base_dir = Path(cache_dir) if cache_dir is not None else (
        Path(env_cache) if env_cache else Path.home() / ".gemini" / "cache" / "ceh"
    )
    spills_dir = _ensure_safe_cache_tree(base_dir)
    if spills_dir is None:
        return None

    _prune_spills(spills_dir)

    safe_label = _LABEL_CLEAN_RE.sub("-", label).strip("-")[:32] or "output"
    ts = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    payload, _ = truncate_head_tail(text, SPILL_MAX_FILE_BYTES)

    for _ in range(5):
        rand_hex = secrets.token_hex(4)
        target = spills_dir / f"{ts}-{safe_label}-{os.getpid()}-{rand_hex}.log"
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
        if hasattr(os, "O_NOFOLLOW"):
            flags |= os.O_NOFOLLOW
        try:
            fd = os.open(str(target), flags, 0o600)
        except FileExistsError:
            continue
        except OSError:
            return None
        try:
            if hasattr(os, "fchmod"):
                os.fchmod(fd, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as fp:
                fp.write(payload)
            return target
        except OSError:
            try:
                os.close(fd)
            except OSError:
                pass
            try:
                target.unlink()
            except OSError:
                pass
            return None
    return None


def _is_sensitive_filename(name: str) -> bool:
    low = name.lower()
    if low in _SENSITIVE_EXACT:
        return True
    if low.startswith(_SENSITIVE_PREFIXES):
        return True
    if low.endswith(_SENSITIVE_SUFFIXES):
        return True
    return False


def _extract_error_sites(text: str) -> list[tuple[str, int]]:
    """Extrai até MAX_HYDRATE_SITES pares únicos (arquivo, linha) de mensagens de erro."""
    sites: list[tuple[str, int]] = []
    seen: set[tuple[str, int]] = set()

    for pattern in (_TS_ERROR_RE, _PY_TRACE_RE, _COLON_ERR_RE, _COLON_START_RE):
        for match in pattern.finditer(text):
            raw_path = match.group(1).strip()
            try:
                line_no = int(match.group(2))
            except ValueError:
                continue
            if not raw_path or line_no <= 0 or "\x00" in raw_path:
                continue
            key = (raw_path, line_no)
            if key in seen:
                continue
            seen.add(key)
            sites.append(key)
            if len(sites) >= MAX_HYDRATE_SITES:
                return sites
    return sites


def _read_safe_source_lines(raw_path: str, cwd: Path) -> Optional[tuple[Path, list[str]]]:
    """Lê arquivo-fonte somente se regular, não-binário, não-sensível e dentro de `cwd`."""
    try:
        real_cwd = Path(os.path.realpath(str(cwd)))
        cand = Path(raw_path) if os.path.isabs(raw_path) else (cwd / raw_path)
        if _is_sensitive_filename(cand.name):
            return None
        real_target = Path(os.path.realpath(str(cand)))
        if _is_sensitive_filename(real_target.name):
            return None
        if real_cwd not in real_target.parents:
            return None

        flags = os.O_RDONLY
        if hasattr(os, "O_NOFOLLOW"):
            flags |= os.O_NOFOLLOW
        if hasattr(os, "O_NONBLOCK"):
            flags |= os.O_NONBLOCK
        fd = os.open(str(real_target), flags)
    except OSError:
        return None

    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_size > MAX_SOURCE_BYTES:
            return None
        with os.fdopen(fd, "rb") as fp:
            fd = -1
            raw_bytes = fp.read(MAX_SOURCE_BYTES + 1)
    except OSError:
        return None
    finally:
        if fd >= 0:
            try:
                os.close(fd)
            except OSError:
                pass

    if len(raw_bytes) > MAX_SOURCE_BYTES:
        return None
    if b"\x00" in raw_bytes or raw_bytes.startswith((b"\xff\xfe", b"\xfe\xff")):
        return None
    try:
        rel_display = real_target.relative_to(real_cwd)
    except ValueError:
        return None
    return rel_display, raw_bytes.decode("utf-8", errors="replace").splitlines()


def hydrate_error_context(text: str, cwd: Path, max_extra_bytes: int) -> str:
    """Anexa snippets ±2 linhas dos locais de erro seguros dentro de `cwd`."""
    if not text or max_extra_bytes <= 0:
        return ""
    if _EXISTING_FRAME_RE.search(text):
        return ""

    sites = _extract_error_sites(text)
    if not sites:
        return ""

    blocks: list[str] = []
    for raw_path, line_no in sites:
        loaded = _read_safe_source_lines(raw_path, cwd)
        if loaded is None:
            continue
        rel_display, src_lines = loaded
        if line_no > len(src_lines):
            continue
        start = max(1, line_no - HYDRATE_RADIUS)
        end = min(len(src_lines), line_no + HYDRATE_RADIUS)
        width = len(str(end))
        snippet = [f"[context] {rel_display}:{line_no}"]
        for idx in range(start, end + 1):
            marker = ">" if idx == line_no else " "
            snippet.append(f"  {marker} {idx:>{width}} | {src_lines[idx - 1]}")
        blocks.append("\n".join(snippet))

    if not blocks:
        return ""

    needs = [len(b.encode("utf-8")) for b in blocks]
    sep_bytes = max(0, (len(blocks) - 1) * 2)
    budgets = water_fill_budgets(needs, max(0, max_extra_bytes - sep_bytes))
    rendered = [slice_utf8_head(b, bud) for b, bud in zip(blocks, budgets) if bud > 0]
    joined = "\n\n".join(r for r in rendered if r)
    if len(joined.encode("utf-8")) > max_extra_bytes:
        return slice_utf8_head(joined, max_extra_bytes)
    return joined


def _resolve_max_bytes(cli_value: Optional[int]) -> int:
    if cli_value is not None:
        return max(MIN_INLINE_MAX_BYTES, cli_value)
    raw = os.environ.get("CEH_INLINE_MAX_BYTES", "")
    if raw:
        try:
            return max(MIN_INLINE_MAX_BYTES, int(raw))
        except ValueError:
            pass
    return DEFAULT_INLINE_MAX_BYTES


def filter_output(
    text: str,
    exit_code: int,
    cwd: Path,
    max_bytes: int = DEFAULT_INLINE_MAX_BYTES,
    no_spill: bool = False,
    no_hydrate: bool = False,
    label: str = "test-run",
) -> str:
    """Aplica truncamento Head-Tail, spill seguro e error-hydrate respeitando `max_bytes`."""
    if os.environ.get("CEH_NO_TRUNCATE") == "1":
        return text

    max_bytes = max(MIN_INLINE_MAX_BYTES, max_bytes)
    raw_len = len(text.encode("utf-8"))
    allow_spill = (not no_spill) and os.environ.get("CEH_SPILL") != "0"

    if raw_len <= max_bytes:
        if exit_code != 0 and not no_hydrate:
            sep = "\n" if text.endswith("\n") else "\n\n"
            avail = max(0, max_bytes - raw_len - len(sep))
            ctx = hydrate_error_context(text, cwd, min(1600, avail))
            if ctx:
                return f"{text}{sep}{ctx}"
        return text

    spill_path: Optional[Path] = write_spill(text, label) if allow_spill else None
    footer = f"\n\nFull output saved: {spill_path}" if spill_path is not None else ""
    footer_bytes = len(footer.encode("utf-8"))

    hydrate_ctx = ""
    if exit_code != 0 and not no_hydrate:
        hydrate_budget = min(1400, max(0, (max_bytes - footer_bytes) // 5))
        hydrate_ctx = hydrate_error_context(text, cwd, hydrate_budget)

    ctx_block = f"\n\n{hydrate_ctx}" if hydrate_ctx else ""
    body_budget = max_bytes - footer_bytes - len(ctx_block.encode("utf-8"))
    if body_budget < 120:
        ctx_block = ""
        body_budget = max_bytes - footer_bytes

    body, _ = truncate_head_tail(text, max(0, body_budget))
    result = f"{body}{ctx_block}{footer}"
    if len(result.encode("utf-8")) > max_bytes:
        body, _ = truncate_head_tail(text, max(0, max_bytes - footer_bytes))
        result = f"{body}{footer}"
    return result


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Filtro de saída CEH (Head-Tail + Spill + Error-Hydrate).")
    parser.add_argument("--input", required=True, help="Arquivo contendo saída bruta")
    parser.add_argument("--exit-code", type=int, default=0, help="Exit code real do comando")
    parser.add_argument("--cwd", default=".", help="Diretório do workspace para error-hydrate")
    parser.add_argument("--max-bytes", type=int, default=None, help="Limite inline em bytes UTF-8")
    parser.add_argument("--no-spill", action="store_true", help="Desativa gravação de spill")
    parser.add_argument("--no-hydrate", action="store_true", help="Desativa error-hydrate")
    args = parser.parse_args(argv)

    input_path = Path(args.input)
    text = input_path.read_text(encoding="utf-8", errors="replace")
    filtered = filter_output(
        text=text,
        exit_code=args.exit_code,
        cwd=Path(args.cwd),
        max_bytes=_resolve_max_bytes(args.max_bytes),
        no_spill=args.no_spill,
        no_hydrate=args.no_hydrate,
    )
    sys.stdout.write(filtered)
    if filtered and not filtered.endswith("\n"):
        sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
