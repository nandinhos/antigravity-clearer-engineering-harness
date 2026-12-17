---
trigger: model_decision
description: Classificação de evidências (OBSERVED/INFERRED/UNKNOWN) e auditoria de claims.
---

# Evidence Policy

- **Classificação**: `OBSERVED` (lido/executado) | `INFERRED` (deduzido, requer validação) | `UNKNOWN` (ausente no repositório/contexto).
- **Proibição de Hallucination Coding**: nunca invente assinaturas, tipos, módulos ou variáveis; ausências devem ser registradas como `UNKNOWN` ou `NOT FOUND`. Nunca promova `UNKNOWN` para `OBSERVED` sem evidência direta.
- **Claims**: `SUPPORTED` (prova direta) | `PARTIALLY_SUPPORTED` (indício parcial) | `UNSUPPORTED` (sem comprovação).
