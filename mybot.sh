#!/usr/bin/env bash
cd "$(dirname "${BASH_SOURCE[0]}")" || exit 1
PY=python3
[ -x .venv/bin/python ] && PY=.venv/bin/python
if [ "$1" = "doctor" ]; then
    shift
    exec "$PY" doctor.py "$@"
fi
exec "$PY" tui.py "$@"
