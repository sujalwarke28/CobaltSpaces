#!/usr/bin/env bash
# Run the React + FastAPI stack in development.
#
#   ./scripts/dev.sh
#
# FastAPI on :8000 (API + reload), Vite on :5173 (HMR, proxies /api to :8000).
# Open http://localhost:5173
#
# For a single-port demo instead:  cd web && npm run build
# then  uvicorn api.main:app --port 8000  and open http://localhost:8000
set -euo pipefail
cd "$(dirname "$0")/.."

PY=.venv/bin/python
[ -x "$PY" ] || PY=python3

# --workers 1 is REQUIRED: conversation state (including the pending
# confirmation) lives in memory in one process. See api/sessions.py.
"$PY" -m uvicorn api.main:app --reload --port 8000 --workers 1 &
API=$!
trap 'kill $API 2>/dev/null || true' EXIT

cd web
[ -d node_modules ] || npm install
npm run dev
