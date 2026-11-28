"""Building a day: the cost estimate, the build job (a background thread running the pipeline) and the episode.

The job runs services.build.build on the day folder, the same sequence as `cli.py build`: run_day.run (places ... venue),
script.run (the day's genre, Neon), awards.ceremony and export.export. The estimate is services.build.estimate. Progress
lives in the jobs row as JSON, so any browser can poll it.

A day has one genre: the build and the episode are always the day's genre.

Money: building is free when every Gemini result is cached in out/. The estimate counts what isn't, from the cache files
alone (no model call). A build whose estimate is $0.00 runs inside gemini.paid_calls_blocked(), so if the estimate is
ever wrong the build stops with an error instead of spending money. A paid build needs confirm_paid (the app's Build
button sends it; the UI never shows prices), so no other caller spends by accident. Every build start prints its
estimate to the server log, the only place the app's costs show.
"""
import contextlib
import json
import secrets
import threading
import time
import traceback

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel

import store
from days import GENRES, day_row, now
from services import build, gemini
from services.build import STEPS

router = APIRouter()

# One build at a time in this process: the paid-call guard is process-wide, so a free build running next to a paid one
# would block the paid one halfway. A second build waits as "queued".
_run_lock = threading.Lock()
_start_lock = threading.Lock()


# ------------------------------------------------------------------ estimate
def estimate(day_id: str, genre: str) -> dict:
    """What a build would cost, from the cache files on disk (services.build.estimate). No model call, no network."""
    try:
        est = build.estimate(store.day_dir(day_id), [genre])
    except build.NoPhotos as exc:
        raise HTTPException(422, str(exc))
    return {"genre": genre, **est}


def log_estimate(day_id: str, job_id: str, est: dict) -> None:
    """The estimate in the server log (the terminal running uvicorn), as the CLI prints it."""
    lines = [f"[build {day_id}] job {job_id}, {est['genre']}: {est['photos']} photos, {est['places']} places, "
             f"{'about $' + format(est['total'], '.2f') + ' (paid calls allowed)' if est['total'] else '$0.00, all cached (paid calls blocked)'}"]
    for s in est["steps"]:
        if not s["cached"]:
            lines.append(f"  {s['label']:<40} {s['calls']:>3} {'calls' if s['paid'] else 'requests'}  ${s['cost']:.4f}")
    print("\n".join(lines), flush=True)


# ------------------------------------------------------------------ jobs in the database
def new_progress(genre: str, blocked: bool) -> dict:
    return {"genre": genre, "paid": not blocked, "cost_so_far": 0.0,
            "steps": [{"key": k, "label": label, "status": "pending", "detail": "", "cost": 0.0} for k, label in STEPS]}


def job_out(row) -> dict:
    progress = json.loads(row["progress"] or "{}")
    return {"id": row["id"], "day_id": row["day_id"], "status": row["status"], "error": row["error"],
            "genre": progress.get("genre"), "paid": progress.get("paid", False), "steps": progress.get("steps", []),
            "cost_so_far": progress.get("cost_so_far", 0.0), "seconds": progress.get("seconds"),
            "created_at": row["created_at"], "updated_at": row["updated_at"]}


def latest_job(conn, day_id: str):
    return conn.execute("SELECT * FROM jobs WHERE day_id = ? ORDER BY created_at DESC, rowid DESC LIMIT 1", (day_id,)).fetchone()


def save(job_id: str, progress: dict, status: str | None = None, error: str | None = None) -> None:
    progress["cost_so_far"] = round(sum(s.get("cost") or 0 for s in progress["steps"]), 4)
    conn = store.connect()
    try:
        with conn:
            sets, args = ["progress = ?", "updated_at = ?"], [json.dumps(progress), now()]
            if status:
                sets.append("status = ?"); args.append(status)
            if error is not None:
                sets.append("error = ?"); args.append(error)
            conn.execute(f"UPDATE jobs SET {', '.join(sets)} WHERE id = ?", (*args, job_id))
    finally:
        conn.close()


def recover() -> None:
    """On startup: a job that was queued or running when the server stopped will never finish."""
    conn = store.connect()
    try:
        rows = conn.execute("SELECT * FROM jobs WHERE status IN ('queued', 'running')").fetchall()
        with conn:
            for r in rows:
                progress = json.loads(r["progress"] or "{}")
                for s in progress.get("steps", []):
                    if s["status"] == "running":
                        s["status"] = "error"
                conn.execute("UPDATE jobs SET status = 'error', error = 'interrupted', progress = ?, updated_at = ? WHERE id = ?",
                             (json.dumps(progress), now(), r["id"]))
    finally:
        conn.close()


# ------------------------------------------------------------------ the job
def run_job(job_id: str, day_id: str, genre: str, blocked: bool) -> None:
    """The build, in a background thread. blocked: run inside gemini.paid_calls_blocked() (a free build)."""
    folder = store.day_dir(day_id)
    progress = new_progress(genre, blocked)
    by_key = {s["key"]: s for s in progress["steps"]}

    def on_step(key, status, info):
        s = by_key[key]
        if s["status"] == "error" and status == "done":   # script.run reports "done" after a genre failed: keep the error
            return
        s["status"] = {"running": "running", "done": "done", "error": "error"}.get(status, status)
        if info.get("detail"):
            s["detail"] = info["detail"]
        if info.get("cost") is not None:
            s["cost"] = round(info["cost"], 4)
        if status == "done" and info.get("failed"):
            s["status"] = "error"
            s["detail"] = f"{s['detail']}: {info['failed'][0]}"
        save(job_id, progress)

    with _run_lock:
        t0 = time.time()
        save(job_id, progress, status="running")
        try:
            with gemini.paid_calls_blocked() if blocked else contextlib.nullcontext():
                build.build(folder, genre, on_step=on_step)
            for s in progress["steps"]:
                if s["status"] == "pending":
                    s["status"] = "skipped"
            progress["seconds"] = round(time.time() - t0, 1)
            save(job_id, progress, status="done")
        except Exception as exc:  # report it on the Build screen; the traceback goes to the server log
            traceback.print_exc()
            for s in progress["steps"]:
                if s["status"] == "running":
                    s["status"] = "error"
            progress["seconds"] = round(time.time() - t0, 1)
            msg = str(exc) or type(exc).__name__
            if isinstance(exc, gemini.PaidCallBlocked):   # the estimate said all cached, but a step wanted a model call
                print(f"[build {day_id}] stopped before a paid call: {msg}. Nothing was spent.", flush=True)
                msg = f"Stopped before an unexpected model call: {msg}. Try again."
            save(job_id, progress, status="error", error=msg)


# ------------------------------------------------------------------ routes
class BuildIn(BaseModel):
    confirm_paid: bool = False


def day_genre(day_id: str) -> str:
    """The day's genre: the only one the app builds and plays."""
    conn = store.connect()
    try:
        g = day_row(conn, day_id)["genre"]
    finally:
        conn.close()
    if g not in GENRES:
        raise HTTPException(422, f"Unknown narrator style {g!r}. Pick one of: {', '.join(GENRES)}.")
    return g


@router.post("/days/{day_id}/build/estimate")
def build_estimate(day_id: str):
    return estimate(day_id, day_genre(day_id))


@router.post("/days/{day_id}/build", status_code=202)
def start_build(day_id: str, body: BuildIn | None = None):
    body = body or BuildIn()
    genre = day_genre(day_id)
    with _start_lock:
        conn = store.connect()
        try:
            last = latest_job(conn, day_id)
            if last is not None and last["status"] in ("queued", "running"):
                raise HTTPException(409, {"message": "This day is already being built.", "job": job_out(last)})
            est = estimate(day_id, genre)
            if est["total"] > 0 and not body.confirm_paid:
                raise HTTPException(409, {"message": f"This build calls Gemini and costs about ${est['total']:.2f}. "
                                                     "Confirm to build.", "estimate": est})
            job_id = secrets.token_hex(6)
            blocked = est["total"] == 0
            log_estimate(day_id, job_id, est)
            progress = new_progress(genre, blocked)
            with conn:
                conn.execute("INSERT INTO jobs (id, day_id, kind, status, progress, error, created_at, updated_at) "
                             "VALUES (?, ?, 'build', 'queued', ?, NULL, ?, ?)", (job_id, day_id, json.dumps(progress), now(), now()))
            row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
        finally:
            conn.close()
    threading.Thread(target=run_job, args=(job_id, day_id, genre, blocked), name=f"build-{day_id}", daemon=True).start()
    return job_out(row)


@router.get("/days/{day_id}/build")
def build_progress(day_id: str):
    conn = store.connect()
    try:
        day_row(conn, day_id)
        row = latest_job(conn, day_id)
    finally:
        conn.close()
    return None if row is None else job_out(row)   # null, not 404: the build screen polls this before the first build


@router.get("/days/{day_id}/episode")
def episode(day_id: str):
    """The day's episode (out/episode-<the day's genre>.json, services/export.py) with
    a url on every photo, served from the day folder. Other genres' files in out/ (CLI comparisons) aren't served. The
    file has no thumbnails (export.add_thumbs only feeds the --app-js file), so the url is the full photo."""
    g = day_genre(day_id)
    f = store.day_dir(day_id) / "out" / f"episode-{g}.json"
    if not f.is_file():
        raise HTTPException(404, f"No {GENRES[g][0].lower()} episode yet. Build the day first.")
    ep = json.loads(f.read_text())
    for p in ep.get("photos", []):
        p["url"] = f"/api/days/{day_id}/files/{p['file']}"
    return ep



@router.get("/days/{day_id}/map")
def day_map(day_id: str):
    """The day's map (services/basemap.py: OpenStreetMap areas, roads, detail around the places), made by the build.
    404 until a build made it; the player then shows plain ground."""
    conn = store.connect()
    try:
        day_row(conn, day_id)   # 404 for an unknown day
    finally:
        conn.close()
    f = store.day_dir(day_id) / "out" / "map.json"
    if not f.is_file():
        raise HTTPException(404, "No map yet. Build the day first.")
    # no-cache: the browser asks again each time (cheap with the ETag), so a rebuilt map shows at once; without it the
    # browser may reuse an old map for a while (heuristic caching from Last-Modified)
    return FileResponse(f, media_type="application/json", headers={"Cache-Control": "no-cache"})
