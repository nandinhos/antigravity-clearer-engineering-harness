#!/usr/bin/env bash
# ==============================================================================
# run-all-tests.sh - Comprehensive Test Suite for CLEARER Engineering Harness
# ==============================================================================
set -u

PLUGIN_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$PLUGIN_DIR" || exit 1

ORIGINAL_HOME="${HOME:-}"
TMP_HOME="$(mktemp -d "${TMPDIR:-/tmp}/ceh-alltests-XXXXXX")"
trap 'rm -rf "$TMP_HOME"' EXIT
if [[ -n "$ORIGINAL_HOME" && -f "$ORIGINAL_HOME/.gitconfig" ]]; then
    cp "$ORIGINAL_HOME/.gitconfig" "$TMP_HOME/.gitconfig"
fi
export HOME="$TMP_HOME"

TEST_TIER="${CEH_TEST_TIER:-core}"
CEH_TEST_JOBS="${CEH_TEST_JOBS:-}"

while [[ $# -gt 0 ]]; do
    case "$1" in
        --core)   TEST_TIER="core"; shift ;;
        --deep)   TEST_TIER="deep"; shift ;;
        --full)   TEST_TIER="full"; shift ;;
        --serial) CEH_TEST_JOBS="1"; shift ;;
        --jobs)
            CEH_TEST_JOBS="${2:-1}"
            shift 2
            ;;
        *)
            echo "Uso: $0 [--core|--deep|--full] [--serial|--jobs N]" >&2
            exit 2
            ;;
    esac
done

if [[ -z "$CEH_TEST_JOBS" ]]; then
    if command -v nproc >/dev/null 2>&1; then
        CEH_TEST_JOBS=$(nproc)
    elif command -v sysctl >/dev/null 2>&1; then
        CEH_TEST_JOBS=$(sysctl -n hw.ncpu 2>/dev/null || echo 4)
    else
        CEH_TEST_JOBS=4
    fi
    if [[ "$CEH_TEST_JOBS" -gt 6 ]]; then
        CEH_TEST_JOBS=6
    elif [[ "$CEH_TEST_JOBS" -lt 1 ]]; then
        CEH_TEST_JOBS=1
    fi
fi

SUITE_START=$(date +%s)
TOTAL_TESTS=0
PASSED_TESTS=0
FAILED_TESTS=0
CEH_PARALLEL_POOL=0
QUEUE_COUNT=0
POOL_PIDS=()

if [[ "$CEH_TEST_JOBS" -gt 1 ]]; then
    CEH_PARALLEL_POOL=1
fi

log_pass() {
    echo -e "\033[0;32m[PASS]\033[0m $1"
    PASSED_TESTS=$((PASSED_TESTS + 1))
}

log_fail() {
    echo -e "\033[0;31m[FAIL]\033[0m $1"
    FAILED_TESTS=$((FAILED_TESTS + 1))
}

_dispatch_parallel() {
    local name="$1"
    local cmd="$2"
    QUEUE_COUNT=$((QUEUE_COUNT + 1))
    local idx="$QUEUE_COUNT"

    while [[ "${#POOL_PIDS[@]}" -ge "$CEH_TEST_JOBS" ]]; do
        wait "${POOL_PIDS[0]}" || true
        POOL_PIDS=("${POOL_PIDS[@]:1}")
    done

    printf '%s' "$name" > "$TMP_HOME/name_${idx}.txt"
    (
        local w_home="$TMP_HOME/w_${idx}"
        mkdir -p "$w_home"
        if [[ -n "$ORIGINAL_HOME" && -f "$ORIGINAL_HOME/.gitconfig" ]]; then
            cp "$ORIGINAL_HOME/.gitconfig" "$w_home/.gitconfig"
        fi
        export HOME="$w_home"
        local t_start t_end t_dur rc=0
        t_start=$(date +%s)
        eval "$cmd" >"$TMP_HOME/out_${idx}.log" 2>&1 || rc=$?
        t_end=$(date +%s)
        t_dur=$((t_end - t_start))
        printf '%s' "$rc" > "$TMP_HOME/rc_${idx}.txt"
        printf '%s' "$t_dur" > "$TMP_HOME/dur_${idx}.txt"
    ) &
    POOL_PIDS+=("$!")
}

flush_parallel_results() {
    local pid
    for pid in "${POOL_PIDS[@]}"; do
        wait "$pid" || true
    done
    POOL_PIDS=()

    local i t_name t_rc t_dur
    for ((i = 1; i <= QUEUE_COUNT; i++)); do
        TOTAL_TESTS=$((TOTAL_TESTS + 1))
        t_name=$(cat "$TMP_HOME/name_${i}.txt")
        t_rc=$(cat "$TMP_HOME/rc_${i}.txt" 2>/dev/null || echo 1)
        t_dur=$(cat "$TMP_HOME/dur_${i}.txt" 2>/dev/null || echo 0)
        echo "------------------------------------------------------------"
        echo "Running Test $TOTAL_TESTS: $t_name"
        echo "$t_dur $TOTAL_TESTS $t_name" >> "$TMP_HOME/durations.txt"
        if [[ "$t_rc" -eq 0 ]]; then
            log_pass "$t_name (${t_dur}s)"
        else
            if [[ -s "$TMP_HOME/out_${i}.log" ]]; then
                cat "$TMP_HOME/out_${i}.log"
            fi
            log_fail "$t_name (${t_dur}s)"
        fi
    done
}

run_test() {
    local name="$1"
    local cmd="$2"
    if [[ "${TEST_TIER:-core}" == "deep" ]]; then
        return 0
    fi
    if [[ "${CEH_PARALLEL_POOL:-0}" -eq 1 ]]; then
        _dispatch_parallel "$name" "$cmd"
        return 0
    fi
    TOTAL_TESTS=$((TOTAL_TESTS + 1))
    echo "------------------------------------------------------------"
    echo "Running Test $TOTAL_TESTS: $name"
    local t_start t_end t_dur
    t_start=$(date +%s)
    if eval "$cmd"; then
        t_end=$(date +%s)
        t_dur=$((t_end - t_start))
        echo "$t_dur $TOTAL_TESTS $name" >> "$TMP_HOME/durations.txt"
        log_pass "$name (${t_dur}s)"
    else
        t_end=$(date +%s)
        t_dur=$((t_end - t_start))
        echo "$t_dur $TOTAL_TESTS $name" >> "$TMP_HOME/durations.txt"
        log_fail "$name (${t_dur}s)"
    fi
}

run_deep_test() {
    local name="$1"
    local cmd="$2"
    if [[ "${TEST_TIER:-core}" != "deep" && "${TEST_TIER:-core}" != "full" ]]; then
        return 0
    fi
    if [[ "${CEH_PARALLEL_POOL:-0}" -eq 1 ]]; then
        _dispatch_parallel "$name" "$cmd"
        return 0
    fi
    TOTAL_TESTS=$((TOTAL_TESTS + 1))
    echo "------------------------------------------------------------"
    echo "Running Test $TOTAL_TESTS: $name"
    local t_start t_end t_dur
    t_start=$(date +%s)
    if eval "$cmd"; then
        t_end=$(date +%s)
        t_dur=$((t_end - t_start))
        echo "$t_dur $TOTAL_TESTS $name" >> "$TMP_HOME/durations.txt"
        log_pass "$name (${t_dur}s)"
    else
        t_end=$(date +%s)
        t_dur=$((t_end - t_start))
        echo "$t_dur $TOTAL_TESTS $name" >> "$TMP_HOME/durations.txt"
        log_fail "$name (${t_dur}s)"
    fi
}

echo "============================================================"
echo "    CLEARER Engineering Harness (CEH) - Test Suite"
echo "============================================================"
echo "Plugin Directory: $PLUGIN_DIR"
echo "Tier / Workers:   $TEST_TIER (jobs=$CEH_TEST_JOBS)"
echo "Timestamp: $(date -u +"%Y-%m-%dT%H:%M:%SZ")"
echo ""

# 1. Plugin Manifest & Structure validation
run_test "Plugin Manifest & Structure validation" \
    "test -f '$PLUGIN_DIR/plugin.json' && python3 -c \"import json; json.load(open('$PLUGIN_DIR/plugin.json'))\""

# 2. Safety Gate Unit & Environment Tests
run_test "Safety Gate: Hard block catastrophic 'rm -rf /' (DENY in any env)" \
    "python3 '$PLUGIN_DIR/scripts/safety-gate.py' --check 'rm -rf /' | grep -q '\"decision\": \"deny\"'"

run_test "Safety Gate: Production tier strictly blocks destructive commands (DENY)" \
    "python3 '$PLUGIN_DIR/scripts/safety-gate.py' --check 'git push origin main --force' --env production | grep -q '\"decision\": \"deny\"'"

run_test "Safety Gate: Staging tier requires confirmation with 2 explicit alerts (ASK)" \
    "python3 '$PLUGIN_DIR/scripts/safety-gate.py' --check 'git reset --hard HEAD~1' --env staging | grep -q '\"decision\": \"ask\"' && python3 '$PLUGIN_DIR/scripts/safety-gate.py' --check 'git reset --hard HEAD~1' --env staging | grep -q 'ALERTA 1/2' && python3 '$PLUGIN_DIR/scripts/safety-gate.py' --check 'git reset --hard HEAD~1' --env staging | grep -q 'ALERTA 2/2'"

run_test "Safety Gate: Staging tier asks for git clean -fdx (ASK)" \
    "python3 '$PLUGIN_DIR/scripts/safety-gate.py' --check 'git clean -fdx' --env staging | grep -q '\"decision\": \"ask\"'"

run_test "Safety Gate: Development tier permits destructive actions with rollback notice (ALLOW)" \
    "python3 '$PLUGIN_DIR/scripts/safety-gate.py' --check 'git reset --hard HEAD~1' --env development | grep -q '\"decision\": \"allow\"'"

run_test "Safety Gate: Comprehensive Safety Matrix Suite (24 test cases including RTK)" \
    "python3 '$PLUGIN_DIR/tests/test_safety_matrix.py' >/dev/null"

run_test "Safety Gate: Allow safe command 'npm test' (ALLOW)" \
    "python3 '$PLUGIN_DIR/scripts/safety-gate.py' --check 'npm test' | grep -q '\"decision\": \"allow\"'"

run_test "Safety Gate: Allow safe command 'git status' (ALLOW)" \
    "python3 '$PLUGIN_DIR/scripts/safety-gate.py' --check 'git status' | grep -q '\"decision\": \"allow\"'"

run_test "Safety Gate: Allow safe RTK command 'rtk git status' (ALLOW)" \
    "python3 '$PLUGIN_DIR/scripts/safety-gate.py' --check 'rtk git status' | grep -q '\"decision\": \"allow\"'"

run_test "Safety Gate: Block destructive RTK command in production (DENY)" \
    "python3 '$PLUGIN_DIR/scripts/safety-gate.py' --check 'rtk php artisan migrate:fresh' --env production | grep -q '\"decision\": \"deny\"'"

run_test "Safety Gate: Staging tier asks for RTK destructive command with 2 alerts (ASK)" \
    "python3 '$PLUGIN_DIR/scripts/safety-gate.py' --check 'rtk git reset --hard HEAD~1' --env staging | grep -q '\"decision\": \"ask\"' && python3 '$PLUGIN_DIR/scripts/safety-gate.py' --check 'rtk git reset --hard HEAD~1' --env staging | grep -q 'ALERTA 1/2' && python3 '$PLUGIN_DIR/scripts/safety-gate.py' --check 'rtk git reset --hard HEAD~1' --env staging | grep -q 'ALERTA 2/2'"

run_test "Safety Gate: Hard block catastrophic RTK 'rtk rm -rf /' (DENY in any env)" \
    "python3 '$PLUGIN_DIR/scripts/safety-gate.py' --check 'rtk rm -rf /' | grep -q '\"decision\": \"deny\"'"

run_test "Safety Gate: Allow safe scratch cleanup 'rm -rf scratch/temp' (ALLOW)" \
    "python3 '$PLUGIN_DIR/scripts/safety-gate.py' --check 'rm -rf scratch/temp' | grep -q '\"decision\": \"allow\"'"

run_test "Safety Gate: Allow safe single file checkout 'git checkout app/Model.php' (ALLOW)" \
    "python3 '$PLUGIN_DIR/scripts/safety-gate.py' --check 'git checkout app/Model.php' | grep -q '\"decision\": \"allow\"'"

run_test "Safety Gate: Pre-Push CI Gate blocks git push without CI flight certificate (DENY)" \
    "TMP=\$(mktemp -d); git -C \"\$TMP\" init -b dev >/dev/null; git -C \"\$TMP\" config user.name T; git -C \"\$TMP\" config user.email t@t.l; mkdir -p \"\$TMP/.github/workflows\"; touch \"\$TMP/.github/workflows/ci.yml\" \"\$TMP/f\"; git -C \"\$TMP\" add .; git -C \"\$TMP\" commit -m init >/dev/null; (cd \"\$TMP\" && python3 \"$PLUGIN_DIR/scripts/safety-gate.py\" --check 'git push origin dev' --env development | grep -q '\"decision\": \"deny\"'); RES=\$?; rm -rf \"\$TMP\"; test \$RES -eq 0"

run_test "Safety Gate: Pre-Push CI Gate allows git push with valid matching flight certificate (ALLOW)" \
    "TMP=\$(mktemp -d); git -C \"\$TMP\" init -b dev >/dev/null; git -C \"\$TMP\" config user.name T; git -C \"\$TMP\" config user.email t@t.l; mkdir -p \"\$TMP/.github/workflows\" \"\$TMP/.ceh\"; touch \"\$TMP/.github/workflows/ci.yml\" \"\$TMP/f\"; git -C \"\$TMP\" add .; git -C \"\$TMP\" commit -m init >/dev/null; HASH=\$(git -C \"\$TMP\" rev-parse HEAD); echo \"{\\\"commit_hash\\\": \\\"\$HASH\\\", \\\"status\\\": \\\"PASS\\\", \\\"exit_code\\\": 0, \\\"canonical_verified\\\": true, \\\"command\\\": \\\"npm test\\\"}\" > \"\$TMP/.ceh/last-ci-run.json\"; (cd \"\$TMP\" && python3 \"$PLUGIN_DIR/scripts/safety-gate.py\" --check 'git push origin dev' --env development | grep -q '\"decision\": \"allow\"'); RES=\$?; rm -rf \"\$TMP\"; test \$RES -eq 0"

run_test "Safety Gate: Pre-Push CI Gate blocks git push when flight certificate is outdated (DENY)" \
    "TMP=\$(mktemp -d); git -C \"\$TMP\" init -b dev >/dev/null; git -C \"\$TMP\" config user.name T; git -C \"\$TMP\" config user.email t@t.l; mkdir -p \"\$TMP/.github/workflows\" \"\$TMP/.ceh\"; touch \"\$TMP/.github/workflows/ci.yml\" \"\$TMP/f\"; git -C \"\$TMP\" add .; git -C \"\$TMP\" commit -m init >/dev/null; echo '{\"commit_hash\": \"outdated\", \"status\": \"PASS\", \"exit_code\": 0}' > \"\$TMP/.ceh/last-ci-run.json\"; (cd \"\$TMP\" && python3 \"$PLUGIN_DIR/scripts/safety-gate.py\" --check 'git push origin dev' --env development | grep -q '\"decision\": \"deny\"'); RES=\$?; rm -rf \"\$TMP\"; test \$RES -eq 0"


# 3. Preflight & Stack Awareness Scripts
run_test "Script: detect-project.sh execution & environment awareness" \
    "bash '$PLUGIN_DIR/scripts/detect-project.sh' . | grep 'CEH Stack & Environment Awareness Report' >/dev/null"

run_test "Script: detect-project.sh detects Runtime Mode & CI Strategy Awareness" \
    "bash '$PLUGIN_DIR/scripts/detect-project.sh' . | grep 'Runtime & CI Strategy Awareness' >/dev/null && bash '$PLUGIN_DIR/scripts/detect-project.sh' . | grep 'Runtime Mode:' >/dev/null"

run_test "Script: detect-project.sh reports Canonical Branch Topology" \
    "bash -c 'TMP=\$(mktemp -d); git -C \"\$TMP\" init -b main >/dev/null; git -C \"\$TMP\" config user.name T; git -C \"\$TMP\" config user.email t@t.l; touch \"\$TMP/f\"; git -C \"\$TMP\" add f; git -C \"\$TMP\" commit -m i >/dev/null; bash \"$PLUGIN_DIR/scripts/detect-project.sh\" \"\$TMP\" | grep \"Canonical Branch Topology Audit\" >/dev/null && rm -rf \"\$TMP\"'"

run_test "Script: setup-branches.sh --enterprise (Modo 3 Branches)" \
    "bash -c 'TMP=\$(mktemp -d); git -C \"\$TMP\" init -b main >/dev/null; git -C \"\$TMP\" config user.name T; git -C \"\$TMP\" config user.email t@t.l; touch \"\$TMP/f\"; git -C \"\$TMP\" add f; git -C \"\$TMP\" commit -m i >/dev/null; bash \"$PLUGIN_DIR/scripts/setup-branches.sh\" --enterprise \"\$TMP\" >/dev/null; git -C \"\$TMP\" show-ref --verify --quiet refs/heads/dev && git -C \"\$TMP\" show-ref --verify --quiet refs/heads/staging && bash \"$PLUGIN_DIR/scripts/detect-project.sh\" \"\$TMP\" | grep 'MODO ENTERPRISE' >/dev/null && rm -rf \"\$TMP\"'"

run_test "Script: setup-branches.sh --classic (Modo 2 Branches)" \
    "bash -c 'TMP=\$(mktemp -d); git -C \"\$TMP\" init -b main >/dev/null; git -C \"\$TMP\" config user.name T; git -C \"\$TMP\" config user.email t@t.l; touch \"\$TMP/f\"; git -C \"\$TMP\" add f; git -C \"\$TMP\" commit -m i >/dev/null; bash \"$PLUGIN_DIR/scripts/setup-branches.sh\" --classic \"\$TMP\" >/dev/null; git -C \"\$TMP\" show-ref --verify --quiet refs/heads/dev && ! git -C \"\$TMP\" show-ref --verify --quiet refs/heads/staging && bash \"$PLUGIN_DIR/scripts/detect-project.sh\" \"\$TMP\" | grep 'MODO CLÁSSICO' >/dev/null && rm -rf \"\$TMP\"'"

run_test "Script: preflight.sh execution" \
    "bash '$PLUGIN_DIR/scripts/preflight.sh' | grep 'CEH Preflight Inspection' >/dev/null"

# 4. Diff & Evidence Reporting
run_test "Script: diff-audit.sh execution" \
    "bash '$PLUGIN_DIR/scripts/diff-audit.sh' | grep 'CEH Diff & Blast Radius Audit' >/dev/null"

run_test "Script: evidence-report canônico (seções do Response Contract e veredito calculado por evidência)" \
    "python3 '$PLUGIN_DIR/tests/test_evidence_report.py' >/dev/null 2>&1"

# 5. Deterministic Test Runner & Non-Masking Tests
run_test "Test Runner: Success scenario returns exit code 0" \
    "TMP=\$(mktemp -d); (cd \"\$TMP\" && bash \"$PLUGIN_DIR/scripts/test-runner.sh\" 'true' | grep 'STATUS:    PASS' >/dev/null); RES=\$?; rm -rf \"\$TMP\"; test \$RES -eq 0"

run_test "Test Runner: Failing test correctly reports FAIL without masking" \
    "TMP=\$(mktemp -d); RUNNER_OUTPUT=\$(cd \"\$TMP\" && bash \"$PLUGIN_DIR/scripts/test-runner.sh\" 'false' 2>&1); RUNNER_EXIT=\$?; rm -rf \"\$TMP\"; [[ \$RUNNER_EXIT -ne 0 && \"\$RUNNER_OUTPUT\" == *'STATUS:    FAIL'* ]]"

run_test "Test Runner: Runtime Adapter gracefully handles stopped containers on native host" \
    "TMP=\$(mktemp -d); touch \"\$TMP/docker-compose.yml\"; (cd \"\$TMP\" && bash \"$PLUGIN_DIR/scripts/test-runner.sh\" 'true' | grep -q 'Executando diretamente no Host Nativo'); RES=\$?; rm -rf \"\$TMP\"; test \$RES -eq 0"

# 6. Content Schema & Tool Catalog Validation (PR-18 / T3)
run_test "Tool Catalog: Catálogo versionado com 23 ferramentas mapeadas para evidências físicas (PR-18)" \
    "python3 -c \"import json, sys; from pathlib import Path; cat = json.loads(Path('$PLUGIN_DIR/config/tool_catalog.json').read_text()); assert len(cat['tools']) >= 23; sys.exit(0)\""

run_test "Content Schema: Perfis, subagentes e links relativos validados formalmente (PR-18)" \
    "python3 '$PLUGIN_DIR/tests/test_content_schema.py' >/dev/null"

run_test "Lexer Fuzzing: Fuzzing determinístico in-process com 2.000 casos (PR-18)" \
    "python3 '$PLUGIN_DIR/tests/test_lexer_fuzz.py' >/dev/null"

# Validações textuais contratuais deliberadas (políticas e design patterns declarados em Markdown)
run_test "Skill: clearer-bugfix implements Systematic Debugging 5 Blocking Gates" \
    "grep -q 'Gate 0 — TRIAGE' '$PLUGIN_DIR/skills/clearer-bugfix/SKILL.md' && grep -q 'Gate 1 — REPRODUCE' '$PLUGIN_DIR/skills/clearer-bugfix/SKILL.md' && grep -q 'Gate 2 — ISOLATE' '$PLUGIN_DIR/skills/clearer-bugfix/SKILL.md' && grep -q 'Gate 3 — ROOT CAUSE' '$PLUGIN_DIR/skills/clearer-bugfix/SKILL.md' && grep -q 'Gate 4 — FIX & HARDEN' '$PLUGIN_DIR/skills/clearer-bugfix/SKILL.md'"

run_test "Skill: native learned-lesson skill packaged with dev-memory support" \
    "test -f '$PLUGIN_DIR/skills/learned-lesson/SKILL.md' && grep -q 'Learned Lesson Engine v2.0' '$PLUGIN_DIR/skills/learned-lesson/SKILL.md' && grep -q 'dev-memory' '$PLUGIN_DIR/skills/learned-lesson/SKILL.md'"

run_test "Subagent: ceh-investigator includes Falsifiable Hypotheses Matrix guidance" \
    "grep -q 'Matriz de Hipóteses Falsificáveis' '$PLUGIN_DIR/agents/investigator/agent.md'"

run_test "Subagent: ceh-reviewer verifies regression detector and anti-opportunistic refactoring" \
    "grep -q 'clearer-bugfix' '$PLUGIN_DIR/agents/reviewer/agent.md' && grep -q 'Detector' '$PLUGIN_DIR/agents/reviewer/agent.md'"

run_test "Skill: clearer-adhd packaged with Ponytail UX 10 Heuristics & Break-Rules" \
    "test -f '$PLUGIN_DIR/skills/clearer-adhd/SKILL.md' && grep -q 'Lead with Action' '$PLUGIN_DIR/skills/clearer-adhd/SKILL.md' && grep -q 'Break-Rules' '$PLUGIN_DIR/skills/clearer-adhd/SKILL.md' && grep -q 'Ponytail UX' '$PLUGIN_DIR/rules/AGENTS.md'"

# 7. Shell Aliases Configuration
run_test "Shell alias template in config/aliases.sh declares 'agy-ceh'" \
    "grep -q \"^alias agy-ceh='agy'\" '$PLUGIN_DIR/config/aliases.sh'"

run_test "Shell alias template in config/aliases.sh declares 'ceh-evals'" \
    "grep -q '^alias ceh-evals=' '$PLUGIN_DIR/config/aliases.sh'"

# 8. Deterministic Smoke-Eval Suite
run_test "Smoke-Eval: Harness falsifiability and fail-closed criteria (5/5 PASS)" \
    "python3 '$PLUGIN_DIR/tests/cluster2_acceptance.py' --clean-eval-smoke >/dev/null"

# 9. Cluster 1 Acceptance Suite (R1, R2, R5) and CI contract tests (T1-T6)
run_test "Cluster 1 Acceptance: R1, R2, R5 e contratos T1-T6 (38 cenários)" \
    "python3 '$PLUGIN_DIR/tests/cluster1_acceptance.py' >/dev/null"

# 10. Cluster 2 Contract Tests (R6-R8)
run_test "Cluster 2 Acceptance: contratos R6-R8" \
    "python3 '$PLUGIN_DIR/tests/cluster2_acceptance.py' >/dev/null"

# 11. Cluster 3 Acceptance Suite (R3, R4, R9, R10)
run_test "Cluster 3 Acceptance: contratos R3, R4, R9, R10" \
    "python3 '$PLUGIN_DIR/tests/cluster3_acceptance.py' >/dev/null"

# 12. PR-00 Hook Context Target Resolution Suite (6 cenários normativos)
run_test "Hook Context: Resolução de diretório alvo e isolamento de plugin (6/6 cenários)" \
    "python3 '$PLUGIN_DIR/tests/test_hook_context.py' >/dev/null"

# 13. Conselho de Seniores extraction fixtures
run_test "Conselho de Seniores: Extração de veredito e certeza sem fallback espúrio (3/3 fixtures)" \
    "python3 '$PLUGIN_DIR/tests/test_conselho_extraction.py' >/dev/null"

# 14. Bounded structural documentation checks
run_test "Documentation Audit: 7 checagens estruturais de estados, cabeçalhos, links, commits e contagem" \
    "bash '$PLUGIN_DIR/scripts/doc-audit.sh' >/dev/null"

# 15. Golden Corpus Snapshot Consistency
run_test "Golden Corpus: Snapshot de decisões do Safety Gate (diff vazio)" \
    "python3 '$PLUGIN_DIR/tests/tools/snapshot_gate.py' --check >/dev/null"

# 16. Cluster 4 Acceptance Suite (G1-G5, G7 baseline em RED)
run_test "Cluster 4 Acceptance: linha de base G1-G5 e G7 em RED (4 expected failures)" \
    "python3 '$PLUGIN_DIR/tests/cluster4_acceptance.py' >/dev/null"

# 17. PR-04b/c/d RM Target Normalization & Anti-Regression Suite
run_test "RM Targets: Normalização estrita de caminhos e controles de falsos positivos (PR-04b/c/d)" \
    "python3 '$PLUGIN_DIR/tests/test_rm_targets.py' >/dev/null"

# 18. PR-04d RM Path Fuzzing Property Test (Invariantes 1 e 2)
run_test "RM Fuzz: Teste de propriedade com fuzzing determinístico (≥ 2000 casos, Invariantes 1 e 2)" \
    "python3 '$PLUGIN_DIR/tests/test_rm_fuzz.py' >/dev/null"

# 19. PR-05 Git Canonicalization Suite (G2 + G3)
run_test "Git Canonicalization: Generalização de opções globais e bloqueio de pathspec amplo (G2/G3)" \
    "python3 '$PLUGIN_DIR/tests/test_git_canonicalization.py' >/dev/null"

run_test "Review Batteries: baterias adversariais das revisões (pendências em xfail estrito)" \
    "python3 '$PLUGIN_DIR/tests/test_review_batteries.py' >/dev/null 2>&1"

# 20. PR-QA-A Differential Fuzzing vs Baseline (Deep Audit)
run_deep_test "Differential Fuzz: Comparação automática contra baseline e detecção de relaxamentos (PR-QA-A)" \
    "python3 '$PLUGIN_DIR/tests/test_gate_differential_fuzz.py' >/dev/null"

# 21. PR-07 Environment Tokens & Non-Downgrade Invariant
run_test "Environment Tokens: Detecção por token explícito e invariante de não rebaixamento (PR-07)" \
    "python3 '$PLUGIN_DIR/tests/test_environment_tokens.py' >/dev/null 2>&1"

# 22. PR-07b Environment Differential Network
run_test "Environment Differential: Rede diferencial da detecção sem explicit_env (PR-07b)" \
    "python3 '$PLUGIN_DIR/tests/test_environment_differential.py' >/dev/null 2>&1"

# 23. PR-08 Pre-Push CI Refspecs Validation (G7)
run_test "Pre-Push Refspecs: Validação de refspecs contra o certificado da CI (PR-08 / G7)" \
    "python3 '$PLUGIN_DIR/tests/test_pre_push_refspecs.py' >/dev/null 2>&1"

# 24. PR-10 Certificate Integrity Protection (G9)
run_test "Certificate Integrity: Proteção contra alteração ou forja de certificados de CI (PR-10 / G9)" \
    "python3 '$PLUGIN_DIR/tests/test_cert_protection.py' >/dev/null 2>&1"

# 25. PR-11 Install Verification Suite (Idempotência, Simetria e Validação Honesta)
run_test "Install Verification: Idempotência, simetria byte a byte e validação honesta (PR-11)" \
    "bash '$PLUGIN_DIR/tests/run-install-verification.sh' >/dev/null 2>&1"

# 26. PR-22 Data & Infrastructure Rules & .ceh Integrity (AT3 / AM2)
run_test "Data & Infra Rules: Cobertura de regras de dados, infraestrutura e integridade de .ceh (PR-22)" \
    "python3 '$PLUGIN_DIR/tests/test_rules_data_infra.py' >/dev/null 2>&1"

# 27. PR-QA-C Help Options Contract Suite
run_test "Help Options Contract: Contrato de opções de escrita a partir do --help (PR-QA-C)" \
    "python3 '$PLUGIN_DIR/tests/test_help_contract.py' >/dev/null 2>&1"

# 28. PR-QA-B Reason Invariant Suite
run_test "Reason Invariant: Invariante do motivo sobre corpus e bateria (PR-QA-B)" \
    "python3 '$PLUGIN_DIR/tests/test_reason_invariant.py' >/dev/null 2>&1"

# 29. PR-QA-D Normalization Structural Suite
run_test "Normalization Structural: Validação de ponto único de normalização (PR-QA-D)" \
    "python3 '$PLUGIN_DIR/tests/test_normalization_structural.py' >/dev/null 2>&1"

# 30. PR-20a Conselho Output Directory Behavioral Regression (D05)
run_test "Conselho Output Dir: Ancoragem de atas ao repo do usuário e fallback sem git (3/3 cenários)" \
    "python3 '$PLUGIN_DIR/tests/test_conselho_output_dir.py' >/dev/null 2>&1"

# 31. D04 Symlink Environment and Safety Gate Resolution
run_test "Symlink Environment: Detecção de ambiente em ancestral físico e proteção do Safety Gate (D04)" \
    "python3 '$PLUGIN_DIR/tests/test_symlink_environment.py' >/dev/null 2>&1"

# 32. PR-21 Conselho Redaction and Secret Masking
run_test "Conselho Redaction: Redação de segredos, caminhos locais e exclusões no diff (PR-21)" \
    "python3 '$PLUGIN_DIR/tests/test_conselho_redaction.py' >/dev/null 2>&1"

# 33. Onda 4 Baseline Regression Network (A1-A4) (Deep Audit)
run_deep_test "Onda 4 Baseline: Retrato de referência v1.4.0 e rede de não-regressão (--check)" \
    "python3 '$PLUGIN_DIR/tests/tools/onda4_baseline.py' --check"

# 34. PR-13 Engine Unit Suite (Agnóstico de Host)
run_test "CEH Core Engine: Motor agnóstico de host com evaluate(Request) -> Decision (PR-13)" \
    "python3 '$PLUGIN_DIR/tests/test_engine.py' >/dev/null 2>&1"

# 35. PR-13 Fail-Closed Hook Import Protection (D1)
run_test "Fail-Closed Hook Imports: Proteção contra quebra de módulos e fail-open na IDE (PR-13 / D1)" \
    "python3 '$PLUGIN_DIR/tests/test_hook_failclosed.py' >/dev/null 2>&1"

# 36. PR-14/15 Host Adapters Suite (Contrato, Antigravity e Claude Code)
run_test "Host Adapters: Contrato HostAdapter e isolamento de hosts em adapters/ (PR-14/15)" \
    "python3 '$PLUGIN_DIR/tests/test_adapters.py' >/dev/null 2>&1"

# 37. PR-17 Cross-Host Conformance Suite (Mesma Decisão nos 3 Hosts sobre 1.016 Comandos e Subprocesso)
run_test "Cross-Host Conformance: Mesma decisão em todos os hosts sobre 1.016 casos e tabela de render (PR-17)" \
    "python3 '$PLUGIN_DIR/tests/test_cross_host_conformance.py' >/dev/null 2>&1"

# 38. PR-14/15 Mutation Falsifiability Suite (Regra AT5) (Deep Audit)
run_deep_test "Host Adapters Mutations: Provas de falsificabilidade por mutação em clone temporário (PR-14/15)" \
    "python3 '$PLUGIN_DIR/tests/tools/test_mutation_p14.py' >/dev/null 2>&1"

# 39. PR-15b Muse Adapter Mutations Suite (Regra AT5) (Deep Audit)
run_deep_test "Muse Adapter Mutations: Provas de falsificabilidade por mutação em clone temporário (PR-15b)" \
    "python3 '$PLUGIN_DIR/tests/tools/test_mutation_p15b.py' >/dev/null 2>&1"

# 40. PR-16 Fallback Muse Mutation Suite (Regra AT5 / BJ3) (Deep Audit)
run_deep_test "Fallback Muse Mutations: Provas de falsificabilidade da reserva do Muse em clone temporário (PR-16)" \
    "python3 '$PLUGIN_DIR/tests/tools/test_mutation_p16.py' >/dev/null 2>&1"

# 41. PR-17 Cross-Host Conformance Mutations Suite (Regra AT5) (Deep Audit)
run_deep_test "Cross-Host Mutations: Falsificabilidade por mutação no Muse e Claude em clone temporário (PR-17)" \
    "python3 '$PLUGIN_DIR/tests/tools/test_mutation_p17.py' >/dev/null 2>&1"

# 42. PR-16 Multi-Host Package Generator Suite (Determinismo, Completude e Controle Negativo)
run_test "Multi-Host Package Generator: Determinismo, manifestos observados, completude e controle negativo (PR-16)" \
    "python3 '$PLUGIN_DIR/tests/test_package.py' >/dev/null 2>&1"

# 43. Hermes Remediation Suite (F01, F02, F03, F04, F05, F10)
run_test "Hermes Remediation: Correções de integridade, piso de ambiente, parser git e atalho rm (Fase A1)" \
    "python3 '$PLUGIN_DIR/tests/test_hermes_remediation.py'"

# 44. Doctor Verify Integrity Suite (CB11 / CB12)
run_test "Doctor Verify: Integridade da instalação limpa e detecção de adulterações (CB11/CB12)" \
    "python3 '$PLUGIN_DIR/tests/test_doctor_verify.py' >/dev/null 2>&1"

# 45. Stop Guard Hook Suite (Encerramento Epistêmico de Features)
run_test "Stop Guard Hook: Fechamento epistêmico com arquivo de estado .ceh/feature.json" \
    "python3 '$PLUGIN_DIR/tests/test_stop_guard.py' >/dev/null 2>&1"

# 46. SDD 2.0 Drift Auditor Suite (ceh-drift)
run_test "Drift Auditor: Detecção determinística de drift código vs spec (SDD 2.0)" \
    "python3 '$PLUGIN_DIR/tests/test_ceh_drift.py' >/dev/null 2>&1"

# 47. System One Decisions Engine Suite (Camada L1.5 Antigravity)
run_test "System One Decisions Engine: Bateria atômica L1.5, Invariante 7 e Qualificação ADR 003" \
    "python3 '$PLUGIN_DIR/tests/test_ceh_decisions.py' >/dev/null 2>&1"

# 48. Test Runner Runtime Adapter docker_service host/none Suite
run_test "Test Runner Docker Service: Suporte a docker_service host/none e regressão de dispatch" \
    "python3 '$PLUGIN_DIR/tests/test_runner_docker_service.py' >/dev/null 2>&1"

# 49. CEH Core Public API Suite (ST-02)
run_test "CEH Core Public API: Contrato ceh_core.api v1.0 e fail-closed (ST-02)" \
    "PYTHONPATH='$PLUGIN_DIR/scripts' python3 '$PLUGIN_DIR/tests/test_ceh_core_api.py' >/dev/null 2>&1"

# 50. Onda P0 Security Hardening Suite
run_test "Onda P0 Security Hardening: Bypasses G9, AST, find/rm, adapters e diff-audit" \
    "python3 '$PLUGIN_DIR/tests/test_p0_security_hardening.py' >/dev/null 2>&1"

# 51. Detecção de Projetos de Vídeo/Motion
run_test "Video Project Detection: Marcadores leves e instalação idempotente em .agents/" \
    "bash '$PLUGIN_DIR/tests/test-video-detection.sh' >/dev/null 2>&1"

# 52. SessionStart Snapshot Hook & Detector de Rules >24KB (Onda 8)
run_test "SessionStart Snapshot: Snapshot read-only <=1500B, skip-list e detector >24KB" \
    "python3 '$PLUGIN_DIR/tests/test_session_snapshot.py' >/dev/null 2>&1"

# 53. Output Filter Head-Tail + Spill Seguro + Error-Hydrate + test-runner (Onda 8)
run_test "Output Filter: UTF-8 Head-Tail, water-filling, spill 0600, blocklist e test-runner" \
    "python3 '$PLUGIN_DIR/tests/test_output_filter.py' >/dev/null 2>&1"

# 54. Benchmark Offline de Transcripts (Onda 8)
run_test "CEH Bench: Análise e comparação offline read-only de transcript.jsonl" \
    "python3 '$PLUGIN_DIR/tests/test_ceh_bench.py' >/dev/null 2>&1"



if [[ "$CEH_PARALLEL_POOL" -eq 1 ]]; then
    flush_parallel_results
fi

SUITE_DURATION=$(( $(date +%s) - SUITE_START ))

echo ""
echo "============================================================"
echo "TEST RESULTS SUMMARY:"
echo "Total Tests:    $TOTAL_TESTS"
echo "Passed Tests:   $PASSED_TESTS"
echo "Failed Tests:   $FAILED_TESTS"
echo "Total Duration: ${SUITE_DURATION}s"
echo "============================================================"
if [[ -f "$TMP_HOME/durations.txt" ]]; then
    echo "Top 5 Slower Tests (Ponytail Wall-Clock Telemetry):"
    sort -rn -k1,1 "$TMP_HOME/durations.txt" | head -n 5 | while read -r dur num name; do
        printf "  • %4ds | Test %02d: %s\n" "$dur" "$num" "$name"
    done
    echo "============================================================"
fi

if [[ $FAILED_TESTS -eq 0 ]]; then
    echo -e "\033[0;32mALL CEH HARNESS TESTS PASSED SUCCESSFULLY (100%)\033[0m"
    exit 0
else
    echo -e "\033[0;31mSOME TESTS FAILED\033[0m"
    exit 1
fi
