#!/usr/bin/env bash
# R-01 72-hour run. Usage: scripts/r01_run.sh start | stop | report
# Read the header of scripts/_r01.py first. The schedule is ALWAYS disabled at the end, on Ctrl-C, on errors,
# and (as a last resort) the Lambda stops storing readings at start + 72 h by itself.
set -euo pipefail
cd "$(dirname "$0")/.."
: "${AWS_PROFILE:?Run: export AWS_PROFILE=hydroguard (after aws sso login --profile hydroguard)}"
PY=python3; [ -x .venv/bin/python ] && PY=.venv/bin/python
exec "$PY" scripts/_r01.py "$@"
