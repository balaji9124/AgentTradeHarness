#!/usr/bin/env bash
# Portable Agent Skill installer for `agent-trade-harness` (SKILL.md standard).
# Works with Claude Code, Gemini CLI, LM Studio, Codex, Cursor, Windsurf, and other agents.
# Usage:
#   bash scripts/install_agent_skill.sh --all      # Install into ~/.agents/skills, ~/.claude/skills, ~/.gemini/skills, and ~/.lmstudio/skills
#   bash scripts/install_agent_skill.sh --agents   # Install into ~/.agents/skills/agent-trade-harness (universal standard)
#   bash scripts/install_agent_skill.sh --claude   # Install into ~/.claude/skills/agent-trade-harness
#   bash scripts/install_agent_skill.sh --gemini   # Install into ~/.gemini/skills/agent-trade-harness
#   bash scripts/install_agent_skill.sh --bionic   # Install into ~/.lmstudio/skills/agent-trade-harness
set -euo pipefail

REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
SKILL_NAME="agent-trade-harness"
SKILL_SRC="$REPO_DIR/skills/$SKILL_NAME"

if [[ ! -f "$SKILL_SRC/SKILL.md" ]]; then
  echo "ERROR: Missing $SKILL_SRC/SKILL.md" >&2
  exit 1
fi

install_to() {
  local target_base="$1"
  local label="$2"
  mkdir -p "$target_base"
  local dst="$target_base/$SKILL_NAME"
  rm -rf "$dst"
  ln -s "$SKILL_SRC" "$dst"
  echo "Installed $label skill symlink: $dst -> $SKILL_SRC"
}

MODE="${1:---all}"
case "$MODE" in
  --agents)
    install_to "$HOME/.agents/skills" "Universal Agents (~/.agents/skills)"
    ;;
  --claude)
    install_to "$HOME/.claude/skills" "Claude Code (~/.claude/skills)"
    ;;
  --gemini)
    install_to "$HOME/.gemini/skills" "Gemini CLI (~/.gemini/skills)"
    ;;
  --bionic)
    install_to "$HOME/.lmstudio/skills" "LM Studio (~/.lmstudio/skills)"
    ;;
  --all)
    install_to "$HOME/.agents/skills" "Universal Agents (~/.agents/skills)"
    install_to "$HOME/.claude/skills" "Claude Code (~/.claude/skills)"
    install_to "$HOME/.gemini/skills" "Gemini CLI (~/.gemini/skills)"
    install_to "$HOME/.lmstudio/skills" "LM Studio (~/.lmstudio/skills)"
    ;;
  *)
    echo "Usage: $0 [--all|--agents|--claude|--gemini|--bionic]" >&2
    exit 1
    ;;
esac
