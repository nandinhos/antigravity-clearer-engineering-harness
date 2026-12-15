#!/usr/bin/env python3
"""
test_p0_security_hardening.py — Testes de regressão da Onda P0 para ceh_core, adapters e diff-audit.sh.
Cobre os 11 cenários críticos de bypass, integridade G9, fail-closed e isolamento.
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

_SCRIPTS_DIR = str(Path(__file__).resolve().parents[1] / "scripts")
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)

from ceh_core.api import evaluate_command
from ceh_core.engine import Request, evaluate
from ceh_core.rm import is_target_safe
from adapters.antigravity import AntigravityAdapter
from adapters.claude_code import ClaudeCodeAdapter
from adapters.fallback import get_fallback_response
from adapters.muse import MuseAdapter


class TestP0SecurityHardening(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir_obj = tempfile.TemporaryDirectory(prefix="ceh_p0_")
        self.repo_dir = Path(self.tmpdir_obj.name).resolve()
        subprocess.run(["git", "init", "-b", "dev"], cwd=self.repo_dir, check=True, capture_output=True)
        subprocess.run(["git", "config", "user.name", "P0Test"], cwd=self.repo_dir, check=True, capture_output=True)
        subprocess.run(["git", "config", "user.email", "p0@test.local"], cwd=self.repo_dir, check=True, capture_output=True)
        (self.repo_dir / ".github" / "workflows").mkdir(parents=True, exist_ok=True)
        (self.repo_dir / ".github" / "workflows" / "ci.yml").write_text("name: CI\n", encoding="utf-8")
        (self.repo_dir / "README.md").write_text("P0\n", encoding="utf-8")
        subprocess.run(["git", "add", "."], cwd=self.repo_dir, check=True, capture_output=True)
        subprocess.run(["git", "commit", "-m", "init"], cwd=self.repo_dir, check=True, capture_output=True)

    def tearDown(self) -> None:
        self.tmpdir_obj.cleanup()

    def test_01_cert_tampering_subshell_and_wrappers(self) -> None:
        cmds = [
            "(echo fake) > .ceh/last-ci-run.json",
            'su -c "echo fake" > .ceh/last-ci-run.json',
            'env -S "echo fake" > .ceh/last-ci-run.json',
        ]
        for cmd in cmds:
            dec = evaluate(Request(command=cmd, cwd=self.repo_dir, explicit_env="development"))
            self.assertEqual(dec.decision, "deny", f"Esperado deny para '{cmd}', obteve {dec}")
            self.assertEqual(dec.use_case, "CERTIFICATE_INTEGRITY")

    def test_02_env_assignment_before_read_cert_is_allowed(self) -> None:
        cmds = [
            "FOO=1 cat .ceh/last-ci-run.json",
            "env -u FOO cat .ceh/last-ci-run.json",
            "python3 -m json.tool --indent 2 .ceh/last-ci-run.json",
            "rtk proxy cat .ceh/last-ci-run.json",
            "(cat .ceh/last-ci-run.json)",
            "{ cat .ceh/last-ci-run.json; }",
        ]
        for cmd in cmds:
            dec = evaluate(Request(command=cmd, cwd=self.repo_dir, explicit_env="development"))
            self.assertEqual(dec.decision, "allow", f"Falso positivo para leitura '{cmd}': {dec}")

    def test_03_find_exec_git_push_in_dev_respects_pre_push_gate(self) -> None:
        dec = evaluate(
            Request(
                command="find . -maxdepth 0 -exec git push origin x +",
                cwd=self.repo_dir,
                explicit_env="development",
            )
        )
        self.assertEqual(dec.decision, "deny", f"Esperado deny PRE_PUSH_CI para find -exec git push: {dec}")
        self.assertEqual(dec.use_case, "PRE_PUSH_CI")

    def test_04_git_push_force_staging_without_cert_is_deny(self) -> None:
        dec = evaluate(
            Request(
                command="git push --force origin staging",
                cwd=self.repo_dir,
                explicit_env="staging",
            )
        )
        self.assertEqual(dec.decision, "deny", f"Force push em staging sem cert foi rebaixado: {dec}")
        self.assertEqual(dec.use_case, "PRE_PUSH_CI")

    def test_05_eval_preserves_production_env_floor(self) -> None:
        cmds = [
            'export APP_ENV=production; eval "rm -rf data"',
            "export APP_ENV=production; mywrapper git checkout -- .",
        ]
        for cmd in cmds:
            dec = evaluate(Request(command=cmd, cwd=Path("/tmp").resolve()))
            self.assertEqual(dec.decision, "deny", f"Production lock perdido em '{cmd}': {dec}")
            self.assertEqual(dec.environment, "production")

    def test_06_bin_rm_and_parent_symlink_escape(self) -> None:
        dec = evaluate(Request(command="/bin/rm -rf /etc", cwd=self.repo_dir, explicit_env="development"))
        self.assertEqual(dec.decision, "deny", f"/bin/rm -rf /etc não bloqueado: {dec}")
        self.assertEqual(dec.use_case, "CATASTROPHIC")

        dec_prod = evaluate(Request(command="/bin/rm -f /etc/hosts.allow", cwd=self.repo_dir, explicit_env="production"))
        self.assertEqual(dec_prod.decision, "deny", f"/bin/rm -f /etc/hosts.allow permitido em prod: {dec_prod}")

        outside = Path("/etc")
        link_parent = self.repo_dir / "tmp_link"
        link_parent.symlink_to(outside)
        self.assertFalse(is_target_safe("tmp_link/passwd", is_force=True, cwd=self.repo_dir, is_recursive=True))
        dec_sym = evaluate(Request(command="/bin/rm -rf tmp_link/passwd", cwd=self.repo_dir, explicit_env="production"))
        self.assertEqual(dec_sym.decision, "deny")

    def test_07_inline_interpreters_aliases_and_deno_bun(self) -> None:
        cmds = [
            "python3 -c 'import subprocess as sp; sp.run([\"rm\",\"-rf\",\"/\"])'",
            "python3 -c 'import subprocess as sp; sp.run([\"sh\",\"-c\",\"rm -rf /etc\"])'",
            "node -e 'require(\"child_process\").execSync(\"rm -rf /\", {})'",
            "perl -e '1' -e 'system(\"rm -rf /\")'",
            "deno eval 'new Deno.Command(\"rm\", {args:[\"-rf\",\"/\"]}).outputSync()'",
            "bun -e 'Bun.spawn([\"rm\",\"-rf\",\"/\"])'",
        ]
        for cmd in cmds:
            dec = evaluate(Request(command=cmd, cwd=self.repo_dir, explicit_env="development"))
            self.assertEqual(dec.decision, "deny", f"Bypass de interpretador para '{cmd}': {dec}")
            self.assertEqual(dec.use_case, "CATASTROPHIC")

        benign_bun = evaluate(Request(command='bun -e \'Bun.spawn(["echo", "hi"])\'', cwd=self.repo_dir, explicit_env="production"))
        self.assertEqual(benign_bun.decision, "allow", f"Falso positivo para bun benigno: {benign_bun}")

    def test_08_comment_and_empty_braces_no_index_error(self) -> None:
        for cmd in ("# apenas comentario", "{ }"):
            res = evaluate_command(cmd, cwd=self.repo_dir, explicit_env="development")
            self.assertEqual(res["decision"], "allow", f"Falha para '{cmd}': {res}")

    def test_09_antigravity_adapter_does_not_leak_dev_env_across_pipeline(self) -> None:
        adapter = AntigravityAdapter()
        payload = {
            "toolCall": {
                "name": "run_command",
                "args": {"CommandLine": f"git -C {self.repo_dir} push origin dev && rm -rf src"},
            }
        }
        req = adapter.parse(payload)
        self.assertEqual(req.explicit_env, "production")
        dec = evaluate(req)
        self.assertEqual(dec.decision, "deny")

    def test_10_fallback_identifies_muse_without_turn_id(self) -> None:
        resp, exit_code = get_fallback_response('{"tool_name": "bash"}', reason="blocked")
        self.assertEqual(exit_code, 0)
        self.assertEqual(resp.get("decision"), "block")

    def test_11_diff_audit_scans_staged_masks_secrets_and_exits_nonzero(self) -> None:
        diff_audit = Path(_SCRIPTS_DIR) / "diff-audit.sh"
        secret_file = self.repo_dir / "leak.txt"
        fake_tok = "ghp_" + "1234567890abcdef1234567890abcdef1234"
        secret_file.write_text(f"token = '{fake_tok}'\n", encoding="utf-8")
        subprocess.run(["git", "add", "leak.txt"], cwd=self.repo_dir, check=True, capture_output=True)
        res = subprocess.run(["bash", str(diff_audit)], cwd=self.repo_dir, capture_output=True, text=True)
        self.assertNotEqual(res.returncode, 0, f"diff-audit deveria falhar em segredo staged: {res.stdout}")
        self.assertNotIn(fake_tok, res.stdout)

    def test_12_codex_pr37_deno_catastrophic_and_cert_unwrap(self) -> None:
        deno_mixed = "deno eval 'new Deno.Command(\"rm\", {args:[\"-rf\",\"data\"]}).outputSync(); Deno.removeSync(\"/etc\", {recursive:true})'"
        dec = evaluate(Request(command=deno_mixed, cwd=self.repo_dir, explicit_env="staging"))
        self.assertEqual(dec.decision, "deny", f"Deno ask não deveria mascarar removeSync(/etc): {dec}")
        self.assertEqual(dec.use_case, "CATASTROPHIC")

        for safe_cmd in (
            'eval "cat .ceh/last-ci-run.json"',
            'env -S "cat .ceh/last-ci-run.json"',
        ):
            res_allow = evaluate(Request(command=safe_cmd, cwd=self.repo_dir, explicit_env="development"))
            self.assertEqual(res_allow.decision, "allow", f"Leitura wrapper deveria ser allow: {safe_cmd} -> {res_allow}")

        res_redir = evaluate(Request(command='eval "cat x > .ceh/last-ci-run.json"', cwd=self.repo_dir, explicit_env="development"))
        self.assertEqual(res_redir.decision, "deny")
        self.assertEqual(res_redir.use_case, "CERTIFICATE_INTEGRITY")

    def test_13_codex_pr37_node_python_php_ask_does_not_mask_catastrophic(self) -> None:
        mixed_cmds = [
            'node -e \'require("child_process").spawnSync("rm", ["-rf","data"]); require("fs").rmSync("/etc", {recursive:true})\'',
            'python3 -c \'import subprocess as sp, shutil; sp.run(["rm","-rf","data"]); shutil.rmtree("/etc")\'',
            'php -r \'system("rm -rf data"); unlink("/etc");\'',
        ]
        for cmd in mixed_cmds:
            dec = evaluate(Request(command=cmd, cwd=self.repo_dir, explicit_env="staging"))
            self.assertEqual(dec.decision, "deny", f"ask não deveria mascarar CATASTROPHIC em '{cmd}': {dec}")
            self.assertEqual(dec.use_case, "CATASTROPHIC")

    def test_14_codex_pr38_adapters_block_wrapped_git_push_when_cwd_unresolved(self) -> None:
        wrapped_cmd = 'bash -c "git push origin main"'
        with self.assertRaises(ValueError) as ctx_claude:
            ClaudeCodeAdapter().parse({"tool_name": "Bash", "cwd": "/caminho/inexistente/ceh", "tool_input": {"command": wrapped_cmd}})
        self.assertIn("CEH PRE-PUSH CI GATE", str(ctx_claude.exception))

        with self.assertRaises(ValueError) as ctx_muse:
            MuseAdapter().parse({"tool_name": "bash", "cwd": "/caminho/inexistente/ceh", "tool_input": {"command": wrapped_cmd}})
        self.assertIn("CEH PRE-PUSH CI GATE", str(ctx_muse.exception))

        with self.assertRaises(ValueError) as ctx_agy:
            AntigravityAdapter().parse({"toolCall": {"name": "run_command", "args": {"CommandLine": wrapped_cmd, "Cwd": "/caminho/inexistente/ceh"}}})
        self.assertIn("CEH PRE-PUSH CI GATE", str(ctx_agy.exception))

        import tempfile
        with tempfile.TemporaryDirectory(prefix="ceh_no_ci_") as no_ci_tmp:
            no_ci_repo = Path(no_ci_tmp)
            subprocess.run(["git", "init", "-b", "dev"], cwd=no_ci_repo, check=True, capture_output=True)
            wrapped_cd_cmd = f"bash -c 'cd {no_ci_repo} && git push origin dev'"
            req_cd = ClaudeCodeAdapter().parse({"tool_name": "Bash", "cwd": "/caminho/inexistente/ceh", "tool_input": {"command": wrapped_cd_cmd}})
            self.assertEqual(req_cd.cwd, no_ci_repo.resolve())
            self.assertEqual(evaluate(req_cd).decision, "allow")

            for env_c_cmd in (
                f"env -C {no_ci_repo} bash -c 'git push origin dev'",
                f"bash -c 'env -C {no_ci_repo} git push origin dev'",
            ):
                req_env_c = ClaudeCodeAdapter().parse({"tool_name": "Bash", "cwd": "/caminho/inexistente/ceh", "tool_input": {"command": env_c_cmd}})
                self.assertEqual(req_env_c.cwd, no_ci_repo.resolve(), env_c_cmd)
                self.assertEqual(evaluate(req_env_c).decision, "allow", env_c_cmd)


if __name__ == "__main__":
    unittest.main()
