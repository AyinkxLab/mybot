#!/usr/bin/env bash
# One-time setup for Linux (Ubuntu, Kali) and macOS.
set -euo pipefail
root="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$root"

python3 -m venv .venv
. .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt

# Browser control needs bundled Chromium plus system libraries.
python -m playwright install chromium || {
    echo "Playwright install failed. On Ubuntu/Kali run:"
    echo "  sudo python -m playwright install --with-deps chromium"
}

chmod +x mybot.sh
mkdir -p "$HOME/.local/bin"
ln -sf "$root/mybot.sh" "$HOME/.local/bin/mybot"

echo "Done. If 'mybot' is not found, add ~/.local/bin to PATH."
