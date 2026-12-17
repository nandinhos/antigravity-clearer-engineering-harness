---
trigger: model_decision
description: Detalhes de execução do protocolo CLEARER e exceções de Risk Dial.
---

# Core Engineering & CLEARER Protocol

- **Ciclo Contínuo (`MEDIUM`)**: execute `Inspect -> Plan -> Implement -> Test -> Review (diff-audit.sh) -> Validate -> Report` em turno único com escopo delimitado.
- **Zero-Decision Rule (SDD 2.0)**: `Plan` congela arquivos, schemas, rotas e bordas; desvios imprevisíveis acionam exceção em vez de improviso.
- **Escalonamento (`HIGH`)**: componentes críticos (auth, pagamentos, concorrência, migrações destrutivas) exigem subagentes isolados, revisão adversarial e checkpoint humano.
