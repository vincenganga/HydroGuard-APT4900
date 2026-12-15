#!/usr/bin/env bash
# Demo: one live reading on demand (no infrastructure change; the 5-minute schedule is never touched).
#   scripts/demo_trigger.sh                 breach (threshold + 0.50 m) -> alert email -> dashboard
#   scripts/demo_trigger.sh --level 4.80    breach at a chosen level
#   scripts/demo_trigger.sh --clear         normal reading (2.50 m): no email
# Prints counts only, never an address. See scripts/_demo_trigger.py.
set -euo pipefail
cd "$(dirname "$0")/.."
: "${AWS_PROFILE:?Run: export AWS_PROFILE=hydroguard (after aws sso login --profile hydroguard)}"
PY=python3; [ -x .venv/bin/python ] && PY=.venv/bin/python
exec "$PY" scripts/_demo_trigger.py "$@"
