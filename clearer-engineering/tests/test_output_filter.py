#!/usr/bin/env python3
# ==============================================================================
# test_output_filter.py — Testes BDD de ceh_output_filter.py e test-runner.sh
# ==============================================================================
"""Cobre Head-Tail UTF-8, water-filling, spill 0600/FIFO, error-hydrate, segurança e integração."""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
FILTER_SCRIPT = SCRIPTS_DIR / "ceh_output_filter.py"
RUNNER_SCRIPT = SCRIPTS_DIR / "test-runner.sh"

_spec = importlib.util.spec_from_file_location("ceh_output_filter", FILTER_SCRIPT)
assert _spec is not None and _spec.loader is not None
_flt = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_flt)


class TestOutputFilter(unittest.TestCase):
    def setUp(self) -> None:
        self.base = Path(tempfile.mkdtemp(prefix="ceh_filter_test_")).resolve()
        self.repo = self.base / "repo"
        self.repo.mkdir(parents=True, exist_ok=True)
        self.cache_dir = self.base / "cache"
        self.orig_cache = os.environ.get("CEH_CACHE_DIR")
        os.environ["CEH_CACHE_DIR"] = str(self.cache_dir)

    def tearDown(self) -> None:
        if self.orig_cache is None:
            os.environ.pop("CEH_CACHE_DIR", None)
        else:
            os.environ["CEH_CACHE_DIR"] = self.orig_cache
        shutil.rmtree(self.base, ignore_errors=True)

    def test_happy_head_tail_truncation_and_0600_spill(self) -> None:
        """DADO saída de 20KB com erro no topo e resumo no fim + exit 2; ENTÃO <=8800B, head+tail, spill 0600 e rodapé."""
        lines = ["TOP_ERROR: Assertion failed at boot"] + [f"log line {i:04d} " + ("x" * 60) for i in range(300)] + ["FINAL_SUMMARY: 1 failed, 299 passed"]
        raw = "\n".join(lines) + "\n"
        self.assertGreater(len(raw.encode("utf-8")), 20_000)

        out = _flt.filter_output(raw, exit_code=2, cwd=self.repo, max_bytes=8_800)
        self.assertLessEqual(len(out.encode("utf-8")), 8_800)
        self.assertIn("TOP_ERROR: Assertion failed at boot", out)
        self.assertIn("FINAL_SUMMARY: 1 failed, 299 passed", out)
        self.assertIn("Full output saved:", out)

        spills = list((self.cache_dir / "spills").glob("*.log"))
        self.assertEqual(len(spills), 1)
        mode = stat.S_IMODE(os.lstat(spills[0]).st_mode)
        self.assertEqual(mode, 0o600, f"Spill deve ter permissão 0600, obtido {oct(mode)}")
        self.assertEqual(spills[0].read_text(encoding="utf-8"), raw)

    def test_happy_error_hydrate_ts_format_with_marker(self) -> None:
        """DADO falha src/a.ts(5,1): error TS2322; ENTÃO anexa linhas 3-7 com marcador '>' na linha 5."""
        src_dir = self.repo / "src"
        src_dir.mkdir(parents=True, exist_ok=True)
        (src_dir / "a.ts").write_text(
            "\n".join(f"const line{i} = {i};" for i in range(1, 10)) + "\n",
            encoding="utf-8",
        )
        err_text = "src/a.ts(5,1): error TS2322: Type 'string' is not assignable to type 'number'.\n"
        out = _flt.filter_output(err_text, exit_code=1, cwd=self.repo, max_bytes=8_800)
        self.assertIn("[context] src/a.ts:5", out)
        self.assertIn("3 | const line3 = 3;", out)
        self.assertIn("> 5 | const line5 = 5;", out)
        self.assertIn("7 | const line7 = 7;", out)
        self.assertNotIn("2 | const line2 = 2;", out)
        self.assertNotIn("8 | const line8 = 8;", out)

    def test_unhappy_hydrate_blocks_sensitive_and_outside_paths(self) -> None:
        """DADO erro citando .env, .pem, traversal e symlink externo; ENTÃO zero linhas sensíveis aparecem."""
        (self.repo / ".env").write_text("SECRET_TOKEN=SHOULD_NOT_LEAK_1\n", encoding="utf-8")
        (self.repo / "cert.pem").write_text("PRIVATE_PEM_SHOULD_NOT_LEAK_2\n", encoding="utf-8")
        outside = self.base / "outside.txt"
        outside.write_text("OUTSIDE_SECRET_3\n", encoding="utf-8")
        os.symlink(outside, self.repo / "link.ts")

        err_text = (
            ".env(1,1): error E1\n"
            "cert.pem(1,1): error E2\n"
            "../outside.txt(1,1): error E3\n"
            "link.ts(1,1): error E4\n"
        )
        hydrated = _flt.hydrate_error_context(err_text, cwd=self.repo, max_extra_bytes=2_000)
        self.assertEqual(hydrated, "")
        self.assertNotIn("SHOULD_NOT_LEAK", hydrated)
        self.assertNotIn("OUTSIDE_SECRET", hydrated)

    def test_unhappy_hydrate_skips_when_code_frame_already_present(self) -> None:
        """DADO erro já contendo code frame numerado; QUANDO hidratado; ENTÃO não duplica snippet."""
        src = self.repo / "app.py"
        src.write_text("a = 1\nb = 2\nc = 3\n", encoding="utf-8")
        text = "app.py:2: error\n  > 2 | b = 2\n"
        self.assertEqual(_flt.hydrate_error_context(text, cwd=self.repo, max_extra_bytes=1_000), "")

    def test_edge_hydrate_rejects_fifo_without_blocking(self) -> None:
        """DADO FIFO/named pipe no workspace citado em erro; QUANDO hidratado; ENTÃO rejeita sem travar."""
        if not hasattr(os, "mkfifo"):
            self.skipTest("mkfifo indisponível nesta plataforma")
        fifo_path = self.repo / "pipe.ts"
        os.mkfifo(fifo_path)
        proc = subprocess.run(
            [
                sys.executable,
                "-c",
                "import importlib.util, pathlib, sys; "
                "s=importlib.util.spec_from_file_location('f', sys.argv[1]); "
                "m=importlib.util.module_from_spec(s); s.loader.exec_module(m); "
                "assert m.hydrate_error_context('pipe.ts(1,1): error E1\\n', pathlib.Path(sys.argv[2]), 1000) == ''",
                str(FILTER_SCRIPT),
                str(self.repo),
            ],
            capture_output=True,
            text=True,
            timeout=3,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_edge_utf8_multibyte_boundaries_and_water_filling(self) -> None:
        """DADO texto com acentos, travessão e emojis; QUANDO cortado; ENTÃO UTF-8 permanece válido."""
        text = ("café — 🚀 " * 250) + "\nFIM_EMOJI_✅"
        head = _flt.slice_utf8_head(text, 101)
        tail = _flt.slice_utf8_tail(text, 101)
        self.assertLessEqual(len(head.encode("utf-8")), 101)
        self.assertLessEqual(len(tail.encode("utf-8")), 101)
        truncated, changed = _flt.truncate_head_tail(text, 600)
        self.assertTrue(changed)
        self.assertLessEqual(len(truncated.encode("utf-8")), 600)
        truncated.encode("utf-8").decode("utf-8")

        alloc = _flt.water_fill_budgets([10, 100, 100], 90)
        self.assertEqual(alloc, [10, 40, 40])
        self.assertEqual(_flt.water_fill_budgets([10, 20], 50), [10, 20])
        self.assertEqual(_flt.water_fill_budgets([10, 20], 0), [0, 0])

    def test_edge_spill_fifo_rotation_caps_at_20_files(self) -> None:
        """DADO 21 spills gravados em sequência; ENTÃO rotação FIFO mantém no máximo 20 arquivos."""
        for i in range(21):
            p = _flt.write_spill(f"payload {i}\n", label=f"run{i}", cache_dir=self.cache_dir)
            self.assertIsNotNone(p)
            time.sleep(0.005)
        spills = list((self.cache_dir / "spills").glob("*.log"))
        self.assertLessEqual(len(spills), 20)

    def test_integration_test_runner_preserves_raw_log_and_ci_semantics(self) -> None:
        """DADO suíte que imprime 30KB e falha; ENTÃO stdout truncado, exit real, CI=1 default/CI=0 preservado e log bruto integral."""
        subprocess.run(["git", "init", "-q", "-b", "dev", str(self.repo)], check=True)
        subprocess.run(["git", "-C", str(self.repo), "config", "user.name", "Tester"], check=True)
        subprocess.run(["git", "-C", str(self.repo), "config", "user.email", "t@t.local"], check=True)
        script = self.repo / "emit.py"
        script.write_text(
            "import os, sys\n"
            "print('CI_VALUE=' + repr(os.environ.get('CI')))\n"
            "print('TOP_FAILURE_MARKER')\n"
            "for i in range(500):\n"
            "    print(f'line-{i:04d} ' + 'Z' * 55)\n"
            "print('END_SUMMARY_MARKER')\n"
            "sys.exit(3)\n",
            encoding="utf-8",
        )
        subprocess.run(["git", "-C", str(self.repo), "add", "."], check=True)
        subprocess.run(["git", "-C", str(self.repo), "commit", "-qm", "init"], check=True)

        env = os.environ.copy()
        env.pop("CI", None)
        env.pop("CEH_KEEP_ENV_CI", None)
        env["CEH_CACHE_DIR"] = str(self.cache_dir)
        # Remove rtk do PATH para não interferir na captura determinística do comando
        env["PATH"] = os.pathsep.join(
            p for p in env.get("PATH", "").split(os.pathsep) if p in ("/bin", "/usr/bin") or not (Path(p) / "rtk").exists()
        )

        res = subprocess.run(["bash", str(RUNNER_SCRIPT), "python3 emit.py"], cwd=self.repo, env=env, capture_output=True, text=True)
        self.assertEqual(res.returncode, 3)
        self.assertIn("[CEH INFO] CI=1 aplicado por padrão", res.stdout)
        self.assertIn("CI_VALUE='1'", res.stdout)
        self.assertIn("EXIT CODE: 3", res.stdout)
        self.assertIn("STATUS:    FAIL", res.stdout)
        self.assertIn("Full output saved:", res.stdout)
        self.assertIn("TOP_FAILURE_MARKER", res.stdout)
        self.assertIn("END_SUMMARY_MARKER", res.stdout)
        self.assertLess(len(res.stdout.encode("utf-8")), 12_000)

        raw_log = (self.repo / ".ceh" / "last-ci-run.log").read_text(encoding="utf-8")
        self.assertGreater(len(raw_log.encode("utf-8")), 30_000)
        self.assertIn("line-0250", raw_log)

        # Verifica preservação de CI=0 explícito
        env_ci0 = env.copy()
        env_ci0["CI"] = "0"
        res_ci0 = subprocess.run(["bash", str(RUNNER_SCRIPT), "python3 emit.py"], cwd=self.repo, env=env_ci0, capture_output=True, text=True)
        self.assertEqual(res_ci0.returncode, 3)
        self.assertNotIn("[CEH INFO] CI=1 aplicado", res_ci0.stdout)
        self.assertIn("CI_VALUE='0'", res_ci0.stdout)

        # Verifica preservação de CI="" explícito
        env_ci_empty = env.copy()
        env_ci_empty["CI"] = ""
        res_empty = subprocess.run(["bash", str(RUNNER_SCRIPT), "python3 emit.py"], cwd=self.repo, env=env_ci_empty, capture_output=True, text=True)
        self.assertEqual(res_empty.returncode, 3)
        self.assertNotIn("[CEH INFO] CI=1 aplicado", res_empty.stdout)
        self.assertIn("CI_VALUE=''", res_empty.stdout)

        # Verifica opt-out CEH_KEEP_ENV_CI=1
        env_keep = env.copy()
        env_keep["CEH_KEEP_ENV_CI"] = "1"
        res_keep = subprocess.run(["bash", str(RUNNER_SCRIPT), "python3 emit.py"], cwd=self.repo, env=env_keep, capture_output=True, text=True)
        self.assertEqual(res_keep.returncode, 3)
        self.assertNotIn("[CEH INFO] CI=1 aplicado", res_keep.stdout)
        self.assertIn("CI_VALUE=None", res_keep.stdout)


if __name__ == "__main__":
    unittest.main()
