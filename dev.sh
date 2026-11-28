#!/usr/bin/env bash
# Starts the app: API (uvicorn, port 8000) and web (Vite, port 5173) together. Ctrl+C stops both.
#   ./dev.sh             local mode: SQLite and day folders, no logins, only this computer (localhost)
#   ./dev.sh --supabase  the API on the LOCAL Supabase stack (Postgres, Storage, anonymous logins), with the settings
#                        from .env.supabase-local; starts the stack first if it isn't running (needs Docker Desktop)
#   ./dev.sh --lan       also phones on the same Wi-Fi: Vite listens on all interfaces and prints the address for phones.
#                        In local mode anyone on that network can then open every day on this computer (no accounts).
#                        The API stays on 127.0.0.1; phones reach it through Vite's /api proxy.
#                        With --supabase on the local stack, photos don't load on phones: their signed URLs point at
#                        127.0.0.1 (the local stack). Fine once the app runs on the hosted project.
# --supabase and --lan can be combined, in any order.
cd "$(dirname "$0")" || exit 1
unset LAN
SUPA=
for arg in "$@"; do
  case "$arg" in
    --lan) export LAN=1 ;;
    --supabase) SUPA=1 ;;
    *) echo "usage: ./dev.sh [--supabase] [--lan]" >&2; exit 2 ;;
  esac
done

if [ -n "$SUPA" ]; then
  SUPABASE_CLI=(npx --yes supabase@3.1.0)
  if [ ! -f .env.supabase-local ]; then
    cat >&2 <<'EOF'
.env.supabase-local is missing. Start the local stack and write its settings:
  npx --yes supabase@3.1.0 start
  npx --yes supabase@3.1.0 status    # API_URL, DB_URL, PUBLISHABLE_KEY, SECRET_KEY
EOF
    exit 1
  fi
  if ! "${SUPABASE_CLI[@]}" status >/dev/null 2>&1; then
    echo "Starting the local Supabase stack (Docker Desktop must be running)…"
    "${SUPABASE_CLI[@]}" start >/dev/null || { echo "Couldn't start it. Run: npx --yes supabase@3.1.0 start" >&2; exit 1; }
  fi
  set -a
  # shellcheck disable=SC1091
  . ./.env.supabase-local
  set +a
  export RELIVE_BACKEND=supabase
  case "$SUPABASE_URL$DATABASE_URL" in
    *127.0.0.1*|*localhost*) ;;
    *) echo "warning: .env.supabase-local doesn't point at this machine" >&2 ;;
  esac
  echo "API on Supabase: $SUPABASE_URL"
fi

trap 'trap - INT TERM EXIT; kill 0' INT TERM EXIT
.venv/bin/uvicorn main:app --app-dir backend --host 127.0.0.1 --port 8000 --reload --reload-dir backend &
npm --prefix frontend run dev &
wait
