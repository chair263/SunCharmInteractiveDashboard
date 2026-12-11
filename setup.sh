#!/usr/bin/env bash
set -euo pipefail

APP_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
cd "$APP_DIR"

if ! command -v apt-get >/dev/null 2>&1; then
    echo "This setup script requires Raspberry Pi OS or another Debian-based system."
    exit 1
fi

echo "Updating package lists (sudo may ask for your password)..."
sudo apt-get update

echo "Installing PySide6, IDLE, MQTT, and CAN into system Python..."
sudo apt-get install -y \
    python3 idle \
    python3-pyside6.qtwidgets python3-pyside6.qtwebenginewidgets \
    python3-paho-mqtt python3-can

python3 -c "import PySide6.QtCore, PySide6.QtWidgets, PySide6.QtWebEngineWidgets, paho.mqtt.client, can"
chmod +x "$APP_DIR/setup.sh" "$APP_DIR/run.sh"

echo
echo "Setup complete. System Python now has the app dependencies and IDLE."
echo "Start SunCharm with: ./run.sh"
