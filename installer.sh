#!/usr/bin/env bash
# Première installation (Linux / macOS) : .venv commun + dépendances des deux agents + API
set -e; cd "$(dirname "$0")"
[ -d .venv ] || python3 -m venv .venv
. .venv/bin/activate
pip install -q --upgrade pip
pip install -r agentdeploy-A6-reliability/requirements.txt -r agentdeploy-A2-diagnostic/requirements.txt -r agentdeploy-A6-reliability/requirements-api.txt httpx
for d in agentdeploy-A6-reliability agentdeploy-A2-diagnostic; do [ -f $d/.env ] || cp $d/.env.example $d/.env; done
echo "Installation terminée. Suite : ./start_all.sh"
