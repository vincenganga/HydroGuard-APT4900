#!/usr/bin/env bash
# Remove subscribers (and their SES sandbox identities) listed in the local CSV,
# or every subscriber of the monitoring point with --all (use before teardown).
# Prints counts only.
#   scripts/remove_subscribers.sh [--file PATH | --all]
set -euo pipefail
cd "$(dirname "$0")/.."
: "${AWS_PROFILE:?Run: export AWS_PROFILE=hydroguard (after aws sso login --profile hydroguard)}"
PY=python3; [ -x .venv/bin/python ] && PY=.venv/bin/python
exec "$PY" scripts/_subscribers.py remove "$@"
