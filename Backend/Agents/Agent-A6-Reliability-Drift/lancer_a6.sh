#!/usr/bin/env bash
# Lance l'API de l'agent A6 (port 8600) — Linux / macOS / Git Bash
cd "$(dirname "$0")"
for v in .venv ../.venv ../../.venv ../../../.venv; do [ -f "$v/bin/activate" ] && . "$v/bin/activate" && break; done
python -m pip install -q -r requirements-api.txt
python api_a6.py "$@"
