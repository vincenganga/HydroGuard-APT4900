#!/usr/bin/env bash
# Backend demonstration: (a) newest readings straight from DynamoDB, (b) the same through the Cognito-protected
# API (GET /readings and /readings/latest) with its JSON, (c) a row-by-row match check.
# Needs a saved test-user token from the last 60 minutes:  scripts/s01_token.sh save
# Never prints the token or any contact address; the API host is masked unless --show-url.
#   scripts/demo_backend.sh [--limit 1-20] [--show-url]
set -euo pipefail
cd "$(dirname "$0")/.."
: "${AWS_PROFILE:?Run: export AWS_PROFILE=hydroguard (after aws sso login --profile hydroguard)}"
PY=python3; [ -x .venv/bin/python ] && PY=.venv/bin/python
exec "$PY" scripts/_demo_backend.py "$@"
