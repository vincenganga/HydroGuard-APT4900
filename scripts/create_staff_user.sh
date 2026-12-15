#!/usr/bin/env bash
# Create staff dashboard users from a git-ignored CSV (default: staff.local.csv).
# No email is sent and no paid service is used; passwords go to a private file, never the screen.
#   scripts/create_staff_user.sh [--file PATH] [--permanent] [--yes]
set -euo pipefail
cd "$(dirname "$0")/.."
: "${AWS_PROFILE:?Run: export AWS_PROFILE=hydroguard (after aws sso login --profile hydroguard)}"
PY=python3; [ -x .venv/bin/python ] && PY=.venv/bin/python
exec "$PY" scripts/_staff.py "$@"
