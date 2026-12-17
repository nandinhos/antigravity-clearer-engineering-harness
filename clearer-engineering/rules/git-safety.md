---
trigger: model_decision
description: Segurança Git, proteção de working tree e padrão obrigatório de commits em pt-BR.
---

# Git Safety Policy

- **Inspeção Prévia**: rode `git status --short` e `git branch --show-current` antes de editar; nunca descarte trabalho alheio sem autorização.
- **Revisão Final**: execute `git diff --stat` e `git diff --check` antes de concluir.
- **Padrão de Commit (pt-BR)**: 1ª linha `<prefixo> (<escopo>): <descrição>` (3+ palavras, <= 72 chars; prefixos `feat|fix|refactor|docs|test|style|perf|chore`) + corpo em bullets (`- ...`). Proibido emojis e rodapés de co-autoria (`Co-Authored-By`, `Claude-Session`).
