#!/usr/bin/env bash
# Starts the app: API (uvicorn, port 8000) and web (Vite, port 5173) together. Ctrl+C stops both.
#   ./dev.sh                   the default backend: Supabase when SUPABASE_URL and DATABASE_URL are set (in the
#                              environment, else in .env: the hosted project `lore`), otherwise local mode
#   ./dev.sh --local           local mode: SQLite and day folders in backend/data, no logins
#   ./dev.sh --supabase-local  the LOCAL Supabase stack (Postgres, Storage, Auth without Google), with the settings from
#                              .env.supabase-local; starts the stack first if it isn't running (needs Docker Desktop)
#   ./dev.sh --lan             also phones on the same Wi-Fi: Vite listens on all interfaces and prints the address for
#                              phones. In local mode anyone on that network can then open every day on this computer
#                              (no accounts). The API stays on 127.0.0.1; phones reach it through Vite's /api proxy.
#                              With --supabase-local, photos don't load on phones: their signed URLs point at 127.0.0.1
#                              (the local stack). Fine on `lore`.
# --lan combines with any of them, in any order. The backend in use is printed before the servers start.
# (--supabase was the local stack until step 5; it is now --supabase-local, so it can't be mistaken for `lore`.)
cd "$(dirname "$0")" || exit 1
unset LAN
MODE=
usage() { echo "usage: ./dev.sh [--local | --supabase-local] [--lan]" >&2; exit 2; }
for arg in "$@"; do
  case "$arg" in
    --lan) export LAN=1 ;;
    --local|--supabase-local) [ -z "$MODE" ] || usage; MODE=$arg ;;
    --supabase)
      echo "--supabase is now --supabase-local (the local stack). Plain ./dev.sh uses Supabase (lore) when .env has its settings." >&2
      exit 2 ;;
    *) usage ;;
  esac
done

if [ "$MODE" = --local ]; then
  export REMEMBER_WHEN_BACKEND=local
elif [ "$MODE" = --supabase-local ]; then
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
  export REMEMBER_WHEN_BACKEND=supabase
  case "$SUPABASE_URL" in *127.0.0.1*|*localhost*) ;; *) echo ".env.supabase-local's SUPABASE_URL isn't on this machine" >&2; exit 1 ;; esac
  case "$DATABASE_URL" in *127.0.0.1*|*localhost*) ;; *) echo ".env.supabase-local's DATABASE_URL isn't on this machine" >&2; exit 1 ;; esac
fi

# the mode and host only (store.describe), never a key; the same settings rule as the API (store.load_env_file)
.venv/bin/python -c 'import sys; sys.path.insert(0, "backend"); import store; print("Backend:", store.describe())' || exit 1

trap 'trap - INT TERM EXIT; kill 0' INT TERM EXIT
.venv/bin/uvicorn main:app --app-dir backend --host 127.0.0.1 --port 8000 --reload --reload-dir backend &
npm --prefix frontend run dev &
wait
