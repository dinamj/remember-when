"""Building a day: the cost estimate, the build job (a background thread running the pipeline) and the episode.

The job runs the pipeline's own functions on the day folder: run_day.run (places ... venue), script.run (the day's genre,
Neon), awards.ceremony and export.export. Progress lives in the jobs row as JSON, so any browser can poll it.

Money: building is free when every Gemini result is cached in out/. The estimate counts what isn't, from the cache files
alone (no model call). A build whose estimate is $0.00 runs inside gemini.paid_calls_blocked(), so if the estimate is
ever wrong the build stops with an error instead of spending money. Only a build the host confirmed runs unblocked.
"""
import contextlib
import json
import secrets
import threading
import time
import traceback

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

import store
from days import GENRES, day_row, now
from pipeline_bridge import awards, export, gemini, photos, run_day, script, sortout

router = APIRouter()

# USD per unit, rough figures measured on the Berlin test day (CLAUDE.md, "Paid API calls"). The one place they live.
COST_DESCRIBE_PHOTO = 0.0025   # gemini-3.8-flash, one call per photo that goes on to the AI steps
COST_VENUE_PLACE = 0.11        # gemini-4-neon, one call per site (a revisit shares its first visit's site)
COST_SCRIPT = 0.045            # gemini-4-neon, one call per genre
COST_AWARDS = 0.04             # gemini-4-neon, one call per genre
SCRIPT_MODEL = "neon"

# The build's steps in order, with the labels the Build screen shows.
STEPS = [
    ("places", "Reading photos"),
    ("names", "Finding places"),
    ("route", "Tracing the route between them"),
    ("sortout", "Sorting out blurry photos and retakes"),
    ("faces", "Matching faces to selfies"),
    ("describe", "Understanding what happened"),
    ("venue", "Rebuilding the places in 3D"),
    ("script", "Writing the narrator script"),
    ("awards", "Picking the awards"),
    ("export", "Putting the episode together"),
]
LABELS = dict(STEPS)

# One build at a time in this process: the paid-call guard is process-wide, so a free build running next to a paid one
# would block the paid one halfway. A second build waits as "queued".
_run_lock = threading.Lock()
_start_lock = threading.Lock()


# ------------------------------------------------------------------ estimate
def estimate(day_id: str, genre: str) -> dict:
    """What a build would cost, from the cache files on disk. No model call, no network.

    Cache rules (read from the pipeline):
    - describe: out/describe/<photo id>.json per photo with analyze=True (not blurry, best of its burst). Photo ids are
      p01, p02, ... by time order, so sort out (blur, bursts) runs here too, on the photos themselves.
    - venue: out/venue-<site>.json per site (places from photos.group_places; revisits share a site).
    - script: out/script/<genre>.neon.json. awards: out/awards/<genre>.json.
    - None of these caches check their input: a cached file is reused even if the photos changed since.
    - places, names, route, sort out, faces and export make no paid calls (names and route use free OSM lookups,
      cached in out/places-osm.json and out/route.json).
    """
    folder = store.day_dir(day_id)
    out = folder / "out"
    pics = photos.load_day(folder) if (folder / "photos").is_dir() else []
    if not pics:
        raise HTTPException(422, "This day has no photos yet. Add some before building.")
    places = photos.group_places(pics)
    sortout.sort_out(pics, folder)
    ids = [f"p{i + 1:02d}" for i in range(len(pics))]
    analyze = [i for i, p in zip(ids, pics) if p["analyze"]]
    describe_todo = [i for i in analyze if not (out / "describe" / f"{i}.json").exists()]
    sites = list(dict.fromkeys(pl["site"] for pl in places))
    venue_todo = [s for s in sites if not (out / f"venue-{s}.json").exists()]
    script_cached = (out / "script" / f"{genre}.{SCRIPT_MODEL}.json").exists()
    awards_cached = (out / "awards" / f"{genre}.json").exists()

    steps = []
    for key, label in STEPS:
        calls, unit = 0, 0.0
        if key == "describe":
            calls, unit = len(describe_todo), COST_DESCRIBE_PHOTO
        elif key == "venue":
            calls, unit = len(venue_todo), COST_VENUE_PLACE
        elif key == "script":
            calls, unit = (0 if script_cached else 1), COST_SCRIPT
        elif key == "awards":
            calls, unit = (0 if awards_cached else 1), COST_AWARDS
        paid_step = key in ("describe", "venue", "script", "awards")
        steps.append({"key": key, "label": label, "paid": paid_step, "cached": calls == 0, "calls": calls,
                      "cost": round(calls * unit, 4)})
    warnings = []
    day_json = out / "day.json"
    if day_json.exists():
        try:
            before = {p["id"]: p["file"] for p in json.loads(day_json.read_text())["photos"]}
        except (ValueError, KeyError):
            before = None
        now_ids = {i: p["file"] for i, p in zip(ids, pics)}
        if before is not None and before != now_ids:
            warnings.append("The photos changed since the last build. Cached results are matched by position, not by "
                            "photo, so some may belong to other photos.")
    total = round(sum(s["cost"] for s in steps), 4)
    return {"genre": genre, "photos": len(pics), "places": len(places), "steps": steps, "total": total,
            "paid": total > 0, "warnings": warnings}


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
                run_day.run(folder, on_step=on_step)
                bad = [s for s in progress["steps"] if s["status"] == "error"]
                if bad:
                    raise RuntimeError(f"{bad[0]['label']} failed: {bad[0]['detail']}")

                results = script.run(folder, [genre], SCRIPT_MODEL, on_step=on_step)
                if (genre, SCRIPT_MODEL) not in results:
                    raise RuntimeError(by_key["script"]["detail"] or "The narrator script failed.")

                cached = (folder / "out" / "awards" / f"{genre}.json").exists()
                on_step("awards", "running", {"detail": "cached" if cached else "1 call"})
                aw = awards.ceremony(folder, genre)
                on_step("awards", "done", {"detail": f"{len(aw['awards'])} awards" + (" · cached" if cached else ""),
                                           "cost": 0.0 if cached else aw["meta"]["cost"]})

                on_step("export", "running", {})
                _, ep = export.export(folder, genre)
                secs = ep["day"]["narration_seconds"]
                stops = sum(len(p["chapter"]["stops"]) for p in ep["places"])
                on_step("export", "done", {"detail": f"{len(ep['places'])} places · {stops} stops · {secs // 60} min {secs % 60} s"})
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
            if isinstance(exc, gemini.PaidCallBlocked):
                msg = f"Stopped before a paid call: {msg}. Nothing was spent; get a new estimate and confirm a paid build."
            save(job_id, progress, status="error", error=msg)


# ------------------------------------------------------------------ routes
class BuildIn(BaseModel):
    confirm_paid: bool = False


def day_genre(day_id: str, genre: str | None = None) -> str:
    conn = store.connect()
    try:
        d = day_row(conn, day_id)
    finally:
        conn.close()
    g = genre or d["genre"]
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
def episode(day_id: str, genre: str | None = None):
    """The episode file (pipeline/export.py) with a url on every photo, served from the
    day folder. The file has no thumbnails (export.add_thumbs only feeds the --app-js file), so the url is the
    full photo."""
    g = day_genre(day_id, genre)
    f = store.day_dir(day_id) / "out" / f"episode-{g}.json"
    if not f.is_file():
        raise HTTPException(404, f"No {GENRES[g][0].lower()} episode yet. Build the day first.")
    ep = json.loads(f.read_text())
    for p in ep.get("photos", []):
        p["url"] = f"/api/days/{day_id}/files/{p['file']}"
    return ep

