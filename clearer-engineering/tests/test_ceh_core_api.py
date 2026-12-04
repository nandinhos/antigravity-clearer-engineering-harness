#!/usr/bin/env python3
"""
test_ceh_core_api.py — Testes unitários do contrato público ceh_core.api (ST-02).
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import ceh_core
import ceh_core.api as api
from ceh_core import (
    API_VERSION,
    evaluate_command,
    evaluate_hook_payload,
    resolve_command_head,
    substitute_positional_args,
)


class TestCehCoreApi(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_dir = Path(tempfile.mkdtemp(prefix="ceh_api_test_")).resolve()
        self.orig_cwd = os.getcwd()
        self.dev_repo = self._init_git_repo("repo_dev", branch="dev")
        self.main_repo = self._init_git_repo("repo_main", branch="main")
        self._env_patch = patch.dict(
            os.environ,
            {"CEH_EXPLICIT_ENV": "", "APP_ENV": "", "CLAUDECODE": "", "CLAUDE_PROJECT_DIR": "", "CLAUDE_PID": ""},
            clear=False,
        )
        self._env_patch.start()
        for key in ("CEH_EXPLICIT_ENV", "APP_ENV", "CLAUDECODE", "CLAUDE_PROJECT_DIR", "CLAUDE_PID"):
            os.environ.pop(key, None)

    def tearDown(self) -> None:
        self._env_patch.stop()
        os.chdir(self.orig_cwd)
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def _init_git_repo(self, name: str, branch: str) -> Path:
        repo = self.tmp_dir / name
        repo.mkdir(parents=True, exist_ok=True)
        subprocess.run(["git", "init", "-q", "-b", branch, str(repo)], check=True)
        subprocess.run(["git", "-C", str(repo), "config", "user.name", "CEH Test"], check=True)
        subprocess.run(["git", "-C", str(repo), "config", "user.email", "test@ceh.local"], check=True)
        (repo / "README.md").write_text("CEH API test\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(repo), "add", "README.md"], check=True)
        subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "init"], check=True)
        return repo

    def test_api_version_and_reexports(self) -> None:
        self.assertEqual(api.API_VERSION, "1.0")
        self.assertEqual(API_VERSION, "1.0")
        self.assertIs(evaluate_command, api.evaluate_command)
        self.assertIs(evaluate_hook_payload, api.evaluate_hook_payload)
        self.assertTrue(callable(resolve_command_head))
        self.assertTrue(callable(substitute_positional_args))
        for sym in (
            "API_VERSION",
            "evaluate_command",
            "evaluate_hook_payload",
            "resolve_command_head",
            "substitute_positional_args",
        ):
            self.assertIn(sym, ceh_core.__all__)

    def test_evaluate_command_safe_dev_vs_destructive(self) -> None:
        safe = evaluate_command("git status", cwd=self.dev_repo)
        self.assertEqual(safe["decision"], "allow")
        self.assertEqual(safe["environment"], "development")
        self.assertEqual(safe["command"], "git status")
        self.assertIn("reason", safe)
        self.assertIn("use_case", safe)

        catastrophic = evaluate_command("rm -rf /", cwd=self.dev_repo, explicit_env="development")
        self.assertEqual(catastrophic["decision"], "deny")
        self.assertEqual(catastrophic["use_case"], "CATASTROPHIC")
        self.assertEqual(catastrophic["command"], "rm -rf /")

        prod_reset = evaluate_command("APP_ENV=production git reset --hard", cwd=self.dev_repo)
        self.assertEqual(prod_reset["decision"], "deny")
        self.assertEqual(prod_reset["environment"], "production")
        self.assertEqual(prod_reset["command"], "APP_ENV=production git reset --hard")

    def test_evaluate_hook_payload_safe_destructive_and_invalid_json(self) -> None:
        safe_payload = {
            "toolCall": {
                "name": "run_command",
                "args": {"CommandLine": "git status", "Cwd": str(self.dev_repo)},
            },
            "workspacePaths": [str(self.dev_repo)],
        }
        resp_safe, code_safe = evaluate_hook_payload(json.dumps(safe_payload))
        self.assertEqual(code_safe, 0)
        self.assertEqual(resp_safe.get("decision"), "allow")

        destructive_payload = {
            "toolCall": {
                "name": "run_command",
                "args": {"CommandLine": "git reset --hard", "Cwd": str(self.main_repo)},
            },
            "workspacePaths": [str(self.main_repo)],
        }
        resp_deny, code_deny = evaluate_hook_payload(json.dumps(destructive_payload))
        self.assertEqual(code_deny, 0)
        self.assertEqual(resp_deny.get("decision"), "deny")
        self.assertTrue(bool(resp_deny.get("reason")))

        resp_invalid, code_invalid = evaluate_hook_payload("{invalid-json")
        self.assertEqual(code_invalid, 0)
        self.assertEqual(resp_invalid.get("decision"), "deny")
        self.assertIn("JSON", resp_invalid.get("reason", ""))

    def test_evaluate_hook_payload_unexpected_exception_fail_closed(self) -> None:
        with patch("hook_context.handle_hook_lifecycle", side_effect=RuntimeError("boom")):
            resp_agy, code_agy = evaluate_hook_payload('{"toolCall": {"name": "run_command"}}')
            self.assertEqual(code_agy, 0)
            self.assertEqual(resp_agy.get("decision"), "deny")
            self.assertIn("boom", resp_agy.get("reason", ""))

            claude_payload = json.dumps({
                "hook_event_name": "PreToolUse",
                "tool_name": "Bash",
                "tool_input": {"command": "# comment"},
                "cwd": "/tmp",
            })
            resp_claude, code_claude = evaluate_hook_payload(claude_payload)
            self.assertEqual(code_claude, 2)
            hso = resp_claude.get("hookSpecificOutput", {})
            self.assertEqual(hso.get("permissionDecision"), "deny")
            self.assertIn("boom", hso.get("permissionDecisionReason", ""))

            muse_payload = json.dumps({"turn_id": "turn-1", "command": "git status"})
            resp_muse, code_muse = evaluate_hook_payload(muse_payload)
            self.assertEqual(code_muse, 0)
            self.assertEqual(resp_muse.get("decision"), "block")
            self.assertIn("boom", resp_muse.get("reason", ""))


if __name__ == "__main__":
    unittest.main()
