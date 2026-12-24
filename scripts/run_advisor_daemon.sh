#!/usr/bin/env bash
set -euo pipefail
REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$REPO_DIR"

if [[ -x "$REPO_DIR/.venv/bin/python3" ]]; then
  PY="$REPO_DIR/.venv/bin/python3"
else
  PY="$(command -v python3)"
fi

# Keep Mac awake (idle sleep prevented) while NSE Market-Hours Advisor Daemon is active
if command -v caffeinate >/dev/null 2>&1; then
  exec caffeinate -i "$PY" -m src.pilot_runner advisor-daemon "$@"
else
  exec "$PY" -m src.pilot_runner advisor-daemon "$@"
fi
