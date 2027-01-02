#!/bin/bash
set -e

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$SCRIPT_DIR"

if [ -x "$SCRIPT_DIR/.venv/bin/python" ]; then
    PY="$SCRIPT_DIR/.venv/bin/python"
elif [ -x "$SCRIPT_DIR/../.venv/bin/python" ]; then
    PY="$SCRIPT_DIR/../.venv/bin/python"
elif [ -x "$SCRIPT_DIR/../.venv-integrations/bin/python" ]; then
    PY="$SCRIPT_DIR/../.venv-integrations/bin/python"
else
    PY="python3"
fi

echo
echo "========================================"
echo "  MarketBase Tools Hub & Setup Assistant"
echo "========================================"
echo

exec "$PY" "$SCRIPT_DIR/run_setup_assistant.py" "$@"
