#!/usr/bin/env python3
# ==============================================================================
# ceh-session-snapshot.py — Hook SessionStart read-only e detector de rules >24KB
# ==============================================================================
"""
Emite um snapshot compacto (<= 1.500 bytes UTF-8) do workspace no início da
sessão (evento SessionStart) e expõe `detect_oversized_rules()` / `--check-rules`
para detecção não-bloqueante de arquivos de rules acima de 24.000 bytes.

Invariantes:
- 100% read-only (zero escritas em disco, zero chamadas de rede).
- Fail-open sempre: retorna `{}` com exit 0 em qualquer erro ou skip.
- Nunca segue symlinks em `detect_oversized_rules()` (`os.lstat`).
- Zero dependências externas (Python 3.9+ stdlib).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import select
import stat
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Optional

_SCRIPTS_DIR = str(Path(__file__).resolve().parent)
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)

try:
    from ceh_core.environment import detect_environment
except Exception:
    detect_environment = None  # type: ignore[assignment]

RULE_MAX_BYTES = 24_000
SNAPSHOT_MAX_BYTES = 1_500
MAX_STDIN_BYTES = 256 * 1024
STDIN_TIMEOUT_S = 1.0
SCAN_BUDGET_S = 0.250
GIT_TIMEOUT_S = 0.350
MANIFEST_MAX_BYTES = 64 * 1024
MAX_STATUS_LINES = 8
MAX_LOG_LINES = 3
MAX_TOP_DIRS = 12
MAX_SUB_DIRS = 4
MAX_SCRIPTS = 6

# Contida neste módulo por decisão de escopo (menor blast radius).
HARDENED_GIT_BASE_ARGS: tuple[str, ...] = (
    "--no-optional-locks",
    "-c",
    "core.fsmonitor=false",
    "-c",
    "core.quotePath=false",
    "-c",
    "diff.external=",
    "-c",
    "gpg.program=false",
    "-c",
    "gpg.openpgp.program=false",
    "-c",
    "gpg.ssh.program=false",
    "-c",
    "gpg.x509.program=false",
)

IGNORED_DIRS = frozenset({
    ".git",
    "node_modules",
    "vendor",
    "__pycache__",
    ".venv",
    "dist",
    "build",
    ".next",
    "target",
})

_ENV_LABEL_MAP = {
    "development": "DEV",
    "staging": "STAGING",
    "production": "PROD",
}

_MAKEFILE_TARGET_RE = re.compile(r"^([A-Za-z0-9][A-Za-z0-9_.-]*)\s*:(?!=)")
_PYPROJECT_TOOL_RE = re.compile(r"^\[(project\.scripts|tool\.(?:pytest|ruff|mypy|poetry\.scripts))", re.MULTILINE)


def _read_stdin_bounded(max_bytes: int = MAX_STDIN_BYTES, timeout_s: float = STDIN_TIMEOUT_S) -> str:
    """Lê stdin com limite de tamanho e timeout sem bloquear indefinidamente."""
    stream = sys.stdin.buffer
    chunks: list[bytes] = []
    total = 0
    deadline = time.monotonic() + timeout_s

    while total <= max_bytes:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return ""
        try:
            ready, _, _ = select.select([stream], [], [], remaining)
            if not ready:
                return ""
            chunk = os.read(stream.fileno(), min(8192, max_bytes + 1 - total))
        except (OSError, ValueError, AttributeError):
            raw = stream.read(max_bytes + 1)
            return "" if len(raw) > max_bytes else raw.decode("utf-8", errors="ignore")
        if not chunk:
            break
        chunks.append(chunk)
        total += len(chunk)

    if total > max_bytes:
        return ""
    return b"".join(chunks).decode("utf-8", errors="ignore")


def _extract_candidate_workspace(payload: dict[str, Any]) -> Optional[str]:
    """Extrai o diretório de workspace suportando formatos comuns de payload."""
    if payload.get("isSubagent") is True or payload.get("subagent") is True:
        return None
    cwd = payload.get("cwd")
    if isinstance(cwd, str) and cwd.strip():
        return cwd.strip()
    for key in ("workspacePaths", "workspace_paths", "workspaceRoots", "workspace_roots"):
        val = payload.get(key)
        if isinstance(val, list) and val and isinstance(val[0], str) and val[0].strip():
            return val[0].strip()
    return None


def _is_skipped_workspace(raw_path: str) -> Optional[Path]:
    """Valida se o workspace é seguro para leitura; retorna Path resolvido ou None."""
    try:
        st = os.lstat(raw_path)
    except OSError:
        return None
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode):
        return None

    real_str = os.path.realpath(raw_path)
    real_path = Path(real_str)
    if not real_path.is_dir():
        return None

    home_real = Path(os.path.realpath(str(Path.home())))
    tmp_real = Path(os.path.realpath("/tmp"))
    gemini_real = home_real / ".gemini"

    if real_path in (Path("/"), tmp_real, home_real):
        return None
    if real_path == gemini_real or gemini_real in real_path.parents:
        return None
    return real_path


def _check_regular_rule(path: Path, label: str, seen_inodes: set[tuple[int, int]]) -> Optional[dict[str, Any]]:
    """Inspeciona arquivo via lstat (nunca segue symlink) e sinaliza se > RULE_MAX_BYTES."""
    try:
        st = os.lstat(path)
    except OSError:
        return None
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
        return None
    key = (st.st_dev, st.st_ino)
    if key in seen_inodes:
        return None
    seen_inodes.add(key)
    if st.st_size > RULE_MAX_BYTES:
        return {"path": str(path), "name": label, "bytes": int(st.st_size)}
    return None


def _scan_rules_dir(rules_dir: Path, label_prefix: str, seen_inodes: set[tuple[int, int]], results: list[dict[str, Any]]) -> None:
    """Escaneia arquivos *.md de um diretório de rules sem seguir symlinks."""
    try:
        st = os.lstat(rules_dir)
    except OSError:
        return
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode):
        return
    try:
        with os.scandir(rules_dir) as entries:
            for entry in sorted(entries, key=lambda e: e.name):
                if not entry.name.endswith(".md"):
                    continue
                hit = _check_regular_rule(Path(entry.path), f"{label_prefix}/{entry.name}", seen_inodes)
                if hit is not None:
                    results.append(hit)
    except OSError:
        return


def detect_oversized_rules(workspace_dir: Optional[Path] = None, home_dir: Optional[Path] = None) -> list[dict[str, Any]]:
    """Retorna lista de rules regulares >24.000 B via os.lstat sem seguir symlinks."""
    results: list[dict[str, Any]] = []
    seen_inodes: set[tuple[int, int]] = set()
    home = home_dir if home_dir is not None else Path.home()

    if workspace_dir is not None:
        ws = Path(workspace_dir)
        for name in ("AGENTS.md", "GEMINI.md", "CLAUDE.md"):
            hit = _check_regular_rule(ws / name, name, seen_inodes)
            if hit is not None:
                results.append(hit)
        _scan_rules_dir(ws / ".agents" / "rules", ".agents/rules", seen_inodes, results)

    for rel_file, label in (
        (Path(".gemini/AGENTS.md"), "~/.gemini/AGENTS.md"),
        (Path(".gemini/GEMINI.md"), "~/.gemini/GEMINI.md"),
        (Path(".gemini/config/AGENTS.md"), "~/.gemini/config/AGENTS.md"),
        (Path(".gemini/config/GEMINI.md"), "~/.gemini/config/GEMINI.md"),
    ):
        hit = _check_regular_rule(home / rel_file, label, seen_inodes)
        if hit is not None:
            results.append(hit)
    _scan_rules_dir(home / ".gemini" / "config" / "rules", "~/.gemini/config/rules", seen_inodes, results)
    return results


def _run_git_hardened(workspace_dir: Path, args: list[str], timeout_s: float = GIT_TIMEOUT_S) -> Optional[str]:
    """Executa subcomando git somente leitura com flags hardened e timeout curto."""
    cmd = ["git", "-C", str(workspace_dir), *HARDENED_GIT_BASE_ARGS, *args]
    try:
        res = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_s,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if res.returncode != 0:
        return None
    return res.stdout.strip()


def _detect_env_and_git(workspace_dir: Path) -> tuple[str, Optional[str], Optional[list[str]], list[str]]:
    """Coleta rótulo de ambiente (reusando ceh_core.environment) e resumo git hardened."""
    env_label = "DEV"
    if detect_environment is not None:
        try:
            raw_env, _ = detect_environment(target_dir=workspace_dir)
            env_label = _ENV_LABEL_MAP.get(raw_env, "DEV")
        except Exception:
            env_label = "DEV"

    inside = _run_git_hardened(workspace_dir, ["rev-parse", "--is-inside-work-tree"])
    if inside != "true":
        return env_label, None, [], []

    branch = _run_git_hardened(workspace_dir, ["branch", "--show-current"]) or "DETACHED"
    status_out = _run_git_hardened(workspace_dir, ["status", "--short"])
    if status_out is None:
        status_lines: Optional[list[str]] = None
    else:
        status_lines = [line.strip() for line in status_out.splitlines() if line.strip()][:MAX_STATUS_LINES]
    log_out = _run_git_hardened(workspace_dir, ["log", "-n", str(MAX_LOG_LINES), "--oneline"]) or ""
    log_lines = [line.strip() for line in log_out.splitlines() if line.strip()][:MAX_LOG_LINES]
    return env_label, branch, status_lines, log_lines


def _scan_layout(workspace_dir: Path, deadline: float) -> list[str]:
    """Coleta diretórios nível 1 + amostra nível 2 respeitando circuit-breaker."""
    items: list[str] = []
    try:
        with os.scandir(workspace_dir) as top_entries:
            dirs = sorted(
                (e for e in top_entries if e.name not in IGNORED_DIRS and not e.name.startswith(".")),
                key=lambda e: e.name,
            )
    except OSError:
        return items

    for entry in dirs[:MAX_TOP_DIRS]:
        if time.monotonic() >= deadline:
            break
        try:
            if not entry.is_dir(follow_symlinks=False):
                continue
        except OSError:
            continue
        subs: list[str] = []
        if time.monotonic() < deadline:
            try:
                with os.scandir(entry.path) as sub_entries:
                    for sub in sorted(sub_entries, key=lambda e: e.name):
                        if time.monotonic() >= deadline:
                            break
                        if sub.name in IGNORED_DIRS or sub.name.startswith("."):
                            continue
                        try:
                            if sub.is_dir(follow_symlinks=False):
                                subs.append(sub.name)
                        except OSError:
                            continue
                        if len(subs) >= MAX_SUB_DIRS:
                            break
            except OSError:
                pass
        items.append(f"{entry.name}/[{','.join(subs)}]" if subs else f"{entry.name}/")
    return items


def _read_bounded_text(path: Path, max_bytes: int = MANIFEST_MAX_BYTES) -> Optional[str]:
    try:
        st = os.lstat(path)
    except OSError:
        return None
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
        return None
    try:
        with open(path, "rb") as fp:
            return fp.read(max_bytes).decode("utf-8", errors="ignore")
    except OSError:
        return None


def _detect_scripts(workspace_dir: Path, deadline: float) -> list[str]:
    """Detecta scripts principais em manifestos conhecidos sem executar nada."""
    scripts: list[str] = []

    for fname, tag in (("package.json", "npm"), ("composer.json", "composer")):
        if time.monotonic() >= deadline:
            return scripts
        raw = _read_bounded_text(workspace_dir / fname)
        if not raw:
            continue
        try:
            data = json.loads(raw)
        except Exception:
            continue
        if isinstance(data, dict) and isinstance(data.get("scripts"), dict):
            keys = [str(k) for k in data["scripts"].keys()][:MAX_SCRIPTS]
            if keys:
                scripts.append(f"{tag}:{','.join(keys)}")

    if time.monotonic() < deadline:
        mk_raw = _read_bounded_text(workspace_dir / "Makefile")
        if mk_raw:
            targets = [m.group(1) for m in (_MAKEFILE_TARGET_RE.match(ln) for ln in mk_raw.splitlines()) if m]
            targets = [t for t in targets if not t.startswith(".")][:MAX_SCRIPTS]
            if targets:
                scripts.append(f"make:{','.join(targets)}")

    if time.monotonic() < deadline:
        py_raw = _read_bounded_text(workspace_dir / "pyproject.toml")
        if py_raw:
            hits = sorted({m.group(1).split(".")[-1] for m in _PYPROJECT_TOOL_RE.finditer(py_raw)})[:MAX_SCRIPTS]
            if hits:
                scripts.append(f"py:{','.join(hits)}")

    return scripts


def _truncate_utf8(text: str, max_bytes: int) -> str:
    if max_bytes <= 0:
        return ""
    encoded = text.encode("utf-8")
    if len(encoded) <= max_bytes:
        return text
    return encoded[:max_bytes].decode("utf-8", errors="ignore")


def _wrap_inject_message(message: str) -> str:
    payload = {"injectSteps": [{"systemMessage": {"systemMessage": message}}]}
    return json.dumps(payload, ensure_ascii=False)


def build_snapshot(workspace_dir: Path) -> str:
    """Constrói mensagem compacta do workspace garantindo payload JSON <= 1.500 B."""
    deadline = time.monotonic() + SCAN_BUDGET_S
    env_label, branch, status_lines, log_lines = _detect_env_and_git(workspace_dir)
    layout = _scan_layout(workspace_dir, deadline) if time.monotonic() < deadline else []
    scripts = _detect_scripts(workspace_dir, deadline) if time.monotonic() < deadline else []
    oversized = detect_oversized_rules(workspace_dir)

    lines = [f"[CEH startup snapshot] ws={workspace_dir.name} env={env_label}"]
    if branch is not None:
        lines.append(f"branch={branch}")
    if status_lines:
        lines.append(f"status({len(status_lines)}): {'; '.join(status_lines)}")
    elif status_lines is None and branch is not None:
        lines.append("status: unavailable")
    elif branch is not None:
        lines.append("status: clean")
    if log_lines:
        lines.append(f"recent: {' | '.join(log_lines)}")
    if layout:
        lines.append(f"layout: {' '.join(layout)}")
    if scripts:
        lines.append(f"scripts: {' '.join(scripts)}")
    if oversized:
        warn_items = ", ".join(f"{r['name']} ({r['bytes']}B)" for r in oversized[:4])
        lines.append(f"[WARN] rules>{RULE_MAX_BYTES}B: {warn_items}")

    message = "\n".join(lines)
    serialized = _wrap_inject_message(message)
    if len(serialized.encode("utf-8")) <= SNAPSHOT_MAX_BYTES:
        return serialized

    # Redução determinística até caber exatamente no limite de 1.500 bytes UTF-8.
    limit = len(message.encode("utf-8"))
    while limit > 0:
        limit = max(0, limit - max(32, len(serialized.encode("utf-8")) - SNAPSHOT_MAX_BYTES))
        clipped = _truncate_utf8(message, limit)
        serialized = _wrap_inject_message(clipped)
        if len(serialized.encode("utf-8")) <= SNAPSHOT_MAX_BYTES:
            return serialized
    return "{}"


def _cli_check_rules(target_dir: str) -> int:
    ws = Path(target_dir)
    oversized = detect_oversized_rules(ws if ws.exists() else None)
    for item in oversized:
        print(f"[WARN] Rule > {RULE_MAX_BYTES} B: {item['name']} ({item['bytes']} B)")
    return 0


def main(argv: Optional[list[str]] = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if args and args[0] == "--check-rules":
        parser = argparse.ArgumentParser(description="Verifica rules acima de 24.000 B (não-bloqueante).")
        parser.add_argument("--check-rules", dest="workspace", required=True, help="Diretório do workspace")
        parsed = parser.parse_args(args)
        try:
            return _cli_check_rules(parsed.workspace)
        except Exception:
            return 0

    try:
        raw = _read_stdin_bounded()
        if not raw.strip():
            print("{}")
            return 0
        payload = json.loads(raw)
        if not isinstance(payload, dict):
            print("{}")
            return 0
        cand = _extract_candidate_workspace(payload)
        if not cand:
            print("{}")
            return 0
        ws = _is_skipped_workspace(cand)
        if ws is None:
            print("{}")
            return 0
        print(build_snapshot(ws))
    except Exception:
        print("{}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
