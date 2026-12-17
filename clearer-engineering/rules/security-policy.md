---
trigger: model_decision
description: Engenharia defensiva, vetores de ataque e permissão de artefatos sensíveis.
---

# Security Policy

- **Security by Default**: trate entradas, uploads, parâmetros de URL e consultas como não confiáveis; tarefas de auth, permissões, sessões ou criptografia são `HIGH`.
- **Vetores Críticos**: use queries parametrizadas (anti-SQLi), evite shell strings dinâmicas (anti-Command Injection), escape saídas (anti-XSS), valide autorização no backend e nunca comite segredos.
- **Artefatos Sensíveis**: relatórios de segurança/auditoria exigem `chmod 0600` pós-escrita comprovado fisicamente via `stat`.
