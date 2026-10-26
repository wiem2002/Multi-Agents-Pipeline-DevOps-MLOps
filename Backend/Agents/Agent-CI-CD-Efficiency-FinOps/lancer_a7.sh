#!/usr/bin/env bash
set -e
cd "$(dirname "$0")"
for v in ../.venv .venv ../../.venv ../../../.venv; do
    if [ -f "$v/bin/activate" ]; then source "$v/bin/activate"; break; fi
done
if [ -f "../Agent-A6-Reliability-Drift/requirements-api.txt" ]; then
    pip install -q -r ../Agent-A6-Reliability-Drift/requirements-api.txt
fi
python api_a7.py "$@"
