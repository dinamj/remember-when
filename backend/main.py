"""The app's API. Run from the repo root:

    .venv/bin/uvicorn main:app --app-dir backend --port 8000

REMEMBER_WHEN_BACKEND=local keeps everything in SQLite and day folders; REMEMBER_WHEN_BACKEND=supabase uses Postgres, Storage and
logins (store.py). Without REMEMBER_WHEN_BACKEND: Supabase when SUPABASE_URL and DATABASE_URL are set
(the environment, else the repo's .env), else local. The backend in use is printed at startup.
"""
import os
from contextlib import asynccontextmanager

from fastapi import APIRouter, FastAPI

import days
import demo
import jobs
import store

VERSION = "0.1"


@asynccontextmanager
async def lifespan(_app: FastAPI):
    print(f"Backend: {store.describe()}", flush=True)
    store.init()
    jobs.recover()   # Supabase: only jobs without a heartbeat for a while (another instance may run the others)
    yield


app = FastAPI(title="Remember When API", version=VERSION, lifespan=lifespan)
api = APIRouter(prefix="/api")


@api.get("/health")
def health():
    try:
        with store.repo() as r:
            r.ping()
        db = "ok"
    except Exception as exc:  # report, don't crash: the badge shows it
        db = f"error: {exc}"
    return {"ok": True, "version": VERSION, "db": db}


@api.get("/config")
def config():
    """What the web app needs before its first call (public, no login): which backend runs and, for Supabase, where
    to sign in. Only the project URL and the publishable key, which are meant for browsers; never the secret key."""
    if not store.supabase():
        return {"backend": "local"}
    return {"backend": "supabase", "supabaseUrl": os.environ.get("SUPABASE_URL", "").rstrip("/") or None,
            "publishableKey": os.environ.get("SUPABASE_PUBLISHABLE_KEY") or None}


api.include_router(days.router)
api.include_router(jobs.router)
api.include_router(demo.router)
app.include_router(api)
