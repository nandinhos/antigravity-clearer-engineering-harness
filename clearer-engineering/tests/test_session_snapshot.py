#!/usr/bin/env python3
# ==============================================================================
# test_session_snapshot.py — Testes BDD de ceh-session-snapshot.py (Onda 8)
# ==============================================================================
"""Cobre cenários Happy, Unhappy e Edge do hook SessionStart e detector >24 KB."""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
SNAPSHOT_SCRIPT = SCRIPTS_DIR / "ceh-session-snapshot.py"

_spec = importlib.util.spec_from_file_location("ceh_session_snapshot", SNAPSHOT_SCRIPT)
assert _spec is not None and _spec.loader is not None
_snap_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_snap_mod)


class TestSessionSnapshot(unittest.TestCase):
    def setUp(self) -> None:
        self.base = Path(tempfile.mkdtemp(prefix="ceh_snap_test_")).resolve()
        self.tmp_home = self.base / "home"
        self.tmp_home.mkdir(parents=True, exist_ok=True)
        self.repo = self.base / "sample-repo"
        self.repo.mkdir(parents=True, exist_ok=True)
        self._init_git_repo(self.repo, branch="dev")

    def tearDown(self) -> None:
        shutil.rmtree(self.base, ignore_errors=True)

    def _init_git_repo(self, path: Path, branch: str = "dev") -> None:
        subprocess.run(["git", "init", "-q", "-b", branch, str(path)], check=True)
        subprocess.run(["git", "-C", str(path), "config", "user.name", "CEH Tester"], check=True)
        subprocess.run(["git", "-C", str(path), "config", "user.email", "tester@ceh.local"], check=True)
        (path / "src" / "core").mkdir(parents=True, exist_ok=True)
        (path / "src" / "core" / "app.py").write_text("print('ok')\n", encoding="utf-8")
        (path / "package.json").write_text(
            json.dumps({"name": "demo", "scripts": {"test": "pytest", "build": "tsc"}}),
            encoding="utf-8",
        )
        subprocess.run(["git", "-C", str(path), "add", "."], check=True)
        subprocess.run(["git", "-C", str(path), "commit", "-qm", "chore (repo): inicializar fixture"], check=True)

    def _run_hook(self, raw_stdin: str) -> subprocess.CompletedProcess[str]:
        env = os.environ.copy()
        env["HOME"] = str(self.tmp_home)
        for k in ("CEH_ENV", "APP_ENV", "NODE_ENV", "ENVIRONMENT", "ENV", "STAGE"):
            env.pop(k, None)
        return subprocess.run(
            [sys.executable, str(SNAPSHOT_SCRIPT)],
            input=raw_stdin,
            text=True,
            capture_output=True,
            env=env,
            timeout=10,
        )

    def _run_check_rules(self, target_dir: Path) -> subprocess.CompletedProcess[str]:
        env = os.environ.copy()
        env["HOME"] = str(self.tmp_home)
        return subprocess.run(
            [sys.executable, str(SNAPSHOT_SCRIPT), "--check-rules", str(target_dir)],
            text=True,
            capture_output=True,
            env=env,
            timeout=10,
        )

    def test_happy_git_repo_emits_compact_snapshot_without_writes(self) -> None:
        """DADO repo Git com commit, package.json e branch dev; QUANDO invocado; ENTÃO exit 0, <=1500B, DEV e zero escritas."""
        before = sorted(p.relative_to(self.repo) for p in self.repo.rglob("*"))
        proc = self._run_hook(json.dumps({"workspacePaths": [str(self.repo)]}))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        raw_out = proc.stdout.strip()
        self.assertLessEqual(len(raw_out.encode("utf-8")), 1500)

        data = json.loads(raw_out)
        self.assertIn("injectSteps", data)
        msg = data["injectSteps"][0]["systemMessage"]["systemMessage"]
        self.assertIn("[CEH startup snapshot]", msg)
        self.assertIn("env=DEV", msg)
        self.assertIn("branch=dev", msg)
        self.assertIn("npm:test,build", msg)
        self.assertIn("src/[core]", msg)

        after = sorted(p.relative_to(self.repo) for p in self.repo.rglob("*"))
        self.assertEqual(before, after, "Hook SessionStart não pode escrever arquivos no workspace.")

    def test_happy_production_branch_labeled_prod(self) -> None:
        """DADO repo na branch main; QUANDO invocado; ENTÃO exibe env=PROD."""
        prod_repo = self.base / "prod-repo"
        prod_repo.mkdir(parents=True, exist_ok=True)
        self._init_git_repo(prod_repo, branch="main")
        proc = self._run_hook(json.dumps({"cwd": str(prod_repo)}))
        self.assertEqual(proc.returncode, 0)
        msg = json.loads(proc.stdout)["injectSteps"][0]["systemMessage"]["systemMessage"]
        self.assertIn("env=PROD", msg)
        self.assertIn("branch=main", msg)

    def test_unhappy_invalid_json_empty_or_subagent_returns_empty_object(self) -> None:
        """DADO stdin vazio, JSON inválido ou isSubagent=true; QUANDO executado; ENTÃO exit 0 e stdout '{}'."""
        for bad_input in ("", "   \n", "{not-json", "[]", json.dumps({"cwd": str(self.repo), "isSubagent": True})):
            with self.subTest(bad_input=bad_input):
                proc = self._run_hook(bad_input)
                self.assertEqual(proc.returncode, 0)
                self.assertEqual(proc.stdout.strip(), "{}")

    def test_edge_skipped_system_and_gemini_workspaces(self) -> None:
        """DADO $HOME, /, /tmp ou ~/.gemini/sub; QUANDO executado; ENTÃO retorna '{}'."""
        gemini_sub = self.tmp_home / ".gemini" / "config"
        gemini_sub.mkdir(parents=True, exist_ok=True)
        for skipped in (str(self.tmp_home), "/", "/tmp", str(gemini_sub), str(self.base / "inexistente")):
            with self.subTest(workspace=skipped):
                proc = self._run_hook(json.dumps({"cwd": skipped}))
                self.assertEqual(proc.returncode, 0)
                self.assertEqual(proc.stdout.strip(), "{}")

    def test_edge_oversized_rules_regular_warns_and_symlink_ignored(self) -> None:
        """DADO symlink >24KB e arquivo regular =24001B; QUANDO executado; ENTÃO symlink é ignorado e regular emite [WARN]."""
        external_big = self.base / "external_big.md"
        external_big.write_text("x" * 25_000, encoding="utf-8")

        # Caso 1: apenas symlink para arquivo grande -> não deve alertar
        link_ws = self.base / "link-ws"
        link_ws.mkdir(parents=True, exist_ok=True)
        os.symlink(external_big, link_ws / "AGENTS.md")
        hits_link = _snap_mod.detect_oversized_rules(link_ws, home_dir=self.tmp_home)
        self.assertEqual(hits_link, [], "detect_oversized_rules nunca deve seguir symlinks.")

        # Caso 2: arquivo regular com 24.001 bytes -> deve alertar no snapshot e em --check-rules (exit 0)
        (self.repo / "AGENTS.md").write_text("a" * 24_001, encoding="utf-8")
        proc_check = self._run_check_rules(self.repo)
        self.assertEqual(proc_check.returncode, 0)
        self.assertIn("[WARN]", proc_check.stdout)
        self.assertIn("AGENTS.md", proc_check.stdout)
        self.assertIn("24001", proc_check.stdout)

        proc_hook = self._run_hook(json.dumps({"cwd": str(self.repo)}))
        self.assertEqual(proc_hook.returncode, 0)
        msg = json.loads(proc_hook.stdout)["injectSteps"][0]["systemMessage"]["systemMessage"]
        self.assertIn("[WARN] rules>24000B", msg)
        self.assertIn("AGENTS.md (24001B)", msg)

    def test_edge_large_status_and_commit_stay_within_1500_bytes(self) -> None:
        """DADO muitas alterações UTF-8 no repo; QUANDO snapshot é gerado; ENTÃO JSON <= 1500 B e UTF-8 válido."""
        for idx in range(20):
            (self.repo / f"arquivo_muito_longo_ação_{idx:02d}_🔥.txt").write_text("dados\n", encoding="utf-8")
        proc = self._run_hook(json.dumps({"cwd": str(self.repo)}))
        self.assertEqual(proc.returncode, 0)
        encoded = proc.stdout.strip().encode("utf-8")
        self.assertLessEqual(len(encoded), 1500)
        parsed = json.loads(encoded.decode("utf-8"))
        self.assertIn("injectSteps", parsed)

    def test_edge_git_status_failure_reports_unavailable_instead_of_clean(self) -> None:
        """DADO falha/timeout de git status --short; QUANDO build_snapshot roda; ENTÃO informa status: unavailable (nunca clean)."""
        orig_runner = _snap_mod._run_git_hardened

        def fake_git(ws: Path, args: list[str], timeout_s: float = 0.35) -> str | None:
            if args == ["status", "--short"]:
                return None
            return orig_runner(ws, args, timeout_s=timeout_s)

        _snap_mod._run_git_hardened = fake_git
        try:
            raw = _snap_mod.build_snapshot(self.repo)
        finally:
            _snap_mod._run_git_hardened = orig_runner

        msg = json.loads(raw)["injectSteps"][0]["systemMessage"]["systemMessage"]
        self.assertIn("status: unavailable", msg)
        self.assertNotIn("status: clean", msg)


if __name__ == "__main__":
    unittest.main()
