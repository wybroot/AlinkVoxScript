#!/bin/sh
set -eu
cd "$(dirname "$0")"
if [ ! -x .venv/bin/python ]; then
    python3.11 -m venv .venv
fi
if ! cmp -s requirements.lock .venv/installed.lock; then
    .venv/bin/python -m pip install -r requirements.lock
    cp requirements.lock .venv/installed.lock
fi
exec .venv/bin/python capture.py "$@"
