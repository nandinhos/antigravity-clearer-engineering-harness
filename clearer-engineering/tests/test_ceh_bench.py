#!/usr/bin/env python3
# ==============================================================================
# test_ceh_bench.py — Testes BDD de ceh_bench.py (Onda 8)
# ==============================================================================
"""Valida análise, comparação, resiliência a linhas corrompidas e bordas."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
BENCH_SCRIPT = SCRIPTS_DIR / "ceh_bench.py"


class TestCehBench(unittest.TestCase):
    def setUp(self) -> None:
        self.base = Path(tempfile.mkdtemp(prefix="ceh_bench_test_")).resolve()

    def tearDown(self) -> None:
        shutil.rmtree(self.base, ignore_errors=True)

    def _write_jsonl(self, name: str, rows: list[str]) -> Path:
        p = self.base / name
        p.write_text("\n".join(rows) + ("\n" if rows else ""), encoding="utf-8")
        return p

    def _run_bench(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(BENCH_SCRIPT), *args],
            text=True,
            capture_output=True,
            timeout=10,
        )

    def test_happy_analyze_and_compare_json_deltas(self) -> None:
        """DADO 2 JSONL sintéticos (before e after); QUANDO analyze e compare rodam; ENTÃO métricas e deltas exatos."""
        before = self._write_jsonl(
            "before.jsonl",
            [
                json.dumps({"role": "user", "timestamp": "2026-12-30T10:00:00Z", "content": "SECRET_PROMPT_ALPHA"}),
                json.dumps({
                    "role": "assistant",
                    "timestamp": "2026-12-30T10:00:05Z",
                    "toolCall": {"name": "read_file", "args": {"Path": "/repo/a.py"}},
                    "output": "ok Full output saved: /tmp/x.log",
                    "usage": {"input_tokens": 500, "cached_tokens": 500},
                }),
                json.dumps({
                    "role": "assistant",
                    "timestamp": "2026-12-30T10:02:00Z",
                    "toolCall": {"name": "read_file", "args": {"Path": "/repo/a.py"}},
                    "error": "SSE error: ECONNRESET",
                    "usage": {"input_tokens": 500, "cached_tokens": 500},
                }),
            ],
        )
        after = self._write_jsonl(
            "after.jsonl",
            [
                json.dumps({"role": "user", "timestamp": "2026-12-30T11:00:00Z", "content": "PROMPT_BETA"}),
                json.dumps({
                    "role": "assistant",
                    "timestamp": "2026-12-30T11:00:05Z",
                    "toolCall": {"name": "read_file", "args": {"Path": "/repo/a.py"}},
                    "output": "compacto",
                    "usage": {"input_tokens": 100, "cached_tokens": 900},
                }),
            ],
        )

        res_an = self._run_bench("analyze", str(before), "--json")
        self.assertEqual(res_an.returncode, 0, res_an.stderr)
        self.assertNotIn("SECRET_PROMPT_ALPHA", res_an.stdout)
        data = json.loads(res_an.stdout)
        self.assertEqual(data["sessions"], 1)
        self.assertEqual(data["turns"], 3)
        self.assertEqual(data["tool_calls"], 2)
        self.assertEqual(data["duplicate_reads"], 1)
        self.assertEqual(data["gaps_over_60s"], 1)
        self.assertEqual(data["output_spill_mentions"], 1)
        self.assertEqual(data["sse_network_errors"], 1)
        self.assertEqual(data["cache_hit_rate"], 0.5)
        self.assertEqual(data["skipped_lines"], 0)

        res_cmp = self._run_bench("compare", "--before", str(before), "--after", str(after), "--json")
        self.assertEqual(res_cmp.returncode, 0, res_cmp.stderr)
        cmp_data = json.loads(res_cmp.stdout)
        self.assertEqual(cmp_data["delta"]["duplicate_reads"], -1)
        self.assertEqual(cmp_data["delta"]["gaps_over_60s"], -1)
        self.assertEqual(cmp_data["delta"]["output_spill_mentions"], -1)
        self.assertEqual(cmp_data["delta"]["sse_network_errors"], -1)
        self.assertEqual(cmp_data["delta"]["cache_hit_rate"], 0.4)

    def test_unhappy_corrupted_line_counts_skipped_without_crash(self) -> None:
        """DADO linha JSONL corrompida; QUANDO analyze roda; ENTÃO exit 0 e skipped_lines incrementado."""
        p = self._write_jsonl(
            "corrupt.jsonl",
            [
                "{broken json",
                "123",
                json.dumps({"role": "assistant", "output": "ok"}),
            ],
        )
        res = self._run_bench("analyze", str(p), "--json")
        self.assertEqual(res.returncode, 0)
        data = json.loads(res.stdout)
        self.assertEqual(data["skipped_lines"], 2)
        self.assertEqual(data["turns"], 1)

    def test_edge_empty_jsonl_returns_zeros_and_missing_path_exits_1(self) -> None:
        """DADO JSONL vazio ou inexistente; ENTÃO vazio retorna zeros e inexistente retorna exit 1."""
        empty = self._write_jsonl("empty.jsonl", [])
        res_empty = self._run_bench("analyze", str(empty), "--json")
        self.assertEqual(res_empty.returncode, 0)
        data = json.loads(res_empty.stdout)
        self.assertEqual(data["sessions"], 1)
        self.assertEqual(data["turns"], 0)
        self.assertEqual(data["tool_calls"], 0)
        self.assertEqual(data["cache_hit_rate"], 0.0)

        res_missing = self._run_bench("analyze", str(self.base / "nope.jsonl"), "--json")
        self.assertEqual(res_missing.returncode, 1)

    def test_edge_structured_error_counted_only_once(self) -> None:
        """DADO erro estruturado com message e outro apenas com code; ENTÃO cada erro SSE/rede é contado exatamente 1 vez."""
        p = self._write_jsonl(
            "structured_err.jsonl",
            [
                json.dumps({"role": "assistant", "error": {"message": "SSE error: ECONNRESET"}}),
                json.dumps({"role": "assistant", "error": {"code": "ETIMEDOUT"}}),
                json.dumps({"role": "assistant", "error": {"code": "ETIMEDOUT", "message": "Request failed"}}),
                json.dumps({"role": "assistant", "output": "ok", "error": {"message": "SSE error: 503 Service Unavailable"}}),
            ],
        )
        res = self._run_bench("analyze", str(p), "--json")
        self.assertEqual(res.returncode, 0, res.stderr)
        data = json.loads(res.stdout)
        self.assertEqual(data["sse_network_errors"], 4)

    def test_edge_local_discovery_includes_agy_cli_transcript_full(self) -> None:
        """DADO layout agy CLI com transcript_full.jsonl e sessao IDE com ambos; QUANDO --local roda; ENTÃO encontra 2 sessoes sem duplicar."""
        tmp_home = self.base / "home"
        cli_logs = tmp_home / ".gemini" / "antigravity-cli" / "brain" / "sess-cli" / ".system_generated" / "logs"
        cli_logs.mkdir(parents=True, exist_ok=True)
        (cli_logs / "transcript_full.jsonl").write_text(json.dumps({"role": "assistant", "output": "cli"}) + "\n", encoding="utf-8")

        app_logs = tmp_home / ".gemini" / "antigravity" / "brain" / "sess-app" / ".system_generated" / "logs"
        app_logs.mkdir(parents=True, exist_ok=True)
        (app_logs / "transcript.jsonl").write_text(json.dumps({"role": "assistant", "output": "app"}) + "\n", encoding="utf-8")
        (app_logs / "transcript_full.jsonl").write_text(json.dumps({"role": "assistant", "output": "app-full"}) + "\n", encoding="utf-8")

        env = os.environ.copy()
        env["HOME"] = str(tmp_home)
        res = subprocess.run(
            [sys.executable, str(BENCH_SCRIPT), "analyze", "--local", "--json"],
            env=env,
            text=True,
            capture_output=True,
            timeout=10,
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        data = json.loads(res.stdout)
        self.assertEqual(data["sessions"], 2)
        self.assertEqual(data["turns"], 2)


if __name__ == "__main__":
    unittest.main()
