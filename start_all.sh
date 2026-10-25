#!/usr/bin/env bash
# Démarre la plateforme intégrée sur un seul poste : API A6 (8600) + API A2 (8601) + frontend compilé servi par A6.
set -e
ROOT="$(cd "$(dirname "$0")" && pwd)"
A6=$(dirname "$(find "$ROOT" -maxdepth 4 -name api_a6.py | head -1)")
A2=$(dirname "$(find "$ROOT" -maxdepth 4 -name api_a2.py | head -1)")
export A6_URL=${A6_URL:-http://127.0.0.1:8600} A2_URL=${A2_URL:-http://127.0.0.1:8601}
if [ ! -f "$ROOT/frontend/dist/index.html" ]; then (cd "$ROOT/frontend" && npm install && npm run build); fi
"$A6/lancer_a6.sh" & "$A2/lancer_a2.sh" &
echo "→ http://localhost:8600  (Ctrl+C pour tout arrêter)"
wait
