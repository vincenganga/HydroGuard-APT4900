#!/usr/bin/env bash
# Add subscribers from a git-ignored local CSV (default: subscribers.local.csv).
# CSV lines: contact,channel,audience   (see scripts/_subscribers.py)
# Prints counts only; contacts never reach the repo, logs or Terraform state.
#   scripts/add_subscribers.sh [--file PATH] [--yes]
set -euo pipefail
cd "$(dirname "$0")/.."
: "${AWS_PROFILE:?Run: export AWS_PROFILE=hydroguard (after aws sso login --profile hydroguard)}"
PY=python3; [ -x .venv/bin/python ] && PY=.venv/bin/python
exec "$PY" scripts/_subscribers.py add "$@"
