#!/usr/bin/env bash
set -e
cd "$(dirname "$0")"
PYTHON="../.venv/bin/python"
if [ ! -f "$PYTHON" ]; then
    PYTHON="python3"
fi
echo "Démarrage de l'Agent A3 (Code Repair) sur le port 8606..."
exec "$PYTHON" api_a3.py --port 8606
