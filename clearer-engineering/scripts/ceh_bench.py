#!/usr/bin/env python3
# ==============================================================================
# ceh_bench.py — Benchmark offline read-only sobre arquivos transcript.jsonl
# ==============================================================================
"""
Analisa e compara sessões registradas em `transcript.jsonl` de forma 100% offline
e somente leitura, expondo métricas agregadas sem jamais imprimir trechos de
prompts, caminhos privados sensíveis ou valores de segredos.
"""

from __future__ import annotations

import argparse
import datetime
import json
import os
import re
import sys
from pathlib import Path
from typing import Any, Optional

_SPILL_MARKERS = ("Full output saved:", "output_spill", "[truncated ")
_SSE_ERROR_RE = re.compile(
    r"(?:sse\s+error|stream\s+error|econnreset|etimedout|network\s+error|"
    r"connection\s+reset|502\s+bad\s+gateway|503\s+service\s+unavailable)",
    re.IGNORECASE,
)
_READ_TOOL_NAMES = frozenset({"read_file", "view_file", "read"})
_PATH_ARG_KEYS = ("Path", "path", "file_path", "AbsolutePath", "filePath")
_TS_KEYS = ("timestamp", "ts", "created_at", "createdAt", "time")
_METRIC_KEYS = (
    "sessions",
    "turns",
    "tool_calls",
    "duplicate_reads",
    "gaps_over_60s",
    "output_spill_mentions",
    "sse_network_errors",
    "cache_hit_rate",
    "total_output_bytes",
    "skipped_lines",
)


def _parse_iso_timestamp(value: Any) -> Optional[datetime.datetime]:
    if not isinstance(value, str) or not value.strip():
        return None
    raw = value.strip()
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    try:
        dt = datetime.datetime.fromisoformat(raw)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=datetime.timezone.utc)
    return dt


def _extract_timestamp(entry: dict[str, Any]) -> Optional[datetime.datetime]:
    for key in _TS_KEYS:
        if key in entry:
            dt = _parse_iso_timestamp(entry[key])
            if dt is not None:
                return dt
    return None


def _iter_tool_calls(entry: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    calls: list[tuple[str, dict[str, Any]]] = []

    tc_single = entry.get("toolCall")
    if isinstance(tc_single, dict):
        name = str(tc_single.get("name") or "")
        args = tc_single.get("args") or tc_single.get("arguments") or tc_single.get("input") or {}
        if name:
            calls.append((name, args if isinstance(args, dict) else {}))

    tc_list = entry.get("tool_calls") or entry.get("toolCalls")
    if isinstance(tc_list, list):
        for item in tc_list:
            if not isinstance(item, dict):
                continue
            fn = item.get("function") if isinstance(item.get("function"), dict) else item
            name = str(fn.get("name") or item.get("name") or "")
            args = fn.get("arguments") if "arguments" in fn else fn.get("args") or fn.get("input") or {}
            if isinstance(args, str):
                try:
                    parsed = json.loads(args)
                    args = parsed if isinstance(parsed, dict) else {}
                except Exception:
                    args = {}
            if name:
                calls.append((name, args if isinstance(args, dict) else {}))

    content = entry.get("content")
    if isinstance(content, list):
        for block in content:
            if isinstance(block, dict) and block.get("type") == "tool_use":
                name = str(block.get("name") or "")
                args = block.get("input") or {}
                if name:
                    calls.append((name, args if isinstance(args, dict) else {}))

    if entry.get("type") in ("tool_use", "TOOL_CALL") and entry.get("name"):
        args = entry.get("input") or entry.get("args") or {}
        calls.append((str(entry["name"]), args if isinstance(args, dict) else {}))

    return calls


def _extract_output_texts(entry: dict[str, Any]) -> list[str]:
    texts: list[str] = []
    for key in ("output", "tool_output", "result", "response", "error"):
        val = entry.get(key)
        if isinstance(val, str) and val:
            texts.append(val)
        elif isinstance(val, dict):
            nested = val.get("output") or val.get("message") or val.get("content")
            if isinstance(nested, str) and nested:
                texts.append(nested)
    content = entry.get("content")
    if isinstance(content, str) and content:
        role = str(entry.get("role") or entry.get("type") or "").lower()
        if role not in ("user", "user_input"):
            texts.append(content)
    return texts


def _extract_usage_tokens(entry: dict[str, Any]) -> tuple[int, int]:
    """Retorna (cached_tokens, total_prompt_tokens) suportando formatos comuns."""
    usage = entry.get("usage")
    if not isinstance(usage, dict):
        return 0, 0
    cached = usage.get("cached_tokens")
    if cached is None:
        cached = usage.get("cache_read_input_tokens")
    if cached is None:
        cached = usage.get("cachedContentTokenCount")
    cached_i = int(cached) if isinstance(cached, (int, float)) and cached >= 0 else 0

    prompt_total = usage.get("prompt_tokens")
    if prompt_total is None:
        prompt_total = usage.get("promptTokenCount")
    if isinstance(prompt_total, (int, float)) and prompt_total > 0:
        return min(cached_i, int(prompt_total)), int(prompt_total)

    inp = usage.get("input_tokens")
    inp_i = int(inp) if isinstance(inp, (int, float)) and inp >= 0 else 0
    cache_create = usage.get("cache_creation_input_tokens")
    create_i = int(cache_create) if isinstance(cache_create, (int, float)) and cache_create >= 0 else 0
    denom = cached_i + inp_i + create_i
    return cached_i, denom


def _is_turn(entry: dict[str, Any]) -> bool:
    role = str(entry.get("role") or "").lower()
    etype = str(entry.get("type") or "").lower()
    if role in ("user", "assistant", "model") or etype in ("user", "assistant", "user_input", "model_response", "turn"):
        return True
    return "step_index" in entry


def analyze_files(files: list[Path], since: Optional[datetime.datetime] = None) -> dict[str, Any]:
    """Agrega métricas read-only sobre uma lista de arquivos transcript.jsonl."""
    turns = 0
    tool_calls = 0
    duplicate_reads = 0
    gaps_over_60s = 0
    output_spill_mentions = 0
    sse_network_errors = 0
    total_output_bytes = 0
    skipped_lines = 0
    cached_sum = 0
    prompt_sum = 0

    for fp in files:
        seen_reads: set[str] = set()
        prev_ts: Optional[datetime.datetime] = None

        with open(fp, "r", encoding="utf-8", errors="replace") as handle:
            for raw_line in handle:
                line = raw_line.strip()
                if not line:
                    continue
                try:
                    entry = json.loads(line)
                except Exception:
                    skipped_lines += 1
                    continue
                if not isinstance(entry, dict):
                    skipped_lines += 1
                    continue

                ts = _extract_timestamp(entry)
                if since is not None and ts is not None and ts < since:
                    continue

                if ts is not None:
                    if prev_ts is not None and (ts - prev_ts).total_seconds() > 60.0:
                        gaps_over_60s += 1
                    prev_ts = ts

                if _is_turn(entry):
                    turns += 1

                for name, args in _iter_tool_calls(entry):
                    tool_calls += 1
                    if name.lower() in _READ_TOOL_NAMES:
                        for pkey in _PATH_ARG_KEYS:
                            pval = args.get(pkey)
                            if isinstance(pval, str) and pval.strip():
                                norm = os.path.normpath(pval.strip())
                                if norm in seen_reads:
                                    duplicate_reads += 1
                                else:
                                    seen_reads.add(norm)
                                break

                for text in _extract_output_texts(entry):
                    total_output_bytes += len(text.encode("utf-8"))
                    if any(marker in text for marker in _SPILL_MARKERS):
                        output_spill_mentions += 1
                    if _SSE_ERROR_RE.search(text):
                        sse_network_errors += 1

                err_field = entry.get("error")
                err_matched = False
                if isinstance(err_field, str) and err_field:
                    err_matched = bool(_SSE_ERROR_RE.search(err_field))
                elif isinstance(err_field, dict):
                    nested_err = err_field.get("output") or err_field.get("message") or err_field.get("content")
                    if isinstance(nested_err, str) and nested_err:
                        err_matched = bool(_SSE_ERROR_RE.search(nested_err))
                if not err_matched and err_field is not None and not isinstance(err_field, str):
                    if _SSE_ERROR_RE.search(json.dumps(err_field, ensure_ascii=False)):
                        sse_network_errors += 1

                c_tok, p_tok = _extract_usage_tokens(entry)
                cached_sum += c_tok
                prompt_sum += p_tok

    cache_hit_rate = round(cached_sum / prompt_sum, 4) if prompt_sum > 0 else 0.0
    return {
        "sessions": len(files),
        "turns": turns,
        "tool_calls": tool_calls,
        "duplicate_reads": duplicate_reads,
        "gaps_over_60s": gaps_over_60s,
        "output_spill_mentions": output_spill_mentions,
        "sse_network_errors": sse_network_errors,
        "cache_hit_rate": cache_hit_rate,
        "total_output_bytes": total_output_bytes,
        "skipped_lines": skipped_lines,
    }


def _discover_local_transcripts(recent: Optional[int] = None) -> list[Path]:
    home = Path.home()
    roots = [
        home / ".gemini" / "antigravity" / "brain",
        home / ".gemini" / "antigravity-ide" / "brain",
        home / ".gemini" / "antigravity-cli" / "brain",
    ]
    found: list[Path] = []
    for root in roots:
        if not root.is_dir():
            continue
        found.extend(root.glob("*/.system_generated/logs/transcript.jsonl"))
        for full_p in root.glob("*/.system_generated/logs/transcript_full.jsonl"):
            if not (full_p.parent / "transcript.jsonl").is_file():
                found.append(full_p)
        found.extend(root.glob("*/transcript.jsonl"))
    found = sorted(set(p for p in found if p.is_file()), key=lambda p: p.stat().st_mtime, reverse=True)
    if recent is not None and recent > 0:
        return found[:recent]
    return found


def _resolve_target_files(target: Optional[str], use_local: bool, recent: Optional[int]) -> Optional[list[Path]]:
    if use_local or target is None:
        return _discover_local_transcripts(recent)
    path = Path(target)
    if not path.exists():
        return None
    if path.is_file():
        return [path]
    if path.is_dir():
        candidates = list(path.glob("**/transcript.jsonl"))
        for full_p in path.glob("**/transcript_full.jsonl"):
            if not (full_p.parent / "transcript.jsonl").is_file():
                candidates.append(full_p)
        candidates = sorted(set(candidates))
        if recent is not None and recent > 0:
            candidates = sorted(candidates, key=lambda p: p.stat().st_mtime, reverse=True)[:recent]
        return candidates
    return None


def _print_summary(title: str, metrics: dict[str, Any]) -> None:
    print(f"=== {title} ===")
    for key in _METRIC_KEYS:
        print(f"  {key}: {metrics[key]}")


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Benchmark offline read-only de transcript.jsonl.")
    subparsers = parser.add_subparsers(dest="command", required=True)

    p_analyze = subparsers.add_parser("analyze", help="Agrega métricas de sessões JSONL.")
    p_analyze.add_argument("path", nargs="?", default=None, help="Arquivo JSONL ou diretório")
    p_analyze.add_argument("--local", action="store_true", help="Busca transcripts locais em ~/.gemini")
    p_analyze.add_argument("--recent", type=int, default=None, help="Limita às N sessões mais recentes")
    p_analyze.add_argument("--since", default=None, help="Filtra entradas a partir de timestamp ISO-8601")
    p_analyze.add_argument("--json", action="store_true", help="Saída em JSON")

    p_compare = subparsers.add_parser("compare", help="Compara métricas entre dois arquivos JSONL.")
    p_compare.add_argument("--before", required=True, help="JSONL baseline")
    p_compare.add_argument("--after", required=True, help="JSONL posterior")
    p_compare.add_argument("--json", action="store_true", help="Saída em JSON")

    args = parser.parse_args(argv)

    if args.command == "analyze":
        since_dt: Optional[datetime.datetime] = None
        if args.since:
            since_dt = _parse_iso_timestamp(args.since)
            if since_dt is None:
                print(f"[ERRO] Timestamp --since inválido: {args.since}", file=sys.stderr)
                return 1
        files = _resolve_target_files(args.path, args.local, args.recent)
        if files is None:
            print("[ERRO] Caminho informado não encontrado.", file=sys.stderr)
            return 1
        result = analyze_files(files, since=since_dt)
        if args.json:
            print(json.dumps(result, indent=2, ensure_ascii=False))
        else:
            _print_summary("CEH Bench Analyze", result)
        return 0

    before_path = Path(args.before)
    after_path = Path(args.after)
    if not before_path.is_file() or not after_path.is_file():
        print("[ERRO] Arquivo --before ou --after não encontrado.", file=sys.stderr)
        return 1
    before = analyze_files([before_path])
    after = analyze_files([after_path])
    delta = {
        key: round(after[key] - before[key], 4) if isinstance(after[key], float) else (after[key] - before[key])
        for key in _METRIC_KEYS
    }
    payload = {"before": before, "after": after, "delta": delta}
    if args.json:
        print(json.dumps(payload, indent=2, ensure_ascii=False))
    else:
        _print_summary("CEH Bench Compare (before)", before)
        _print_summary("CEH Bench Compare (after)", after)
        _print_summary("CEH Bench Compare (delta)", delta)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
