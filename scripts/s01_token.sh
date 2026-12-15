#!/usr/bin/env bash
# S-01 expired-token helper. Usage: scripts/s01_token.sh save | check | clear
# The password is asked for by Python's getpass (hidden); it never appears on a command line or in history.
set -euo pipefail
cd "$(dirname "$0")/.."
if [ "${1:-}" = "save" ]; then
  : "${AWS_PROFILE:?Run: export AWS_PROFILE=hydroguard (after aws sso login --profile hydroguard)}"
fi
PY=python3; [ -x .venv/bin/python ] && PY=.venv/bin/python
exec "$PY" scripts/_s01_token.py "$@"
