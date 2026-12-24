#!/usr/bin/env bash
set -euo pipefail
REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$REPO_DIR"

if [[ -x "$REPO_DIR/.venv/bin/python3" ]]; then
  PY="$REPO_DIR/.venv/bin/python3"
else
  PY="$(command -v python3)"
fi

exec "$PY" -m src.pilot_runner --config "$REPO_DIR/config.yaml" mcp-server
