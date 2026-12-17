---
trigger: model_decision
description: Padrões de verificação determinística, cenários de borda e auto-reparo de testes.
---

# Testing Policy

- **Registro Obrigatório**: só declare "testado" após execução real reportando `COMMAND`, `EXIT CODE` e `RESULT` (executados, passaram, falharam, ignorados).
- **Cobertura**: cubra *happy path*, *unhappy path*, nulos, vazios e limites numéricos; evite mocks que ocultem falhas de integração.
- **Auto-Reparo**: em falha, execute 1 iteração cirúrgica baseada no stack trace; persistindo a falha, acione checkpoint com diagnóstico.
- **Zero Fake Pass**: nunca omita falhas; sem ambiente/dependência, reporte `NOT RUN` com o motivo técnico.
