#!/usr/bin/env bash
set -euo pipefail

REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
SCRIPTS_DIR="$(cd "$(dirname "$0")" && pwd)"

if [[ -x "$REPO_DIR/.venv/bin/python3" ]]; then
    PYTHON_BIN="$REPO_DIR/.venv/bin/python3"
else
    PYTHON_BIN="$(command -v python3)"
fi

if [[ -z "$PYTHON_BIN" ]]; then
    echo "ERROR: No python3 interpreter found." >&2
    exit 1
fi

mkdir -p "$HOME/Library/LaunchAgents" "$REPO_DIR/logs"
chmod +x "$SCRIPTS_DIR/run_advisor_daemon.sh" "$SCRIPTS_DIR/run_mcp_server.sh" "$REPO_DIR/Start_AgentTradeHarness.command" 2>/dev/null || true

for PLIST_NAME in com.nse.papertrader.eod.plist com.nse.papertrader.intraday.plist com.nse.advisor.daemon.plist; do
    if [[ ! -f "$SCRIPTS_DIR/$PLIST_NAME" ]]; then
        continue
    fi
    PLIST_DST="$HOME/Library/LaunchAgents/$PLIST_NAME"
    sed -e "s|/path/to/nse-paper-trader/.venv/bin/python3|$PYTHON_BIN|g" \
        -e "s|/path/to/nse-paper-trader|$REPO_DIR|g" \
        -e "s|__PROJECT_DIR__|$REPO_DIR|g" \
        "$SCRIPTS_DIR/$PLIST_NAME" > "$PLIST_DST"
    launchctl unload "$PLIST_DST" 2>/dev/null || true
    launchctl load "$PLIST_DST"
    echo "Loaded macOS launchd job ($PYTHON_BIN): $PLIST_DST"
done
