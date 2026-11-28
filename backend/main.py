"""The app's API. Run from the repo root:

    .venv/bin/uvicorn main:app --app-dir backend --port 8000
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
    jobs.recover()
    yield


app = FastAPI(title="Lore API", version=VERSION, lifespan=lifespan)
api = APIRouter(prefix="/api")


@api.get("/health")
def health():
    try:
        conn = store.connect()
        try:
            conn.execute("SELECT 1 FROM days LIMIT 1")
        finally:
            conn.close()
        db = "ok"
    except Exception as exc:  # report, don't crash: the badge shows it
        db = f"error: {exc}"
    return {"ok": True, "version": VERSION, "db": db}


api.include_router(days.router)
api.include_router(jobs.router)
app.include_router(api)
