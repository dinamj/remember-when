#!/usr/bin/env bash
# Starts the app: API (uvicorn, port 8000) and web (Vite, port 5173) together. Ctrl+C stops both.
#   ./dev.sh         only this computer (localhost)
#   ./dev.sh --lan   also phones on the same Wi-Fi: Vite listens on all interfaces and prints the address for phones.
#                    Anyone on that network can then open every day on this computer (no accounts).
#                    The API stays on 127.0.0.1; phones reach it through Vite's /api proxy.
cd "$(dirname "$0")" || exit 1
case "${1:-}" in
  "") unset LAN ;;
  --lan) export LAN=1 ;;
  *) echo "usage: ./dev.sh [--lan]" >&2; exit 2 ;;
esac
trap 'trap - INT TERM EXIT; kill 0' INT TERM EXIT
.venv/bin/uvicorn main:app --app-dir backend --host 127.0.0.1 --port 8000 --reload --reload-dir backend &
npm --prefix frontend run dev &
wait
