#!/usr/bin/env bash
# Démarre la plateforme intégrée sur un seul poste : API A6 (8600) + API A2 (8601) + API A7 (8602) + API A1 (8603) + frontend.
set -e
ROOT="$(cd "$(dirname "$0")" && pwd)"
A6=$(dirname "$(find "$ROOT" -maxdepth 5 -name api_a6.py | head -1)")
A2=$(dirname "$(find "$ROOT" -maxdepth 5 -name api_a2.py | head -1)")
A7=$(dirname "$(find "$ROOT" -maxdepth 5 -name api_a7.py | head -1)")
A1=$(dirname "$(find "$ROOT" -maxdepth 5 -name api_a1.py | head -1)")
export A6_URL=${A6_URL:-http://127.0.0.1:8600} A2_URL=${A2_URL:-http://127.0.0.1:8601} A7_URL=${A7_URL:-http://127.0.0.1:8602} A1_URL=${A1_URL:-http://127.0.0.1:8603}
if [ ! -f "$ROOT/frontend/dist/index.html" ]; then (cd "$ROOT/frontend" && npm install && npm run build); fi
"$A6/lancer_a6.sh" & "$A2/lancer_a2.sh" &
if [ -n "$A7" ] && [ -f "$A7/lancer_a7.sh" ]; then "$A7/lancer_a7.sh" & fi
if [ -n "$A1" ] && [ -f "$A1/lancer_a1.sh" ]; then "$A1/lancer_a1.sh" & fi
echo "→ http://localhost:8600  (Ctrl+C pour tout arrêter)"
wait
