#!/usr/bin/env python3
# ==============================================================================
# base.py — Host Adapter Contract (PR-14/15)
# ==============================================================================
"""
Abstract contract for host-specific hook adapters.
Each host (Google Antigravity, Claude Code, Muse) implements detect, parse, and render.
Isolates host-specific schemas and exit codes from the agnostic CEH core engine.
"""

from __future__ import annotations

import os
import re
from abc import ABC, abstractmethod
from typing import Any
from pathlib import Path

from ceh_core.engine import Request, Decision
from ceh_core.environment import resolve_target_context
from ceh_core.git_invocation import resolve_git_invocation
from ceh_core.lexer import resolve_command_head, split_shell_pipeline
from ceh_core.normalize import tokenize_command
from ceh_core.subcommand import extract_shell_c_command

_UNRESOLVED_PUSH_MSG = "[CEH PRE-PUSH CI GATE] ⛔ Push bloqueado: repositório de destino não resolvido a partir do hook."
_WRAPPED_EXEC_HEADS = {"sh", "bash", "zsh", "dash", "ksh", "mksh", "ash", "fish", "csh", "tcsh", "eval", "env", "sudo", "su", "watch", "deno", "bun", "node", "nodejs", "perl", "ruby", "awk", "gawk", "mawk", "nawk"}


def resolve_wrapped_git_push(seg: str, probe_base: Path, depth: int = 0) -> tuple[list[Path], bool]:
    """Desembrulha wrappers shell (bash -c, eval, env -S) para validar git push com cwd nao resolvido."""
    if depth > 3:
        raise ValueError(_UNRESOLVED_PUSH_MSG)
    toks = tokenize_command(seg, posix=True)
    if toks:
        wrap_base, _, w_unres, _, _, _ = resolve_target_context(toks, probe_base)
        if not w_unres and wrap_base != probe_base and wrap_base.is_dir():
            probe_base = wrap_base
    inner = extract_shell_c_command(seg)
    if inner is None:
        _, inner = resolve_command_head(toks) if toks else (0, None)
    if inner is None:
        head_base = os.path.basename(toks[0]).lower() if toks else ""
        if head_base in _WRAPPED_EXEC_HEADS or head_base.startswith(("python", "php")):
            raise ValueError(_UNRESOLVED_PUSH_MSG)
        return [], False
    subsegs, split_err = split_shell_pipeline(inner)
    if split_err or not subsegs:
        raise ValueError(_UNRESOLVED_PUSH_MSG)
    roots: list[Path] = []
    all_git = True
    cur_base = probe_base
    for subseg in subsegs:
        sub_toks = tokenize_command(subseg, posix=True)
        next_base, _, is_unres, is_pers, _, _ = resolve_target_context(sub_toks, cur_base)
        seg_base = next_base if (not is_unres and next_base != cur_base and next_base.is_dir()) else cur_base
        if is_pers:
            if not is_unres and next_base.is_dir():
                cur_base = next_base
            else:
                all_git = False
            continue
        is_git, subcmd, _, repo_root, _, git_err = resolve_git_invocation(subseg, base_cwd=seg_base)
        if git_err and re.search(r"\bpush\b", subseg):
            raise ValueError(_UNRESOLVED_PUSH_MSG)
        if is_git and subcmd == "push":
            if repo_root is None or not (repo_root / ".git").exists():
                raise ValueError(_UNRESOLVED_PUSH_MSG)
            roots.append(repo_root.resolve())
        elif is_git and repo_root is not None and (repo_root / ".git").exists():
            roots.append(repo_root.resolve())
        elif re.search(r"\bgit\b[\s\S]*\bpush\b", subseg):
            w_roots, w_all = resolve_wrapped_git_push(subseg, seg_base, depth + 1)
            roots.extend(w_roots)
            if not w_all:
                all_git = False
        else:
            all_git = False
    return roots, all_git


def resolve_push_target_for_unresolved_cwd(
    cmd_line: str,
    target_dir: Path | None,
    explicit_env: str | None,
) -> tuple[Path | None, str | None]:
    """Resolve repositório alvo único para comandos git push quando o hook não informa cwd confiável."""
    probe_base = target_dir if target_dir is not None else Path("/__ceh_unresolved_cwd__")
    segments, split_err = split_shell_pipeline(cmd_line)
    if split_err or segments is None:
        if re.search(r"\bgit\s+push\b", cmd_line):
            raise ValueError(_UNRESOLVED_PUSH_MSG)
        segments = []
    resolved_roots: list[Path] = []
    all_segments_resolved_git = bool(segments)
    for seg in segments:
        is_git, subcmd, _, repo_root, _, git_err = resolve_git_invocation(seg, base_cwd=probe_base)
        if git_err and re.search(r"\bpush\b", seg):
            raise ValueError(_UNRESOLVED_PUSH_MSG)
        if is_git and subcmd == "push":
            if repo_root is None or not (repo_root / ".git").exists():
                raise ValueError(_UNRESOLVED_PUSH_MSG)
            resolved_roots.append(repo_root.resolve())
        elif is_git and repo_root is not None and (repo_root / ".git").exists():
            resolved_roots.append(repo_root.resolve())
        else:
            if not is_git and re.search(r"\bgit\b[\s\S]*\bpush\b", seg):
                w_roots, w_all = resolve_wrapped_git_push(seg, probe_base)
                resolved_roots.extend(w_roots)
                if not w_all:
                    all_segments_resolved_git = False
            else:
                all_segments_resolved_git = False
    if all_segments_resolved_git and len(set(resolved_roots)) == 1:
        return resolved_roots[0], None
    return target_dir, explicit_env


class HostAdapter(ABC):
    """Contrato abstrato de adaptador de host sob o protocolo CLEARER."""

    @property
    @abstractmethod
    def name(self) -> str:
        """Nome canônico do host (ex: 'antigravity', 'claude_code', 'muse')."""
        ...

    @abstractmethod
    def detect(self, payload: Any) -> bool:
        """
        Retorna True se o payload pertence a este host.
        A detecção deve ser puramente baseada no payload sempre que possível.
        """
        ...

    @abstractmethod
    def parse(self, payload: dict[str, Any]) -> Request:
        """
        Converte o payload de hook específico do host em um objeto Request do CEH Core.
        Lança ValueError em caso de payload estruturalmente inválido ou ferramenta desconhecida.
        """
        ...

    @abstractmethod
    def resolve_target(self, payload: dict[str, Any]) -> tuple[Path | None, str | None, bool]:
        """
        Resolve o diretório alvo de execução a partir do payload do host.
        Retorna: (target_path, explicit_env, force_deny_push)
        """
        ...

    @abstractmethod
    def render(self, decision: Decision, payload: dict[str, Any] | None = None) -> tuple[dict[str, Any], int]:
        """
        Converte a decisão agnóstica do CEH Core no formato de resposta e código de saída exigidos pelo host.
        Retorna: (response_dict, exit_code)
        """
        ...

    @abstractmethod
    def render_error(self, message: str, payload: dict[str, Any] | None = None) -> tuple[dict[str, Any], int]:
        """
        Renderiza uma resposta de negação/erro em formato nativo do host com código de saída de segurança.
        Retorna: (response_dict, exit_code)
        """
        ...
