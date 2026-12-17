#!/usr/bin/env bash
# ==============================================================================
# ceh-enable-video.sh - Idempotent local installer for documentary-collage-motion
# ==============================================================================
set -euo pipefail

TARGET_DIR="${1:-$(pwd)}"
if [[ ! -d "$TARGET_DIR" ]]; then
    echo "[ERROR] Diretório alvo não encontrado: $TARGET_DIR" >&2
    exit 1
fi
TARGET_DIR="$(cd "$TARGET_DIR" && pwd)"

VIDEO_PLUGIN_DIR="${CEH_VIDEO_PLUGIN_DIR:-$HOME/.gemini/config/plugins/documentary-collage-motion}"

SRC_RULE="$VIDEO_PLUGIN_DIR/rules/AGENTS.md"
SRC_SKILL="$VIDEO_PLUGIN_DIR/skills/documentary-collage-motion"
SRC_AGENT="$VIDEO_PLUGIN_DIR/agents/collage-qa-reviewer.md"

for required in "$SRC_RULE" "$SRC_AGENT"; do
    if [[ ! -f "$required" ]]; then
        echo "[ERROR] Asset de origem ausente: $required" >&2
        exit 1
    fi
done
if [[ ! -d "$SRC_SKILL" ]]; then
    echo "[ERROR] Diretório de skill ausente: $SRC_SKILL" >&2
    exit 1
fi

DST_AGENTS_DIR="$TARGET_DIR/.agents"
mkdir -p \
    "$DST_AGENTS_DIR/rules" \
    "$DST_AGENTS_DIR/skills/documentary-collage-motion" \
    "$DST_AGENTS_DIR/agents"

cp -f "$SRC_RULE" "$DST_AGENTS_DIR/rules/documentary-collage-motion.md"
cp -af "$SRC_SKILL/." "$DST_AGENTS_DIR/skills/documentary-collage-motion/"
cp -f "$SRC_AGENT" "$DST_AGENTS_DIR/agents/collage-qa-reviewer.md"

echo "[VIDEO] Local collage-motion configured in: $DST_AGENTS_DIR"
echo "  - $DST_AGENTS_DIR/rules/documentary-collage-motion.md"
echo "  - $DST_AGENTS_DIR/skills/documentary-collage-motion/"
echo "  - $DST_AGENTS_DIR/agents/collage-qa-reviewer.md"
