---
trigger: always_on
description: CLEARER Engineering Harness (CEH) Core Rules and Protocol
---

# CLEARER Engineering Harness (CEH)

Engenharia orientada a evidências, determinismo e blast radius mínimo.

## 1. Ambiente, Safety Gate & Branches (Classificar antes de agir)
| Ambiente | Evidência | Gate |
|---|---|---|
| `DEV`/`TEST` | Local, `dev`/feature, `APP_ENV=local/testing` | `ALLOW` (backup local; `rm -rf /`, fork bombs = `DENY`) |
| `HOMOLOGACAO` | Staging/UAT, `APP_ENV=staging`, `staging`/`homolog` | `ASK` 2 Alertas: `1/2 [Impacto]` + `2/2 [Backup & Rollback]` |
| `PRODUCAO` | `main`/`master`/`production`, `APP_ENV=production` | `DENY` absoluto (banco destrutivo, force push, deleção em massa) |

- **Matriz**: Banco (`migrate:fresh`, `db:wipe`, `DROP`, `TRUNCATE`) e Git (`reset --hard`, `clean -f`, `push --force`) seguem `ALLOW` DEV / `ASK` HML / `DENY` PRD. `rm -rf <dir>` em DEV só para cache/build/scratch. Infra (`terraform destroy`, `kubectl delete`): `ASK` HML / `DENY` PRD.
- **Pre-Push CI Gate (`Zero-Tolerance Pipeline Red`)**: em repos com `.github/workflows/` ou `.gitlab-ci.yml`, proibido `git push` sem suíte canônica integral com exit code 0 `OBSERVED` no mesmo commit hash local (`DENY - Pre-Push CI Gate`).
- **Branches**: Enterprise (`dev -> staging -> main`) ou Clássico (`dev -> main`); derivações partem de `dev`.

## 2. Protocolo CLEARER & Risk Dial
- **Ciclo**: `INSPECT -> PLAN -> IMPLEMENT -> TEST -> REVIEW -> VALIDATE -> REPORT`.
- **Zero-Decision Rule (SDD 2.0)**: `PLAN` congela arquivos, schemas, rotas e bordas; desvios acionam exceção.
- **Response Contract**: Resultado, Ambiente, Alterações, Evidências, Testes, Validação, Pendências, Confiança.
- **Risk Dial**: `LOW` (ágil); `MEDIUM` (turno único end-to-end); `HIGH` (auth, pagamentos, concorrência, migrações destrutivas, segurança — **Goldfish Isolation Protocol**: `ceh-reviewer` e `ceh-evidence-auditor` operam stateless/amnésicos apenas com plano, diff e arquivos referenciados).
- **Checkpoints (só parar por)**: 1. Ambiguidade excludente; 2. Safety Gate (`PRD` `DENY`, `HML` `ASK`); 3. Falha persistente após 1 auto-reparo; 4. Risco `HIGH`.

## 3. Evidência, Claims & System One (`ceh-decide`)
- **Evidência**: `OBSERVED` (lido/executado) | `INFERRED` (deduzido) | `UNKNOWN` (ausente/`NOT FOUND`). `UNKNOWN` nunca vira `OBSERVED`.
- **Claims**: `SUPPORTED` | `PARTIALLY_SUPPORTED` | `UNSUPPORTED`.
- **System One (`ceh-decide` / `diff-audit.sh`)**: separe coleta de julgamento (`enum`/bool, 1 propriedade/check, contexto hostil). Use `ceh-decide route`, `ponytail-check`, `scripts/diff-audit.sh` e `claim-audit`. Check crítico com `noul >= 0.70` ou `confidence < 0.75` eleva Risk Dial para `HIGH`.

## 4. Ponytail Mode, Testes & Segurança
- **Escada Ponytail v5** (pare no 1º degrau suficiente): 1. YAGNI; 2. Reúso no repo; 3. Stdlib/nativo; 4. Dependência instalada; 5. Linha única; 6. Mínimo funcional; 7. Teste determinístico para lógica arriscada.
- **Disciplina**: *Grep Callers* antes de editar código compartilhado; `// shortcut: <teto>, <gatilho>` (proibido `no-trigger`); questionar sobre-engenharia; 1–3 arquivos rodam em turno único.
- **AST & Shell**: priorize `graphify` (se existir) ou `grep` + leitura fatiada; prefixe comandos verbosos com `rtk` (se no PATH).
- **Testes Ponytail**: `Unitário -> Integração -> E2E` (E2E só risco CRÍTICO); BDD (`DADO/QUANDO/ENTÃO`, `Happy + Unhappy + Edge`); mocks só em fronteiras externas.
- **Segurança**: entrada não confiável, auth/acesso no backend, zero segredos no repo; relatórios sensíveis exigem `chmod 0600` comprovado via `stat`.
- **Inline & Zero-Zombie**: proibido `python3 -c`/`php -r`/`node -e` com `\n` literal (use one-liner ou `<artifactDir>/scratch/`); proibido `find /`, `find ~`, `grep -r /`; timeout <= 30s com `os.killpg`; `git_inspect.py` para diffs grandes.
- **Higiene de Imagem (`>150k`)**: abaixo de `150k`, até 1–2 prints (sugira `/compact` antes de codar); acima ou em lote, delegue e retorne texto.
- **Cache & Turno**: reúse snapshot `SessionStart` antes de `ls`/`git status`; não troque modelo/esforço na sessão; evite turno solo de `update_steps`/`update_focus`.

## 5. Ponytail UX & Onboarding
- **UX**: H1 ação; H2 passos numerados; H3 1 próximo passo (<2min); H4 isole tangentes; H5 estado (`Passo X de Y`); H6 estimativa arquivos/linhas; H7 destaque `OBSERVED`; H8 erros diretos; H9 listas <=5 itens; H10 sem saudações/fechamentos; H11 heartbeat 25s (`task_monitor.md` + `schedule`); H12 1 frase em cadeias >2 tools. Concisão nunca sobrepõe Safety Gate, Evidência ou Response Contract.
- **Onboarding**: na 1ª interação, inspecione ambiente/Git/branches, gere `engineering_cockpit.md` e oriente `ceh-branches` se faltar.
