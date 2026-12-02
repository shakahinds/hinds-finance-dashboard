#!/bin/bash
# Launchd wrapper: loads .env, clears the PYTHONPATH leak from Hermes tooling,
# and execs uvicorn under this project's own virtualenv.
cd "$(dirname "$0")"
unset PYTHONPATH
set -a
source .env
set +a
exec .venv/bin/python -m uvicorn backend.main:app --host 127.0.0.1 --port 8010
