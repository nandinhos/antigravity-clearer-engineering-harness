---
name: clearer-grill
description: >-
  Entrevista adaptativa de requisitos e especificação verificável (Design Tree + Clarifier Adversarial +
  spec versionável em docs/specs/). Use diante de ambiguidade arquitetural, risco HIGH, requisitos
  incompletos ou pedido explícito de planejamento antes de implementar.
compatibility: "Antigravity IDE/APP/CLI (agy), Claude Code, Muse, DSH, Hermes — binding declarativo por capacidade (3 niveis)"
metadata:
  version: "1.0.0"
---

# CLEARER Grill — Entrevista Adaptativa & Especificação Verificável

Esta skill conduz o alinhamento estruturado de requisitos, reduzindo ambiguidade antes do código e congelando um contrato verificável (SDD 2.0 / Zero-Decision Rule) compatível com todos os hosts do CEH.

---

## 1. Acionamento & Sinal de Controle (`ceh-decide route`)

Antes de abrir perguntas, execute o passe único do motor System One:
```bash
python3 scripts/ceh_decisions.py route --prompt "<demanda>" --human
```

| Sinal `route` | Decisão Operacional |
| :--- | :--- |
| `grill_mode == FULL` | Entrevista completa (`ATOMIC_1`), spec obrigatório em `docs/specs/` e `CHECKPOINT_PLAN` antes de implementar. |
| `grill_mode == LIGHT` | Clarificação enxuta (`0–2` turnos) respeitando `recommended_granularity`; spec em `docs/specs/` opcional. |
| `grill_mode == SKIP` | Pular entrevista e seguir diretamente para a skill alvo (ex.: `clearer-feature` ou `clearer-bugfix`). |
| `activate_domain_invariants == true` | Incluir seção `INVARIANTS` (agregados, estados válidos e regras invioláveis) no contrato congelado. |
| `recommended_research_tier` | Alimenta o slot opcional `EXTERNAL_VERIFY` na Etapa 1 (`confirm_before_external_spend == true` exige confirmação prévia). |

---

## 2. Primitivas Semânticas & Capability-Based Binding (Multi-Host)

O fluxo usa 4 primitivas agnósticas — **`ELICIT_NODE`**, **`VERIFY_DECISION`**, **`PERSIST_SPEC`** e **`CHECKPOINT_PLAN`** — sem ramificações `if host == ...`:

| Nível de Capacidade | Hosts Compatíveis | Binding de `ELICIT_NODE` e `CHECKPOINT_PLAN` |
| :--- | :--- | :--- |
| **Nível 1 — UI Estruturada Nativa** | Antigravity IDE/APP (`ask_question` + `RequestFeedback`), Claude Code (`AskUserQuestion`) | Perguntas via UI estruturada com 2–4 opções fechadas e 1ª `(Recommended)`; plano de aprovação via artefato `implementation_plan.md` (`RequestFeedback: true`) referenciando o spec sem duplicar texto. |
| **Nível 2 — Turno Interativo em Texto** | `agy` CLI interativo, Muse, DSH, Hermes | Bloco Markdown estruturado com `[A] (Recomendado)`, `[B]`, `[C]`, impacto `A vs B` e evidência `OBSERVED`; aprovação explícita por resposta textual antes de implementar. |
| **Nível 3 — Headless / Batch / CI** | `agy -p`, pipelines e Probe (sem interação humana) | **Fail-closed sem hang:** em `LIGHT` sem conflito excludente registra `[ASSUMED_RECOMMENDED]` e prossegue; em `FULL` ou bifurcação bloqueante grava `status: BLOCKED_NEEDS_HUMAN` com fila `Q-XX` no spec e encerra. |

---

## 3. Fluxo Canônico em 5 Etapas

### Etapa 1 — Codebase-First + Memória (+ Slot Opcional `EXTERNAL_VERIFY`)
1. **Regra Zero (0 perguntas para o que já é verificável):** inspecione o código (`OBSERVED file:line`), os specs recentes em `docs/specs/` e a memória técnica (`dev-memory` via `memory_search` ou `.dev-memory/learned-lessons.jsonl`).
2. **Slot Opcional `EXTERNAL_VERIFY`:** ativado apenas conforme `recommended_research_tier` retornado por `ceh-decide route` (o Core mantém zero acoplamento a Firecrawl ou provedores pagos):
   - `LOCAL_ONLY`: 0 consultas externas.
   - `NATIVE_FREE`: documentação oficial, APIs upstream ou busca web padrão (custo zero).
   - `DEEP_EXTERNAL`: delegar à bridge externa opcional fora do Core; se `confirm_before_external_spend == true`, confirmar antes de gastar créditos externos.
   - `BROWSER_UI`: rotear para navegador interativo (`/browser` ou `chrome-devtools`) — nunca usar scraper estático para UI/DOM/login.

### Etapa 2 — Design Tree com Granularidade Adaptativa (`ELICIT_NODE`)
Conduza a árvore de decisão priorizando nós raiz que podam ramos inteiros, respeitando rigorosamente `recommended_granularity`:

| `recommended_granularity` | `ambiguity_complexity` / Condição | Perguntas por Turno | Formato Obrigatório |
| :--- | :--- | :--- | :--- |
| **`ATOMIC_1`** | `HIGH_ARCHITECTURAL`, `grill_mode == FULL` ou `min_confidence < 0.75` | **Estritamente `1`** (*Single-Node Lock*) | 2–4 opções fechadas + 1ª `(Recommended)` + impacto `A vs B` |
| **`ORTHOGONAL_2`** | `MEDIUM_BRANCH` com decisões independentes | **`1` a `2` ortogonais** (rebaixa para `1` se acopladas) | Opções fechadas + recomendação por pergunta |
| **`PARAMETRIC_3`** | `LOW_PARAMETRIC` (parâmetros folha / defaults) | **Até `3` paramétricas** | Defaults `OBSERVED` pré-preenchidos para aceite rápido |

- **Tetos anti-loop:** `LOW = 0` turnos · `MEDIUM (LIGHT) = 0–2` turnos · `HIGH (FULL) <= 5` turnos.

### Etapa 3 — Artefato Versionável (`PERSIST_SPEC`)
Persista o contrato em **`docs/specs/<YYYY-MM-DD>-<slug>.md`** (obrigatório em `FULL`, opcional em `LIGHT`, omitido em `SKIP`).
- **Restrição inviolável (`G9/AL1`):** **NUNCA** gravar specs em `.ceh/` (território exclusivo de certificados de CI/evals).
- **4 Blocos Canônicos do Spec:**
  1. **Contexto `OBSERVED`:** fatos verificados (`file:line`), memória consultada e restrições de ambiente/orçamento.
  2. **Tabela da Design Tree:** `Nó | Complexidade | Decisão Escolhida | Alternativas Rejeitadas & Motivo | Evidência`.
  3. **Contrato Congelado:**
     - `RIGID`: requisitos verificáveis binários (contratos, schemas, exit codes, checklists) sem detalhes internos;
     - `FLEXIBLE`: margem de autonomia do implementador (helpers internos, organização interna);
     - `FORA DE ESCOPO`: whitelist negativa explícita do que NÃO será feito;
     - `INVARIANTS` *(obrigatório quando `activate_domain_invariants == true`)*: regras invioláveis de domínio/segurança.
  4. **Fechamento Pós-Entrega & Lições Aprendidas:** preenchido após a entrega real.

### Etapa 4 — Clarifier Adversarial & Portões Determinísticos (`VERIFY_DECISION`)
1. **1 Passada Adversarial (`Q-XX`):** revise o spec priorizando **contrato > regra de negócio > edge case**, reaproveitando `ceh-architect` ou `ceh-reviewer` em *Goldfish Isolation* (apenas plano/spec + arquivos citados; **proibido** criar novo subagente dedicado).
2. **Portão Determinístico `grill-check`:**
   ```bash
   python3 scripts/ceh_decisions.py grill-check --spec-file docs/specs/<YYYY-MM-DD>-<slug>.md --human
   ```
   Critério de convergência: `spec_ready == true` (`exit 0`), `blocking_defects == []`, `low_confidence_flags == []` (`min_confidence >= 0.75`) e `0` marcadores `[NEEDS CLARIFICATION]`.
3. **Portão Ponytail:** executar `python3 scripts/ceh_decisions.py ponytail-check --proposal "<resumo do desenho>" --human` para barrar abstrações especulativas e dependências evitáveis antes do código.

### Etapa 5 — Checkpoint de Aprovação (`CHECKPOINT_PLAN`) & Fechamento Pós-Entrega
1. **Aprovação antes do código:** execute `CHECKPOINT_PLAN` no nível do host (Nível 1, 2 ou 3) e só avance para implementação (`clearer-feature`) com o contrato congelado e aprovado.
2. **Fechamento Pós-Entrega:** ao concluir a entrega e validar `scripts/evidence-report.sh`, atualize o Bloco 4 de `docs/specs/<YYYY-MM-DD>-<slug>.md` com evidências, desvios da Zero-Decision Rule e acertos/rejeições da entrevista.
3. **Loop de Aprendizado:** quando houver causa raiz ou padrão arquitetural comprovado, acione `learned-lesson` para persistir a regra preventiva em `dev-memory` / `.dev-memory/learned-lessons.jsonl`.

---

## 4. Limites Invioláveis

- **Zero acoplamento a ferramentas externas no Core:** nunca exigir MCP Firecrawl ou loops externos para concluir a entrevista.
- **Zero edição em `rules/*.md` ou `.ceh/`:** specs vivem exclusivamente em `docs/specs/<YYYY-MM-DD>-<slug>.md`.
- **Incerteza escalada (Invariante 7):** qualquer resposta de `ceh_decisions.py` com `confidence < 0.75` força `ATOMIC_1` na entrevista e bloqueia `spec_ready` no `grill-check`.
