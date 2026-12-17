---
trigger: model_decision
description: Padrões de código, tipagem estrita, root-cause first e subprocessos seguros.
---

# Coding Policy

- **Inspect Before Edit**: leia arquivos alvo, chamadores e testes antes de editar; siga padrões e injeção existentes.
- **Tipagem & Defesa**: tipagem forte explícita; evite `any`/`mixed`/`dynamic` sem narrowing na borda; fail-fast para nulos, listas vazias, timeouts e desconexões.
- **Arquitetura**: isole regras de negócio de persistência/transporte; conecte recursos externos apenas no primeiro uso operacional (nunca em import, build ou testes unitários sem I/O).
- **Root-Cause First**: Sintoma -> Reprodução -> Observação -> Hipótese -> Causa Raiz -> Teste de Regressão -> Correção Mínima.
