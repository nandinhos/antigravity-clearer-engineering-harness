"""
ceh_core/api.py — Contrato público estável de avaliação do CLEARER Engineering Harness (CEH).
Agnóstico a host: sem referências a formatos específicos de integração.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

API_VERSION = "1.0"

__all__ = ["API_VERSION", "evaluate_hook_payload", "evaluate_command"]


def evaluate_hook_payload(raw_json: str) -> tuple[dict[str, Any], int]:
    """Avalia payload JSON bruto de hook com garantia fail-closed."""
    try:
        from ceh_core.engine import evaluate
        from hook_context import handle_hook_lifecycle

        return handle_hook_lifecycle(raw_json, evaluate)
    except Exception as exc:
        reason = (
            f"[CEH SAFETY GATE ERROR] Exceção inesperada na API ({exc}). "
            "Execução bloqueada (fail-closed)."
        )
        try:
            from adapters.fallback import get_fallback_response

            return get_fallback_response(raw_json, reason)
        except Exception:
            return ({"decision": "deny", "reason": reason}, 0)


def evaluate_command(
    command: str,
    cwd: Path | str | None = None,
    explicit_env: str | None = None,
) -> dict[str, Any]:
    """Avalia um comando shell contra o motor agnóstico CEH Core."""
    from ceh_core.engine import Request, evaluate

    req = Request(command=command, cwd=cwd, explicit_env=explicit_env)
    dec = evaluate(req)
    return {
        "decision": dec.decision,
        "reason": dec.reason,
        "environment": dec.environment,
        "use_case": dec.use_case,
        "command": command,
    }
