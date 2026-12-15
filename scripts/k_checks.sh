#!/usr/bin/env bash
# K-02: usage vs free allowances using only free read APIs (no Cost Explorer calls). K-01 is manual: docs/K_TESTS.md.
set -euo pipefail
cd "$(dirname "$0")/.."
: "${AWS_PROFILE:?Run: export AWS_PROFILE=hydroguard (after aws sso login --profile hydroguard)}"
PY=python3; [ -x .venv/bin/python ] && PY=.venv/bin/python
exec "$PY" scripts/_k_checks.py "$@"
