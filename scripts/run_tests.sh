#!/usr/bin/env bash
# Unit tests only (no AWS access needed). Integration tests: see README.
set -euo pipefail
cd "$(dirname "$0")/.."
PY=python3; [ -x .venv/bin/python ] && PY=.venv/bin/python
PYTHONDONTWRITEBYTECODE=1 exec "$PY" -m pytest "$@"
