#!/usr/bin/env bash
# Lance l'API de l'agent A1 Observability & Detection (port 8603)
set -e
cd "$(dirname "$0")"
for v in .venv ../.venv ../../.venv ../../../.venv; do
  if [ -f "$v/bin/activate" ]; then . "$v/bin/activate"; break; fi
done
python api_a1.py "$@"
