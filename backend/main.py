"""The app's API. Run from the repo root:

    .venv/bin/uvicorn main:app --app-dir backend --port 8000

RELIVE_BACKEND=local (the default) keeps everything in SQLite and day folders; RELIVE_BACKEND=supabase uses Postgres,
Storage and logins (store.py).
"""
from contextlib import asynccontextmanager

from fastapi import APIRouter, FastAPI

import days
import jobs
import store

VERSION = "0.1"


@asynccontextmanager
async def lifespan(_app: FastAPI):
    store.init()
    if not store.supabase():   # Supabase: builds come in step 3, and with them recovering their jobs
        jobs.recover()
    yield


app = FastAPI(title="Lore API", version=VERSION, lifespan=lifespan)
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


api.include_router(days.router)
api.include_router(jobs.router)
app.include_router(api)
