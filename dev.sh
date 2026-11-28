#!/usr/bin/env bash
# Starts the app: API (uvicorn, port 8000) and web (Vite, port 5173) together. Ctrl+C stops both.
#   ./dev.sh
cd "$(dirname "$0")" || exit 1
trap 'trap - INT TERM EXIT; kill 0' INT TERM EXIT
.venv/bin/uvicorn main:app --app-dir backend --port 8000 --reload --reload-dir backend &
npm --prefix frontend run dev &
wait
