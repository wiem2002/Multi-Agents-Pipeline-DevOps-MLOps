#!/usr/bin/env bash
cd "$(dirname "$0")"
pip install -q -r requirements_api.txt
[ -d ws50 ] || python simulate.py --workdir ws50 --seed 7 --rounds 10
echo "API sur http://127.0.0.1:8000/docs  (Ctrl+C pour arrêter)"
python -m uvicorn api:app --host 127.0.0.1 --port 8000
