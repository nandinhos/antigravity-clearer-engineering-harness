#!/usr/bin/env bash
# ==============================================================================
# test-video-detection.sh - Deterministic tests for video project detection
# ==============================================================================
set -euo pipefail

PLUGIN_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DETECT="$PLUGIN_DIR/scripts/detect-project.sh"
ENABLE="$PLUGIN_DIR/scripts/ceh-enable-video.sh"

TMP_ROOT="$(mktemp -d "${TMPDIR:-/tmp}/ceh-video-test-XXXXXX")"
trap 'rm -rf "$TMP_ROOT"' EXIT

PLUGIN_FIXTURE="$TMP_ROOT/plugin-fixture"
mkdir -p \
    "$PLUGIN_FIXTURE/rules" \
    "$PLUGIN_FIXTURE/skills/documentary-collage-motion" \
    "$PLUGIN_FIXTURE/agents"
echo '# Documentary Collage Motion Rule Fixture' > "$PLUGIN_FIXTURE/rules/AGENTS.md"
echo '# Documentary Collage Motion Skill Fixture' > "$PLUGIN_FIXTURE/skills/documentary-collage-motion/SKILL.md"
echo '# Collage QA Reviewer Agent Fixture' > "$PLUGIN_FIXTURE/agents/collage-qa-reviewer.md"
export CEH_VIDEO_PLUGIN_DIR="$PLUGIN_FIXTURE"

PASS=0
FAIL=0

assert_ok() {
    local label="$1"
    echo "[PASS] $label"
    PASS=$((PASS + 1))
}

assert_fail() {
    local label="$1"
    echo "[FAIL] $label" >&2
    FAIL=$((FAIL + 1))
}

# 1. Projeto sem marcadores de vídeo (incluindo .mp4 dentro de node_modules)
NO_VIDEO="$TMP_ROOT/no-video"
mkdir -p "$NO_VIDEO/node_modules/pkg"
touch "$NO_VIDEO/node_modules/pkg/demo.mp4"
echo '{"name":"plain-app"}' > "$NO_VIDEO/package.json"

OUT_NO_VIDEO="$(bash "$DETECT" "$NO_VIDEO")"
if echo "$OUT_NO_VIDEO" | grep -q "\[VIDEO\]"; then
    assert_fail "Projeto sem vídeo deve ser silencioso (node_modules ignorado)"
else
    assert_ok "Projeto sem vídeo ignorado silenciosamente"
fi

# 2. Projeto com marcador de vídeo sem .agents/ instalado
WITH_VIDEO="$TMP_ROOT/with-video"
mkdir -p "$WITH_VIDEO"
echo '<html></html>' > "$WITH_VIDEO/composition.html"

OUT_BEFORE="$(bash "$DETECT" "$WITH_VIDEO")"
if echo "$OUT_BEFORE" | grep -q "ceh-enable-video.sh"; then
    assert_ok "Projeto com vídeo sem .agents/ indica ceh-enable-video.sh"
else
    assert_fail "Projeto com vídeo não indicou ceh-enable-video.sh"
fi

# 2b. Invocação por path relativo apontando para outro TARGET_DIR (regressão P2)
OUT_REL="$(cd "$PLUGIN_DIR/.." && bash "clearer-engineering/scripts/detect-project.sh" "$WITH_VIDEO")"
if echo "$OUT_REL" | grep -q "$PLUGIN_DIR/scripts/ceh-enable-video.sh"; then
    assert_ok "Invocação por path relativo resolve SCRIPT_DIR_ABS antes de cd TARGET_DIR"
else
    assert_fail "Invocação por path relativo falhou ao resolver SCRIPT_DIR_ABS"
fi

# 3. Instalação idempotente via ceh-enable-video.sh (2x)
bash "$ENABLE" "$WITH_VIDEO" >/dev/null
bash "$ENABLE" "$WITH_VIDEO" >/dev/null

if [[ -f "$WITH_VIDEO/.agents/rules/documentary-collage-motion.md" ]] && \
   [[ -f "$WITH_VIDEO/.agents/skills/documentary-collage-motion/SKILL.md" ]] && \
   [[ -f "$WITH_VIDEO/.agents/agents/collage-qa-reviewer.md" ]]; then
    assert_ok "ceh-enable-video.sh copiou regra, skill e subagente de forma idempotente"
else
    assert_fail "ceh-enable-video.sh não criou todos os arquivos esperados em .agents/"
fi

# 4. Projeto com marcador de vídeo e .agents/ configurado
OUT_AFTER="$(bash "$DETECT" "$WITH_VIDEO")"
if echo "$OUT_AFTER" | grep -q "\[VIDEO\] Local collage-motion configured"; then
    assert_ok "Projeto configurado reporta [VIDEO] Local collage-motion configured"
else
    assert_fail "Projeto configurado não reportou [VIDEO] Local collage-motion configured"
fi

echo "Summary: PASS=$PASS FAIL=$FAIL"
[[ $FAIL -eq 0 ]]
