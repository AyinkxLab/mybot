#!/usr/bin/env bash
cd "$(dirname "${BASH_SOURCE[0]}")" || exit 1
if [ -x .venv/bin/python ]; then
    exec .venv/bin/python tui.py "$@"
fi
exec python3 tui.py "$@"
