#!/usr/bin/env bash
set -euo pipefail

APP_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
cd "$APP_DIR"

if [[ "$(uname -m)" != "aarch64" ]]; then
    echo "This setup expects 64-bit Raspberry Pi OS (aarch64)."
    echo "Install the 64-bit OS image on the Raspberry Pi 5, then run setup.sh again."
    exit 1
fi

if ! command -v apt-get >/dev/null 2>&1; then
    echo "This setup script requires Raspberry Pi OS or another Debian-based system."
    exit 1
fi

GLIBC_VERSION="$(ldd --version | head -n 1 | awk '{print $NF}')"
if ! dpkg --compare-versions "$GLIBC_VERSION" ge 2.31; then
    echo "PySide6 needs glibc 2.31 or newer; this system has glibc $GLIBC_VERSION."
    exit 1
fi

echo "Updating Raspberry Pi package lists (sudo may ask for your password)..."
sudo apt-get update

apt_package() {
    for candidate in "$@"; do
        if apt-cache show "$candidate" >/dev/null 2>&1; then
            printf '%s' "$candidate"
            return 0
        fi
    done
    printf '%s' "$1"
}

GLIB_PACKAGE="$(apt_package libglib2.0-0 libglib2.0-0t64)"
ALSA_PACKAGE="$(apt_package libasound2 libasound2t64)"

echo "Installing Raspberry Pi system libraries..."
sudo apt-get install -y \
    python3 python3-venv python3-pip \
    libgl1 libegl1 libgbm1 \
    libfontconfig1 "$GLIB_PACKAGE" libdbus-1-3 \
    libxcb-cursor0 libxcb-icccm4 libxcb-keysyms1 libxcb-shape0 \
    libxkbcommon0 libxkbcommon-x11-0 libx11-xcb1 \
    libnss3 libxcomposite1 libxdamage1 libxrender1 libxrandr2 \
    libxtst6 libxi6 libxshmfence1 "$ALSA_PACKAGE"

if [[ ! -x "$APP_DIR/.venv/bin/python" ]]; then
    python3 -m venv "$APP_DIR/.venv"
fi

"$APP_DIR/.venv/bin/python" -m pip install --upgrade pip
"$APP_DIR/.venv/bin/python" -m pip install -r "$APP_DIR/requirements.txt"
chmod +x "$APP_DIR/setup.sh" "$APP_DIR/run.sh"

echo
echo "Setup complete. Start SunCharm with: ./run.sh"
