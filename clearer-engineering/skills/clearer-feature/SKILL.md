---
name: clearer-feature
description: >-
  Evidence-driven feature implementation workflow following the CLEARER protocol:
  INSPECT -> REQUIREMENTS -> IMPACT -> PLAN -> IMPLEMENT -> TEST -> REVIEW -> AUDIT.
---

# CLEARER Feature Engineering Workflow

Esta skill conduz a especificação, implementação de alto nível e validação de uma nova funcionalidade com controle estrito de blast radius, evidências de teste e execução contínua.

---

## Fluxo de Execução Contínua (Single-Turn End-to-End)

```text
INSPECT → REQUIREMENTS → IMPACT → PLAN → IMPLEMENT → TEST → REVIEW → AUDIT & REPORT
```

> **Diretriz de Autonomia:** Conduza os 8 passos em uma única invocação fluida quando os requisitos estiverem definidos. Apenas pause o fluxo caso ocorra ambiguidade de requisitos sem resposta no repositório ou comando bloqueado pelo Safety Gate.

---

### Passo 1: Inspeção Inicial (Inspect)
1. Detecte a stack e ferramentas do repositório:
   ```bash
   bash scripts/detect-project.sh
   ```
2. Inspecione o estado do Git com `git status --short`.
3. Localize os arquivos e testes relacionados à área onde a nova funcionalidade atuará.

### Passo 2: Requisitos e Limites (Requirements & Boundaries)
- **Gatilho de Entrevista (`clearer-grill`)**: Diante de ambiguidade excludente, risco `HIGH` ou `grill_mode` (`FULL`/`LIGHT`) sinalizado por `ceh-decide route`, execute primeiro a skill `clearer-grill` para congelar o contrato em `docs/specs/<YYYY-MM-DD>-<slug>.md` (nunca em `.ceh/`) e validar `grill-check` (`exit 0`).
- **Contrato Estruturado**:
  - **`RIGID`**: Critérios verificáveis binários (contratos, schemas, APIs, tipos, exit codes) que precisam ser entregues e mantidos intactos.
  - **`FLEXIBLE`**: Autonomia interna do implementador (helpers privados, organização interna) sem impacto no contrato.
  - **`FORA DE ESCOPO`**: Whitelist negativa explícita do que NÃO será tocado nesta entrega.
  - **`INVARIANTS`** *(quando `activate_domain_invariants == true`)*: Regras invioláveis de domínio, estado ou segurança.

### Passo 3: Mapeamento de Impacto (Impact Map)
- Identifique os arquivos que serão criados ou editados.
- Avalie o blast radius e dependências afetadas.

### Passo 4: Plano Interno de Implementação (Implementation Plan)
Estruture mentalmente e valide os seguintes pontos (em tarefas `HIGH` ou quando solicitado plano prévio na Antigravity IDE, grave `implementation_plan.md` no diretório de artefatos com `ArtifactMetadata.RequestFeedback = true`):
1. Objetivo técnico e fluxo de dados.
2. Arquivos envolvidos e novos símbolos.
3. Tipagem estrita e arquitetura defensiva (tratamento de erros, nulos, limites).
4. Estratégia de testes automatizados.

### Passo 5: Implementação Cirúrgica de Alto Nível (Implement)
- Aplique o código com excelência (Clean Code, SOLID, tipagem estrita).
- Evite atalhos frágeis (`any`, patches cegos) e refatorações oportunistas fora do escopo.
- Escreva código auto-documentado e modular.

### Passo 6: Criação e Execução de Testes (Test)
- Crie ou atualize os testes comportamentais que cobrem a funcionalidade.
- Se o projeto possuir esteira de CI (`.github/workflows/` ou `.gitlab-ci.yml`), identifique o comando exato executado no pipeline e execute-o integralmente (nunca apenas filtros parciais que omitam suítes completas):
  ```bash
  bash scripts/test-runner.sh
  ```
- O runner gerará o certificado `.ceh/last-ci-run.json`. Confirme que o status é `PASS` e exit code 0.
- Registre o `COMMAND`, `EXIT CODE` e `RESULT`.

### Passo 7: Revisão do Diff (Review)
- Execute a auditoria do diff:
  ```bash
  bash scripts/diff-audit.sh
  ```
- Verifique se não foram introduzidas regressões, markers de conflito, console.logs soltos ou quebras de contrato.
- Verifique se a adição de novos tipos/lookups não quebrou asserções de contagem em testes existentes ("testes congeladores").

### Passo 8: Relatório Final de Evidências (Audit & Report)
Gere a entrega final com o relatório canônico. Ele calcula `RESULT` e `CONFIDENCE` a partir do git, do certificado da suíte canônica e das provas; nada é aceito por declaração:
```bash
bash scripts/test-runner.sh          # suíte canônica: certificado + log bruto em .ceh/
bash scripts/evidence-report.sh \
  --claim "O endpoint X valida Y" tests/test_x.py \
  --criterion "Critério de aceite 1" commit:<sha> \
  --finding MEDIUM "Achado do diff-audit/review" \
  --risk "Risco residual conhecido"
```
- Cada `--claim`/`--criterion` exige prova: arquivo versionado (fixado por sha256) ou `commit:<sha>` na história do HEAD. Sem prova, o item vira `UNSUPPORTED` e o `RESULT` não é `VERIFICADO`.
- Seções emitidas: `RESULT`, `ENVIRONMENT`, `CHANGES`, `EVIDENCE`, `TESTS`, `REVIEW`, `ACCEPTANCE`, `REMAINING RISKS`, `CONFIDENCE`.
- Use `--strict` quando a entrega não puder seguir sem `VERIFICADO` (exit 1).
- **Fechamento do Spec Versionável**: Se existir spec em `docs/specs/<YYYY-MM-DD>-<slug>.md`, atualize o Bloco 4 (evidências, desvios da Zero-Decision Rule e acertos/rejeições) e acione `learned-lesson` para aprendizados comprovados.

