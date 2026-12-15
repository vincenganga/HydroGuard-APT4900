#!/usr/bin/env bash
# P-01 / P-02 latency tests. Usage: scripts/p_latency.sh p01   |   scripts/p_latency.sh p02
# Read the header of scripts/_p_latency.py first: it sends real emails (SES sandbox: 200 per day).
set -euo pipefail
cd "$(dirname "$0")/.."
: "${AWS_PROFILE:?Run: export AWS_PROFILE=hydroguard (after aws sso login --profile hydroguard)}"
PY=python3; [ -x .venv/bin/python ] && PY=.venv/bin/python
exec "$PY" scripts/_p_latency.py "$@"
