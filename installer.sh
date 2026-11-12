#!/usr/bin/env bash
# Première installation (Linux / macOS) : .venv commun + dépendances des deux agents + API
set -e; cd "$(dirname "$0")"
[ -d .venv ] || python3 -m venv .venv
. .venv/bin/activate
pip install -q --upgrade pip
A6="Backend/Agents/Agent-A6-Reliability-Drift"
[ -d "$A6" ] || A6="agentdeploy-A6-reliability"
A2="Backend/Agents/Agent-A2-Diagnosis-RCA"
[ -d "$A2" ] || A2="agentdeploy-A2-diagnostic"
A7="Backend/Agents/Agent-CI-CD-Efficiency-FinOps"

pip install -r "$A6/requirements.txt" -r "$A2/requirements.txt" -r "$A6/requirements-api.txt" -r "$A7/requirements-data.txt" httpx
for d in "$A6" "$A2" "$A7"; do [ -f "$d/.env" ] || ([ -f "$d/.env.example" ] && cp "$d/.env.example" "$d/.env"); done
echo "Installation terminée. Suite : ./start_all.sh"
