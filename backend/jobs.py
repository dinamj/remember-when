"""Building a day: the cost estimate, the build job (a background thread running the pipeline) and the episode.

The job runs services.build.build on the day folder, the same sequence as `cli.py build`: run_day.run (places ... venue),
script.run (the day's genre, Neon), awards.ceremony and export.export. The estimate is services.build.estimate. Progress
lives in the jobs row as JSON, so any browser can poll it.

A day has one genre: the build and the episode are always the day's genre.

Money: building is free when every Gemini result and Gradium clip is cached in out/. The estimate counts what isn't, from
the cache files alone (no model call): dollars for Gemini, credits for Gradium. A build whose estimate has neither runs
inside gemini.paid_calls_blocked() (which blocks Gradium too), so if the estimate is ever wrong the build stops with an
error instead of spending money. A paid build needs confirm_paid (the app's Build
button sends it; the UI never shows prices), so no other caller spends by accident. Every build start prints its
estimate to the server log, the only place the app's costs show.

Supabase backend (store.py): only the host may ask for an estimate or build. Both download
the day into a temporary folder first (dayfolder.Workdir: photos, selfies, people.json from the rows, out/ from the
builds bucket), so the estimate and the paid-call guard work exactly as on a local day folder. The build job then
uploads the out/ files the build added or changed (also after a failed build: results already paid for stay cached)
and deletes the folder. The episode and map come from the builds bucket, with signed URLs for the photos.

Interrupted jobs: a job that is queued or running when its server stops would block the day for good (at most one
active job per day). Local backend: one server, so recover() at startup marks them as errors. Supabase backend:
several API instances may share the database, so a job counts as interrupted only when its updated_at is older than
STALE_SECONDS. A running instance bumps updated_at every HEARTBEAT_SECONDS while its job waits or runs (progress saves
bump it too), so only a job whose instance is gone gets that old. Checked at startup and whenever a day's build is
started or polled.

Paid builds per login: since the Google sign-in is public, every login gets at most
PAID_BUILDS_PER_USER paid builds (the paid_builds table, Supabase backend only; the local backend has no logins). Only a
build whose estimate is paid counts, and it counts when it starts, in the transaction that inserts the job, so a 4th
can't start (429 with a message for the Build screen). A free build (all cached) never counts and always runs. A paid
build that fails having spent nothing (no step reported dollars or credits) gives its build back; an interrupted one
doesn't (we can't tell what it spent). A login marked unlimited (set by hand) isn't capped.
"""
import contextlib
import json
import secrets
import threading
import time
import traceback

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel

import files as storage
import store
from auth import Caller, caller
from dayfolder import Workdir
from days import GENRES, episode_genre, only_host, open_day
from services import build, gemini, voice
from services.build import STEPS

router = APIRouter()

# One build at a time in this process: the paid-call guard is process-wide, so a free build running next to a paid one
# would block the paid one halfway. A second build waits as "queued".
_run_lock = threading.Lock()
_start_lock = threading.Lock()

# Supabase backend: 30 s heartbeats, and 5 minutes without one counts as interrupted. Ten missed heartbeats in a row
# (a database blip, a slow link to the hosted project) don't fail a live build; a crashed instance's job frees its day
# within 5 minutes. Much shorter would risk failing a live build; much longer leaves the Build screen stuck.
HEARTBEAT_SECONDS = 30
STALE_SECONDS = 300

PAID_BUILDS_PER_USER = 3


# ------------------------------------------------------------------ estimate
def estimate(folder, genre: str) -> dict:
    """What a build would cost, from the cache files in the day folder (services.build.estimate). No model call, no
    network."""
    try:
        est = build.estimate(folder, [genre])
    except build.NoPhotos as exc:
        raise HTTPException(422, str(exc))
    return {"genre": genre, **est}


def log_estimate(day_id: str, job_id: str, est: dict) -> None:
    """The estimate in the server log (the terminal running uvicorn), as the CLI prints it."""
    cost = (f"about ${est['total']:.2f} + {est.get('credits', 0):,} Gradium credits (paid calls allowed)" if est["paid"]
            else "$0.00 and 0 credits, all cached (paid calls blocked)")
    lines = [f"[build {day_id}] job {job_id}, {est['genre']}: {est['photos']} photos, {est['places']} places, {cost}"]
    for s in est["steps"]:
        if not s["cached"]:
            price = f"{s['credits']:,} credits" if s["key"] == "voice" else f"${s['cost']:.4f}" + (
                f" ({s['credits']} Tavily credits)" if s["key"] == "facts" and s["credits"] else "")
            lines.append(f"  {s['label']:<40} {s['calls']:>3} {'calls' if s['paid'] else 'requests'}  {price}")
    lines += [f"  warning: {w}" for w in est.get("warnings", [])]
    print("\n".join(lines), flush=True)


# ------------------------------------------------------------------ paid builds per login
def capped(who: Caller) -> bool:
    """Whether this caller's paid builds are counted: a login on the Supabase backend."""
    return store.supabase() and who.user_id is not None


def builds_left(r, who: Caller) -> int | None:
    """How many paid builds this caller may still start; None when not capped (local backend, unlimited login)."""
    if not capped(who):
        return None
    pb = r.paid_builds(who.user_id)
    return None if pb["unlimited"] else max(PAID_BUILDS_PER_USER - pb["used"], 0)


def limit_reached() -> HTTPException:
    return HTTPException(429, {"code": "build_limit", "build_limit": PAID_BUILDS_PER_USER, "builds_left": 0,
                               "message": f"You've used all {PAID_BUILDS_PER_USER} builds this account gets. Days you "
                                          "already built still play, and building again with nothing new still works."})


def spent_nothing(progress: dict) -> bool:
    return not progress.get("cost_so_far") and not any(s.get("credits") for s in progress["steps"])


# ------------------------------------------------------------------ jobs in the database
def new_progress(genre: str, blocked: bool) -> dict:
    return {"genre": genre, "paid": not blocked, "cost_so_far": 0.0,
            "steps": [{"key": k, "label": label, "status": "pending", "detail": "", "cost": 0.0} for k, label in STEPS]}


def job_out(row: dict) -> dict:
    progress = row["progress"]
    return {"id": row["id"], "day_id": row["day_id"], "status": row["status"], "error": row["error"],
            "genre": progress.get("genre"), "paid": progress.get("paid", False), "steps": progress.get("steps", []),
            "cost_so_far": progress.get("cost_so_far", 0.0), "seconds": progress.get("seconds"),
            "created_at": row["created_at"], "updated_at": row["updated_at"]}


def save(job_id: str, progress: dict, status: str | None = None, error: str | None = None) -> None:
    progress["cost_so_far"] = round(sum(s.get("cost") or 0 for s in progress["steps"]), 4)
    with store.repo() as r, r.tx():
        r.update_job(job_id, progress, status=status, error=error)


def recover(day_id: str | None = None) -> None:
    """Mark jobs that will never finish as errors ("interrupted"). Local backend, at startup: every queued or running
    job (one server, and it just started). Supabase backend: only jobs without a heartbeat for STALE_SECONDS, of one
    day or all; jobs other instances are running stay as they are."""
    supa = store.supabase()
    with store.repo() as r, r.tx():
        for job in (r.stale_jobs(STALE_SECONDS, day_id) if supa else r.active_jobs()):
            progress = job["progress"]
            for s in progress.get("steps", []):
                if s["status"] == "running":
                    s["status"] = "error"
            r.update_job(job["id"], progress, status="error", error="interrupted")


@contextlib.contextmanager
def heartbeat(job_id: str):
    """Supabase backend: bump the job's updated_at every HEARTBEAT_SECONDS while the block runs (see recover)."""
    if not store.supabase():
        yield
        return
    stop = threading.Event()

    def beat():
        while not stop.wait(HEARTBEAT_SECONDS):
            try:
                with store.repo() as r:
                    r.touch_job(job_id)
            except Exception as exc:   # a missed beat is fine; STALE_SECONDS allows for several
                print(f"[build] heartbeat of job {job_id} failed: {exc}", flush=True)

    t = threading.Thread(target=beat, name=f"heartbeat-{job_id}", daemon=True)
    t.start()
    try:
        yield
    finally:
        stop.set()


# ------------------------------------------------------------------ the job
def run_job(job_id: str, day_id: str, genre: str, blocked: bool, work: Workdir | None = None,
            paid_by: str | None = None) -> None:
    """The build, in a background thread. blocked: run inside gemini.paid_calls_blocked() (a free build). work: the
    day's folder (dayfolder.Workdir), which this job then owns and closes; by default it is opened here (Supabase: the
    download). paid_by: the login this paid build was counted for; it gets the build back if the build fails having
    spent nothing."""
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
        if info.get("credits"):
            s["credits"] = info["credits"]
        if status == "done" and info.get("failed"):
            s["status"] = "error"
            s["detail"] = f"{s['detail']}: {info['failed'][0]}"
        save(job_id, progress)

    try:
        with heartbeat(job_id), _run_lock:
            t0 = time.time()
            save(job_id, progress, status="running")
            error = None
            try:
                if work is None:
                    work = Workdir(day_id)
                with gemini.paid_calls_blocked() if blocked else contextlib.nullcontext():
                    build.build(work.path, genre, on_step=on_step)
            except Exception as exc:  # report it on the Build screen; the traceback goes to the server log
                traceback.print_exc()
                error = str(exc) or type(exc).__name__
                if isinstance(exc, gemini.PaidCallBlocked):   # the estimate said all cached, but a step wanted a model call
                    print(f"[build {day_id}] stopped before a paid call: {error}. Nothing was spent.", flush=True)
                    error = f"Stopped before an unexpected model call: {error}. Try again."
            try:
                # Supabase: upload what the build changed in out/, after a failure too (results already paid for)
                saved = work.save() if work is not None else None
                if saved and (saved["uploaded"] or saved["deleted"]):
                    print(f"[build {day_id}] job {job_id}: uploaded {len(saved['uploaded'])} out/ files, "
                          f"deleted {len(saved['deleted'])}", flush=True)
            except Exception as exc:
                traceback.print_exc()
                error = error or f"Couldn't save the build's results: {exc}"
            for s in progress["steps"]:
                if error is None and s["status"] == "pending":
                    s["status"] = "skipped"
                if error is not None and s["status"] == "running":
                    s["status"] = "error"
            progress["seconds"] = round(time.time() - t0, 1)
            save(job_id, progress, status="error" if error else "done", error=error)
            if error is None:   # the episode is told in this genre now (days.episode_genre)
                try:
                    with store.repo() as r, r.tx():
                        r.update_day(day_id, episode_genre=genre)
                except Exception:   # the day was deleted meanwhile: nothing to mark
                    traceback.print_exc()
            if error and paid_by and spent_nothing(progress):
                try:
                    with store.repo() as r, r.tx():
                        r.give_back_paid_build(paid_by)
                    print(f"[build {day_id}] job {job_id} failed before spending anything: its build doesn't count",
                          flush=True)
                except Exception:
                    traceback.print_exc()
    finally:
        if work is not None:
            work.close()


# ------------------------------------------------------------------ routes
class BuildIn(BaseModel):
    confirm_paid: bool = False


def checked_genre(day: dict) -> str:
    """The day's genre: the only one the app builds and plays."""
    g = day["genre"]
    if g not in GENRES:
        raise HTTPException(422, f"Unknown narrator style {g!r}. Pick one of: {', '.join(GENRES)}.")
    return g


def host_day(day_id: str, who: Caller, what: str) -> dict:
    """The day, for the host only (403 for other members, 404 for anyone else)."""
    with store.repo() as r:
        acc = open_day(r, day_id, who)
    only_host(acc, what)
    return acc.day


@router.post("/days/{day_id}/build/estimate")
def build_estimate(day_id: str, who: Caller = Depends(caller)):
    day = host_day(day_id, who, "build the day")
    with Workdir(day_id) as work:   # Supabase: a download of the day, deleted afterwards
        est = estimate(work.path, checked_genre(day))
    with store.repo() as r:
        left = builds_left(r, who)
    # builds_left: paid builds this login may still start (None: no cap); a free build (paid false) doesn't use one
    return {**est, "build_limit": PAID_BUILDS_PER_USER, "builds_left": left}


def refuse_if_building(r, day_id: str) -> None:
    last = r.latest_job(day_id)
    if last is not None and last["status"] in ("queued", "running"):
        raise HTTPException(409, {"message": "This day is already being built.", "job": job_out(last)})


@router.post("/days/{day_id}/build", status_code=202)
def start_build(day_id: str, body: BuildIn | None = None, who: Caller = Depends(caller)):
    body = body or BuildIn()
    day = host_day(day_id, who, "build the day")
    genre = checked_genre(day)
    if store.supabase():
        recover(day_id)   # a job whose instance is gone doesn't block the day
        with store.repo() as r:
            refuse_if_building(r, day_id)   # before the download
    work = Workdir(day_id)   # Supabase: download the day; the job owns the folder from here on
    try:
        with _start_lock, store.repo() as r:
            refuse_if_building(r, day_id)
            est = estimate(work.path, genre)
            counted = est["paid"] and capped(who)
            if counted and builds_left(r, who) == 0:
                raise limit_reached()
            if est["paid"] and not body.confirm_paid:
                raise HTTPException(409, {"message": f"This build makes paid calls (about ${est['total']:.2f} and "
                                                     f"{est.get('credits', 0):,} Gradium credits). Confirm to build.",
                                          "estimate": est})
            job_id = secrets.token_hex(6)
            blocked = not est["paid"]
            try:
                with r.tx():
                    # counted in the job's transaction: if the insert fails, the build isn't taken
                    if counted and r.take_paid_build(who.user_id, PAID_BUILDS_PER_USER) is None:
                        raise limit_reached()   # another start took the last one a moment ago
                    r.insert_job(job_id, day_id, new_progress(genre, blocked))
            except store.Conflict:   # Postgres: another instance started a build of this day at the same moment
                refuse_if_building(r, day_id)
                raise HTTPException(409, {"message": "This day is already being built."})
            log_estimate(day_id, job_id, est)
            row = r.job(job_id)
        threading.Thread(target=run_job, args=(job_id, day_id, genre, blocked, work, who.user_id if counted else None),
                         name=f"build-{day_id}", daemon=True).start()
    except BaseException:
        work.close()
        raise
    return job_out(row)


@router.get("/days/{day_id}/build")
def build_progress(day_id: str, who: Caller = Depends(caller)):
    with store.repo() as r:
        open_day(r, day_id, who)
    if store.supabase():
        recover(day_id)   # so the Build screen shows a job whose instance is gone as interrupted
    with store.repo() as r:
        row = r.latest_job(day_id)
    return None if row is None else job_out(row)   # null, not 404: the build screen polls this before the first build


@router.get("/days/{day_id}/episode")
def episode(day_id: str, who: Caller = Depends(caller)):
    """The day's episode (out/episode-<genre>.json in the last build's genre, days.episode_genre: the host may have
    picked another narrator since; services/export.py) with
    a url on every photo. Other genres' files in out/ (CLI comparisons) aren't served. Local backend: the file route,
    and the file has no thumbnails (export.add_thumbs only feeds the --app-js file), so the url is the full photo
    and the player asks for ?w= copies. Supabase backend: signed URLs, plus a signed thumb (the 640 px copy made on
    upload, or the full photo when there is none), which the player prefers for its small pictures.

    Someone removed from the day after the build (days.remove_person): their photos are deleted, so they leave the
    episode at once (no broken pictures), until a rebuild writes a new one. So does any photo whose file is gone. Their
    figure and the narration about them stay until then.

    Voiced lines (services/voice.py) get an audio_url next to their audio path: signed (Supabase) or the file route."""
    with store.repo() as r:
        g = checked_genre({"genre": episode_genre(r, open_day(r, day_id, who).day)})
        people = {p["id"] for p in r.people(day_id)}
    fs = storage.files()
    raw = fs.read(day_id, f"out/episode-{g}.json")
    if raw is None:
        raise HTTPException(404, f"No {GENRES[g][0].lower()} episode yet. Build the day first.")
    ep = json.loads(raw)
    photos = [p for p in ep.get("photos", []) if p.get("file") and storage.safe_rel(p["file"]) and p.get("by") in people]
    if store.supabase():
        urls = fs.urls(day_id, [p["file"] for p in photos] + [storage.thumb_rel(p["file"]) for p in photos])
        photos = [p for p in photos if urls[p["file"]]]   # None: no such file
        for p in photos:
            p["url"] = urls[p["file"]]
            p["thumb"] = urls[storage.thumb_rel(p["file"])] or p["url"]
    else:
        photos = [p for p in photos if (store.day_dir(day_id) / p["file"]).is_file()]
        for p in photos:
            p["url"] = f"/api/days/{day_id}/files/{p['file']}"
    keep_photos(ep, photos)
    lines = [x for x in voice.spoken(ep) if x.get("audio") and storage.safe_rel(x["audio"])]
    if store.supabase():
        urls = fs.urls(day_id, list(dict.fromkeys(x["audio"] for x in lines)))
        for x in lines:
            if urls.get(x["audio"]):
                x["audio_url"] = urls[x["audio"]]
    else:
        for x in lines:
            x["audio_url"] = f"/api/days/{day_id}/files/{x['audio']}"
    return ep


def keep_photos(ep: dict, photos: list[dict]) -> None:
    """The episode with only these of its photos: off the poles too (a pole left empty goes), and an award whose proof
    photo is gone shows without one. Stops keep their line; the player plays a stop's line with its photo."""
    ep["photos"] = photos
    keep = {p["id"] for p in photos}
    for pl in ep.get("places", []):
        poles = [{**po, "photos": [i for i in po.get("photos", []) if i in keep]} for po in pl.get("poles", [])]
        pl["poles"] = [po for po in poles if po["photos"]]
    for a in (ep.get("awards") or {}).get("items", []):
        if a.get("photo") and a["photo"] not in keep:
            a["photo"] = None


@router.get("/days/{day_id}/map")
def day_map(day_id: str, who: Caller = Depends(caller)):
    """The day's map (services/basemap.py: OpenStreetMap areas, roads, detail around the places), made by the build.
    404 until a build made it; the player then shows plain ground."""
    with store.repo() as r:
        open_day(r, day_id, who)   # 404 for an unknown day
    # no-cache: the browser asks again each time (cheap with the ETag), so a rebuilt map shows at once; without it the
    # browser may reuse an old map for a while (heuristic caching from Last-Modified)
    headers = {"Cache-Control": "no-cache"}
    if store.supabase():
        raw = storage.files().read(day_id, "out/map.json")
        if raw is None:
            raise HTTPException(404, "No map yet. Build the day first.")
        return Response(raw, media_type="application/json", headers=headers)
    f = store.day_dir(day_id) / "out" / "map.json"
    if not f.is_file():
        raise HTTPException(404, "No map yet. Build the day first.")
    return FileResponse(f, media_type="application/json", headers=headers)
