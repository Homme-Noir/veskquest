#!/usr/bin/env bash
# One-step launcher: sets up a local virtualenv on first run, then starts veskquest.
set -euo pipefail

cd "$(dirname "$(readlink -f "$0")")"
VENV=".venv"
STAMP="$VENV/.installed"

# (Re)install when the venv is missing, a previous setup was interrupted,
# or requirements.txt changed since the last install.
if [ ! -f "$STAMP" ] || [ requirements.txt -nt "$STAMP" ]; then
    echo "Setting up virtual environment in $VENV ..."
    python3 -m venv "$VENV"
    "$VENV/bin/python" -m pip install --quiet --disable-pip-version-check -r requirements.txt
    touch "$STAMP"
fi

exec "$VENV/bin/python" -m veskquest "$@"
