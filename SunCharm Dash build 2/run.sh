#!/usr/bin/env bash
set -euo pipefail

APP_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
cd "$APP_DIR"

SYSTEM_PYTHON="$(command -v python3 || true)"
if [[ -z "$SYSTEM_PYTHON" ]]; then
    echo "Python 3 is not installed. Run ./setup.sh first."
    exit 1
fi

if ! "$SYSTEM_PYTHON" -c "import PySide6.QtCore, PySide6.QtWidgets, PySide6.QtWebEngineWidgets, paho.mqtt.client, can" >/dev/null 2>&1; then
    echo "System Python is missing SunCharm dependencies. Run ./setup.sh first."
    exit 1
fi

LOG_FILE="$APP_DIR/run-error.log"
printf '\n--- SunCharm start: %s ---\n' "$(date --iso-8601=seconds)" >> "$LOG_FILE"
set +e
"$SYSTEM_PYTHON" -u "$APP_DIR/main.py" "$@" 2>&1 | tee -a "$LOG_FILE"
APP_STATUS=${PIPESTATUS[0]}
set -e

if [[ "$APP_STATUS" -ne 0 ]]; then
    echo "SunCharm exited with code $APP_STATUS. Details were saved to $LOG_FILE"
fi
exit "$APP_STATUS"
