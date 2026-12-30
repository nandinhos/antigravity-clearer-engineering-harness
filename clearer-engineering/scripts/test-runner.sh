#!/usr/bin/env bash
# test-runner.sh - Evidence-Capturing Test Runner for CLEARER Harness
set -u
echo "=== [CEH Deterministic Test Runner] ==="; echo "Timestamp: $(date -u +"%Y-%m-%dT%H:%M:%SZ")"; echo "Working Directory: $(pwd)"; echo ""

# Portable timeout runner (supports Linux timeout, macOS gtimeout or direct fallback)
_run_with_timeout() {
    local secs="$1"; shift
    if command -v timeout >/dev/null 2>&1; then timeout "$secs" "$@"
    elif command -v gtimeout >/dev/null 2>&1; then gtimeout "$secs" "$@"
    else "$@"; fi
}

# Auto-detect the canonical test runner based on files
DETECTED_CMD=""
if [[ -f "composer.json" ]]; then
    if [[ -f "vendor/bin/pest" ]] || grep -q '"pestphp/pest"' composer.json 2>/dev/null; then DETECTED_CMD="./vendor/bin/pest"
    elif [[ -f "vendor/bin/phpunit" ]] || [[ -f "phpunit.xml" ]]; then DETECTED_CMD="./vendor/bin/phpunit"
    elif [[ -f "artisan" ]]; then DETECTED_CMD="php artisan test"; fi
elif [[ -f "package.json" ]] && grep -q '"test"' package.json 2>/dev/null && ! grep -q 'no test specified' package.json 2>/dev/null; then
    if [[ -f "pnpm-lock.yaml" ]]; then DETECTED_CMD="pnpm test"
    elif [[ -f "yarn.lock" ]]; then DETECTED_CMD="yarn test"
    elif [[ -f "bun.lockb" ]] || [[ -f "bun.lock" ]]; then DETECTED_CMD="bun test"
    else DETECTED_CMD="npm test"; fi
elif [[ -f "pytest.ini" ]] || [[ -f "conftest.py" ]]; then
    if command -v pytest >/dev/null 2>&1; then DETECTED_CMD="pytest"
    elif python3 -m pytest --version >/dev/null 2>&1; then DETECTED_CMD="python3 -m pytest"
    else echo "STATUS: NOT RUN"; echo "REASON: Projeto requer pytest, mas runner não está disponível."; exit 1; fi
elif [[ -d "tests" && ( -f "pyproject.toml" || -f "requirements.txt" ) ]]; then DETECTED_CMD="python3 -m unittest"
elif [[ -f "go.mod" ]]; then DETECTED_CMD="go test ./..."
elif [[ -f "Cargo.toml" ]]; then DETECTED_CMD="cargo test"
fi

# Canonical command & optional docker_service declared by the project
CONFIG_CMD=""
CONFIG_DOCKER_SVC=""
CONFIG_OK=1
REPO_ROOT=$(git rev-parse --show-toplevel 2>/dev/null || pwd)
if git rev-parse --is-inside-work-tree >/dev/null 2>&1; then
    if [[ -f "$REPO_ROOT/.ceh/config.json" ]]; then
        if git cat-file -e "HEAD:.ceh/config.json" 2>/dev/null && git -C "$REPO_ROOT" diff --quiet HEAD -- .ceh/config.json 2>/dev/null; then
            CONFIG_CMD=$(git -C "$REPO_ROOT" show "HEAD:.ceh/config.json" 2>/dev/null | python3 -c 'import json,sys; d=json.load(sys.stdin); print(d.get("canonical_test_command",""))' 2>/dev/null) || CONFIG_OK=0
            CONFIG_DOCKER_SVC=$(git -C "$REPO_ROOT" show "HEAD:.ceh/config.json" 2>/dev/null | python3 -c 'import json,sys; d=json.load(sys.stdin); print(d.get("docker_service") or "")' 2>/dev/null || true)
        else
            CONFIG_OK=0
        fi
    elif git cat-file -e "HEAD:.ceh/config.json" 2>/dev/null; then
        CONFIG_OK=0
    fi
elif [[ -f "$REPO_ROOT/.ceh/config.json" ]]; then
    CONFIG_CMD=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1])).get("canonical_test_command",""))' "$REPO_ROOT/.ceh/config.json" 2>/dev/null) || CONFIG_OK=0
    CONFIG_DOCKER_SVC=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1])).get("docker_service") or "")' "$REPO_ROOT/.ceh/config.json" 2>/dev/null || true)
fi

FORCE_RUN=0; [[ "${1:-}" == "--force" ]] && { FORCE_RUN=1; shift; }
if [[ $# -gt 0 ]]; then TEST_CMD="$*"
elif [[ -n "$CONFIG_CMD" ]]; then TEST_CMD="$CONFIG_CMD"
else TEST_CMD="$DETECTED_CMD"; fi

if [[ -z "$TEST_CMD" ]]; then
    echo "STATUS: NOT RUN"; echo "REASON: No test suite or command detected in this workspace."; echo "EXIT CODE: 1"; exit 1
fi

RAW_TEST_CMD="$TEST_CMD"
CLEAN_RUNNER=$(echo "$TEST_CMD" | sed -E 's/^[[:space:]]*rtk([[:space:]]+proxy)?[[:space:]]+//')
CANONICAL_CMD="${CONFIG_CMD:-$DETECTED_CMD}"

# Only the canonical command grants a push certificate; comparison, not inspection
CANONICAL_VERIFIED=false
if [[ $CONFIG_OK -eq 0 ]]; then
    echo "[CEH WARNING] ⚠️ .ceh/config.json é inválido. Este comando NÃO concederá certificado válido para git push."
elif [[ -n "$CANONICAL_CMD" && "$CLEAN_RUNNER" == "$CANONICAL_CMD" ]]; then
    CANONICAL_VERIFIED=true
else
    echo "[CEH WARNING] ⚠️ O comando '$TEST_CMD' difere da suíte canônica ('${CANONICAL_CMD:-não detectada}')."
    echo "[CEH WARNING] Este comando NÃO concederá certificado válido de liberação para git push."
fi

# A certificate must describe the commit, so the worktree must match HEAD
WORKTREE_DIRTY=0
HEAD_BEFORE=""
if git rev-parse --is-inside-work-tree >/dev/null 2>&1; then
    HEAD_BEFORE=$(git -C "$REPO_ROOT" rev-parse HEAD 2>/dev/null || echo "untracked")
    DIRTY_FILES=$(git -C "$REPO_ROOT" status --porcelain -- ':(top)' ':(top,exclude).ceh/last-ci-run.json' ':(top,exclude).ceh/last-ci-run.log' 2>/dev/null)
    if [[ -n "$DIRTY_FILES" ]]; then
        WORKTREE_DIRTY=1
        echo "[CEH WARNING] ⚠️ Worktree com alterações não commitadas. Os testes rodam, mas o certificado NÃO será emitido."
        echo "[CEH WARNING] Commite, descarte ou adicione ao .gitignore:"
        echo "$DIRTY_FILES" | head -n 5 | sed 's/^/    /'
    fi
fi

# Fast Promotion: se o commit atual tiver árvore idêntica ao último certificado aprovado, renova em 0.1s
if [[ "$FORCE_RUN" -eq 0 && "$CANONICAL_VERIFIED" == "true" && "$WORKTREE_DIRTY" -eq 0 && -n "$HEAD_BEFORE" && -f "$REPO_ROOT/.ceh/last-ci-run.json" ]]; then
    P_INFO=$(python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); print(f"{d.get(\"commit_hash\",\"\")} {d.get(\"status\",\"\")} {str(d.get(\"canonical_verified\",False)).lower()}")' "$REPO_ROOT/.ceh/last-ci-run.json" 2>/dev/null || true)
    P_C=$(echo "$P_INFO" | awk '{print $1}'); P_S=$(echo "$P_INFO" | awk '{print $2}'); P_V=$(echo "$P_INFO" | awk '{print $3}')
    if [[ "$P_S" == "PASS" && "$P_V" == "true" && -n "$P_C" && "$P_C" != "$HEAD_BEFORE" ]] && git -C "$REPO_ROOT" diff --quiet "$P_C" "$HEAD_BEFORE" -- 2>/dev/null; then
        echo "[CEH PROMOTION FAST-PATH] ⚡ Árvore idêntica ao commit certificado ($P_C). Renovando certificado canônico em 0.1s..."
        NOW_ISO=$(date -u +"%Y-%m-%dT%H:%M:%SZ")
        python3 -c 'import json,os,sys; p,c,t,cmd,raw,v,s,code=sys.argv[1:]; open(p+".tmp","w",encoding="utf-8").write(json.dumps({"commit_hash":c,"timestamp":t,"command":cmd,"normalized_runner":raw,"canonical_verified":v=="true","status":s,"exit_code":int(code)},indent=2,ensure_ascii=False)); os.replace(p+".tmp",p)' "$REPO_ROOT/.ceh/last-ci-run.json" "$HEAD_BEFORE" "$NOW_ISO" "$TEST_CMD" "$RAW_TEST_CMD" "true" "PASS" "0"
        echo "STATUS:    PASS"; echo "EXIT CODE: 0"; exit 0
    fi
fi

# Runtime Adapter: Detect if test command needs container dispatch
ACTIVE_COMPOSE_SERVICES=()
if [[ "$CONFIG_DOCKER_SVC" != "host" && "$CONFIG_DOCKER_SVC" != "none" ]] && command -v docker >/dev/null 2>&1 && _run_with_timeout 2 docker info >/dev/null 2>&1; then
    if [[ -f "docker-compose.yml" || -f "docker-compose.yaml" || -f "compose.yaml" || -f "compose.yml" ]]; then
        ACTIVE_COMPOSE=$(_run_with_timeout 3 docker compose ps --services --filter "status=running" 2>/dev/null || true)
        while IFS= read -r s; do
            [[ -n "$s" ]] && ACTIVE_COMPOSE_SERVICES+=("$s")
        done <<< "$ACTIVE_COMPOSE"
    fi
fi

# If containers are actively running and the command is a bare host command, adapt it
if [[ "$CONFIG_DOCKER_SVC" == "host" || "$CONFIG_DOCKER_SVC" == "none" ]]; then
    echo "[CEH RUNTIME ADAPTER] 🖥️ docker_service='$CONFIG_DOCKER_SVC' declarado em .ceh/config.json. Executando no Host Nativo..."
elif [[ ${#ACTIVE_COMPOSE_SERVICES[@]} -gt 0 && ! "$TEST_CMD" =~ (docker|docker-compose|sail) ]]; then
    if [[ " ${ACTIVE_COMPOSE_SERVICES[*]} " == *" laravel.test "* ]]; then
        if [[ -f "vendor/bin/sail" ]]; then
            echo "[CEH RUNTIME ADAPTER] 🐳 Containers Laravel Sail ativos detectados. Despachando via Sail..."
            TEST_CMD="./vendor/bin/sail test"
            [[ "$CANONICAL_CMD" != "./vendor/bin/sail test" ]] && CANONICAL_VERIFIED=false
        else
            echo "[CEH RUNTIME ADAPTER] 🐳 Containers Compose ativos detectados. Despachando via 'laravel.test'..."
            TEST_CMD="docker compose exec -T laravel.test $TEST_CMD"
        fi
    else
        for cand_svc in "$CONFIG_DOCKER_SVC" app web php backend; do
            if [[ -n "$cand_svc" && " ${ACTIVE_COMPOSE_SERVICES[*]} " == *" $cand_svc "* ]]; then
                echo "[CEH RUNTIME ADAPTER] 🐳 Container '$cand_svc' ativo detectado. Despachando via container..."
                TEST_CMD="docker compose exec -T $cand_svc $TEST_CMD"
                break
            fi
        done
    fi
elif [[ -f "docker-compose.yml" || -f "docker-compose.yaml" || -f "compose.yaml" || -f "compose.yml" ]]; then
    [[ ! "$TEST_CMD" =~ (docker|docker-compose|sail) ]] && echo "[CEH RUNTIME ADAPTER] ℹ️ Containers desligados. Executando diretamente no Host Nativo..."
fi

# Token economy proxy: if rtk is available, wrap test command to cut output by up to 80%
if command -v rtk >/dev/null 2>&1; then
    if [[ ! "$TEST_CMD" =~ ^[[:space:]]*(rtk[[:space:]]|[A-Za-z_][A-Za-z0-9_]*=) ]]; then
        TEST_CMD="rtk $TEST_CMD"
    fi
fi

if [[ -z "${CI+x}" && "${CEH_KEEP_ENV_CI:-0}" != "1" ]]; then
    export CI=1
    echo "[CEH INFO] CI=1 aplicado por padrão (use CEH_KEEP_ENV_CI=1 ou CI=\"\" para preservar modo local)."
fi

echo "=========================================="; echo "COMMAND:   $TEST_CMD"; echo "=========================================="; echo ""

OUTPUT_FILE=$(mktemp)
set +e
eval "$TEST_CMD" > "$OUTPUT_FILE" 2>&1
EXIT_CODE=$?
set -e

FILTER_PY="$(dirname "${BASH_SOURCE[0]}")/ceh_output_filter.py"
if [[ -f "$FILTER_PY" ]] && command -v python3 >/dev/null 2>&1; then
    python3 "$FILTER_PY" --input "$OUTPUT_FILE" --exit-code "$EXIT_CODE" --cwd "$(pwd)" || cat "$OUTPUT_FILE"
else
    cat "$OUTPUT_FILE"
fi
echo ""; echo "=========================================="; echo "EXIT CODE: $EXIT_CODE"
if [[ $EXIT_CODE -eq 0 ]]; then echo "STATUS:    PASS"; else echo "STATUS:    FAIL"; fi; echo "=========================================="

# Re-validate worktree and HEAD state post-run before certificate emission (F08)
DIRTY_AFTER=""
HEAD_AFTER=""
if git rev-parse --is-inside-work-tree >/dev/null 2>&1; then
    HEAD_AFTER=$(git -C "$REPO_ROOT" rev-parse HEAD 2>/dev/null || echo "untracked")
    DIRTY_AFTER=$(git -C "$REPO_ROOT" status --porcelain -- ':(top)' ':(top,exclude).ceh/last-ci-run.json' ':(top,exclude).ceh/last-ci-run.log' 2>/dev/null)
fi

CEH_DIR="$REPO_ROOT/.ceh"
if [[ $WORKTREE_DIRTY -eq 0 && "$HEAD_BEFORE" == "$HEAD_AFTER" && -z "$DIRTY_AFTER" ]]; then
    mkdir -p "$CEH_DIR" 2>/dev/null || true
    if [[ -d "$CEH_DIR" ]]; then
        CURRENT_COMMIT=$(git -C "$REPO_ROOT" rev-parse HEAD 2>/dev/null || echo "untracked")
        NOW_ISO=$(date -u +"%Y-%m-%dT%H:%M:%SZ")
        STATUS_STR="FAIL"; [[ $EXIT_CODE -eq 0 ]] && STATUS_STR="PASS"
        python3 -c 'import json,os,sys; p,c,t,cmd,raw,v,s,code=sys.argv[1:]; open(p+".tmp","w",encoding="utf-8").write(json.dumps({"commit_hash":c,"timestamp":t,"command":cmd,"normalized_runner":raw,"canonical_verified":v=="true","status":s,"exit_code":int(code)},indent=2,ensure_ascii=False)); os.replace(p+".tmp",p)' "$CEH_DIR/last-ci-run.json" "$CURRENT_COMMIT" "$NOW_ISO" "$TEST_CMD" "$RAW_TEST_CMD" "$CANONICAL_VERIFIED" "$STATUS_STR" "$EXIT_CODE"
        cp "$OUTPUT_FILE" "$CEH_DIR/last-ci-run.log"
    fi
elif [[ $WORKTREE_DIRTY -eq 0 ]]; then
    echo "[CEH WARNING] ⚠️ A execução dos testes alterou a worktree ou HEAD. Certificado CI NÃO será emitido."
fi

rm -f "$OUTPUT_FILE"
exit $EXIT_CODE
