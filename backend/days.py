"""Days, people and photos: the routes behind the Create, Join and Room screens.

Every day has a folder in the pipeline's layout (store.day_dir): photos/<person>/*.jpg, selfies/<person>.jpg,
people.json ({id: {name, pronouns, color}}) and later out/. The database mirrors it for quick lookups; people.json is
rewritten from the database after every change, so the pipeline can run on the folder unchanged.

With REMEMBER_WHEN_BACKEND=supabase (store.py) the rows live in Postgres and the files in Supabase Storage (files.py), every
route but palette and genres needs a real login (auth.py: Google; an anonymous one gets 401), and who may do what is decided in open_day() and only_host():
- create a day: any real login, which becomes the day's host;
- see a day, its photos, episode, map and files: the host and everyone with a person in the day; the join screen also
  with the invite token (?t=). Anyone else gets the same 404 as for a day that doesn't exist;
- join (add a person): with the invite token, or as the host; one person per login and day;
- upload photos: only as your own person (403 otherwise);
- change the day, build it, delete it: only the host (403 otherwise). The invite token is only shown to the host.
- remove a person: the host, anyone but the host's own person; a guest, only their own person (leaving the day);
- list "your days" (GET /days): only the caller's own, as host or person;
- move an old anonymous login's days to the caller (POST /me/merge): with that login's token (merge_logins).
- the demo account (demo.py): sees only demo.demo_day(), as its host would, without the invite token; changes
  nothing (auth.caller refuses everything but GET and HEAD).
No people.json in Storage: the build writes it from the rows (step 3).
"""
import datetime as dt
import hashlib
import json
import re
import secrets
import string
import threading
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, RedirectResponse
from pydantic import BaseModel

import auth
import dayfolder
import demo
import files as storage
import store
from auth import Caller, caller
from services.export import people_palette
from services.faces import faces_at_upload
from services.photos import exif_of
from services.shrink import shrink, upright

router = APIRouter()

# The narrator styles: id -> (title, short title, blurb).
GENRES = {
    "nature": ("Nature documentary", "Nature", "A hushed wildlife film. Your group is the species."),
    "true-crime": ("True crime", "True crime", "Timestamps are evidence, photos are exhibits."),
    "reality": ("Reality TV", "Reality TV", "Confessionals, alliances and tiny dramas."),
    "sports": ("Sports commentary", "Sports", "Play-by-play of every snack and selfie."),
    "fairy-tale": ("Fairy tale", "Fairy tale", "Once upon a time, in a land called Berlin."),
}
DEFAULT_GENRE = next(iter(GENRES))

JPEG_MAGIC = b"\xff\xd8"

# One writer at a time for people and photos: keeps "colour taken" and "file name taken" checks honest. (In Postgres
# the unique rules catch what this lock can't: two API processes.)
_lock = threading.Lock()


# ------------------------------------------------------------------ helpers
def slug(text: str, fallback: str) -> str:
    ascii_text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    s = re.sub(r"[^a-z0-9]+", "-", ascii_text.lower()).strip("-")[:40].strip("-")
    return s or fallback


now = store.now


def is_true(value: str | None) -> bool:
    return (value or "").strip().lower() in ("true", "1", "yes", "on")


def no_day(day_id: str) -> HTTPException:
    return HTTPException(404, f"No day with id {day_id!r}.")


@dataclass(frozen=True)
class Access:
    day: dict
    me: dict | None   # the caller's own person in the day (Supabase backend), if they joined
    host: bool        # may change and build the day: the host (Supabase), everyone (local, no logins)
    demo: bool = False   # the demo account's view of the demo day: as the host, but no invite token


def open_day(r, day_id: str, who: Caller, token: str | None = None) -> Access:
    """The day, if the caller may see it. Local backend: everyone may. Supabase backend: its host, everyone with a
    person in it and, where a route passes token (the join screen, joining), whoever holds the invite token. Anyone
    else gets the same 404 as for a day that doesn't exist, so a day's id alone doesn't even tell that it exists."""
    d = r.day(day_id)
    if d is None:
        raise no_day(day_id)
    if not store.supabase():
        return Access(d, None, True)
    if not who.user_id:
        raise HTTPException(401, "Sign in first: this needs a login.")
    if who.demo:
        # the demo day only, as its host sees it (auth.caller already refused every change); every other day is
        # missing for it, invite token or not
        if day_id != demo.demo_day():
            raise no_day(day_id)
        me = r.person(day_id, d["host_person"]) if d["host_person"] else None
        return Access(d, me, True, demo=True)
    host = d["host_user"] == who.user_id
    me = r.person_of_user(day_id, who.user_id)
    invited = bool(token) and secrets.compare_digest(token.encode(), (d["invite_token"] or "").encode())
    if not (host or me or invited):
        raise no_day(day_id)
    return Access(d, me, host)


def only_host(acc: Access, what: str) -> None:
    if not acc.host:
        raise HTTPException(403, f"Only the host can {what}.")


def person_out(p: dict, photo_count: int, selfie_url: str | None = None) -> dict:
    return {
        "id": p["id"],
        "name": p["name"],
        "pronouns": p["pronouns"] or None,
        "color": p["color"],
        "has_selfie": bool(p["selfie"]),
        "selfie_url": selfie_url,
        "consent": bool(p["consent"]),
        "photo_count": photo_count,
    }


def people_of(r, day_id: str, selfies: bool) -> list[dict]:
    """The day's people. selfies: with a URL of each selfie (the file route locally, a signed URL on Supabase, since an
    <img> can't send the login token), made in one go; only for members, not for someone on the join screen."""
    counts = r.photo_counts(day_id)
    people = r.people(day_id)
    rels = [p["selfie"] for p in people if p["selfie"]]
    urls = storage.files().urls(day_id, rels) if selfies and rels else {}
    return [person_out(p, counts.get(p["id"], 0), urls.get(p["selfie"]) if p["selfie"] else None) for p in people]


def built_genre(r, day_id: str) -> str | None:
    """The genre of the day's last successful build in the app (the jobs table), or None before one."""
    job = r.latest_job(day_id, status="done")
    return None if job is None else job["progress"].get("genre") or DEFAULT_GENRE


def has_episode(day_id: str, genre: str) -> bool:
    """The day's episode file is in out/ (services/export.py), so the room can offer "Watch". out/ may hold other
    genres' episodes too (the CLI builds several for comparisons; the Berlin test day has all five): the app only
    plays the day's genre."""
    return storage.files().exists(day_id, f"out/episode-{genre}.json")


def episode_genre(r, day: dict) -> str:
    """The genre of the episode people watch. The host may pick another narrator after a build; the
    episode keeps the old one until a build in the new one finishes. Stored in days.episode_genre: set by every finished
    app build (jobs.run_job), by `cli.py push` and `move`, and frozen on the first narrator change of a built day
    (patch_day). Without it: the last app build's genre, else the day's genre (a day not built yet).

    Not the day's genre alone: a day built with the CLI has every genre's episode file from comparisons (the Berlin test
    days), so a new pick would play an old comparison episode at once."""
    return day.get("episode_genre") or built_genre(r, day["id"]) or day["genre"]


def day_out(r, day_id: str, acc: Access) -> dict:
    d = r.day(day_id)
    if d is None:
        raise no_day(day_id)
    built = d.get("episode_genre") or built_genre(r, day_id)
    told_as = built or d["genre"]
    episode = has_episode(day_id, told_as)
    out = {
        "id": d["id"],
        "name": d["name"],
        "date": d["date"],
        "genre": d["genre"],   # the narrator of the next build
        "host_person": d["host_person"],
        "people": people_of(r, day_id, selfies=not store.supabase() or acc.host or acc.me is not None),
        "built": episode or built is not None,
        "has_episode": episode,
        "episode_genre": told_as if episode else None,   # the narrator of the episode to watch (episode_genre)
    }
    if store.supabase():
        # who the caller is, from the login (local mode: the browser remembers it, frontend/src/me.ts)
        out["me"] = acc.me["id"] if acc.me else None   # the caller's person; None before joining
        out["is_host"] = acc.host                      # the caller created the day (may change and build it)
        if acc.host and not acc.demo:
            out["invite_token"] = d["invite_token"]    # for the Room's invite link (/d/<id>/join?t=...); the host only
    return out


def photo_out(p: dict, url: str | None) -> dict:
    return {
        "id": p["id"],
        "person_id": p["person_id"],
        "file": p["file"],
        "url": url,
        "taken_at": p["taken_at"],
        "lat": p["lat"],
        "lng": p["lng"],
        "has_time": p["taken_at"] is not None,
        "has_place": p["lat"] is not None and p["lng"] is not None,
    }


def photos_out(day_id: str, rows: list[dict]) -> list[dict]:
    """The photos with a URL each: the file route (local), or a signed URL into Storage (Supabase), made in one go."""
    urls = storage.files().urls(day_id, [p["file"] for p in rows]) if rows else {}
    return [photo_out(p, urls.get(p["file"])) for p in rows]


def photo_sort_key(p: dict):
    """By time, photos without a time last. Times carry their own offset, so compare instants, not strings."""
    if not p["taken_at"]:
        return (1, 0.0, p["id"])
    t = dt.datetime.fromisoformat(p["taken_at"])
    return (0, t.timestamp(), p["id"])


def write_people_json(r, day_id: str) -> None:
    """people.json in the pipeline's format, from the database (local backend: the day folder)."""
    people = {}
    for p in r.people(day_id):
        entry = {"name": p["name"]}
        if p["pronouns"]:
            entry["pronouns"] = p["pronouns"]
        entry["color"] = p["color"]
        people[p["id"]] = entry
    path = store.day_dir(day_id) / "people.json"
    path.write_text(json.dumps(people, ensure_ascii=False, indent=1) + "\n")


def insert_photo(r, day_id: str, person_id: str, name: str, data: bytes, faces: list | None = None) -> dict:
    """Read the stored photo's EXIF and add its row (photos/<person>/<name>), with the faces found at upload (None:
    not looked at). Returns the row."""
    ex = exif_of(data)
    gps = ex.get("gps")
    photo_id = f"{person_id}/{name}"
    r.insert_photo(day_id, photo_id, person_id, f"photos/{person_id}/{name}", ex.get("time"),
                   gps[0] if gps else None, gps[1] if gps else None,
                   sha256=hashlib.sha256(data).hexdigest() if store.supabase() else None, faces=faces)
    return r.photo(day_id, photo_id)


def find_faces(img, label: str) -> list | None:
    """The faces in an upload's full-size upright image, with their embeddings (services/faces.py), found before the
    original is thrown away; only these and the 1024 px copy are kept (a face that is 20-40 px in the
    stored copy is often hundreds of pixels in the original). None when they can't be found (no face models on this
    server, or OpenCV failed): the upload never fails for it, and the build then looks at the stored copy instead."""
    try:
        return faces_at_upload(img)
    except Exception as exc:
        print(f"[upload] finding the faces in {label} failed, stored without: {exc!r}", flush=True)
        return None


def new_day_id(r, name: str) -> str:
    base = slug(name, "day")
    alphabet = string.ascii_lowercase + string.digits
    while True:
        day_id = f"{base}-{''.join(secrets.choice(alphabet) for _ in range(4))}"
        if r.day(day_id) is None and (store.supabase() or not store.day_dir(day_id).exists()):
            return day_id


# ------------------------------------------------------------------ palette and genres
@router.get("/palette")
def palette():
    return [{"name": n, "hex": h, "ink": ink} for n, (h, ink) in people_palette().items()]


@router.get("/genres")
def genres():
    return [{"id": g, "title": t, "short": s, "blurb": b} for g, (t, s, b) in GENRES.items()]


# ------------------------------------------------------------------ days
class DayIn(BaseModel):
    name: str
    date: dt.date


class DayPatch(BaseModel):
    name: str | None = None
    date: dt.date | None = None
    genre: str | None = None


@router.post("/days", status_code=201)
def create_day(body: DayIn, who: Caller = Depends(caller)):
    name = body.name.strip()
    if not name:
        raise HTTPException(422, "The day needs a name.")
    with store.repo() as r:
        with r.tx():
            day_id = new_day_id(r, name)
            storage.files().create_day(day_id)
            # the invite link's secret: 192 random bits (Supabase backend; the local one has no logins)
            token = secrets.token_urlsafe(24) if store.supabase() else None
            r.insert_day(day_id, name, body.date.isoformat(), DEFAULT_GENRE, host_user=who.user_id, invite_token=token)
        return day_out(r, day_id, Access(r.day(day_id), None, True))


@router.get("/days/{day_id}")
def get_day(day_id: str, t: str | None = None, who: Caller = Depends(caller)):
    """t: the invite token, so the join screen can show the day before joining (Supabase backend)."""
    with store.repo() as r:
        return day_out(r, day_id, open_day(r, day_id, who, token=t))


@router.patch("/days/{day_id}")
def patch_day(day_id: str, body: DayPatch, who: Caller = Depends(caller)):
    with store.repo() as r:
        acc = open_day(r, day_id, who)
        only_host(acc, "change the day")
        day = acc.day
        changes = {}
        if body.name is not None:
            if not body.name.strip():
                raise HTTPException(422, "The day needs a name.")
            changes["name"] = body.name.strip()
        if body.date is not None:
            changes["date"] = body.date.isoformat()
        if body.genre is not None and body.genre != day["genre"]:
            if body.genre not in GENRES:
                raise HTTPException(422, f"Unknown narrator style {body.genre!r}. Pick one of: {', '.join(GENRES)}.")
            # also after a build: the next build tells it in the new genre. Not during one: the
            # running build already read the old genre
            last = r.latest_job(day_id)
            if last is not None and last["status"] in ("queued", "running"):
                raise HTTPException(409, "The day is being built. Pick the narrator again once the build is done.")
            changes["genre"] = body.genre
            if not day.get("episode_genre"):   # the episode keeps its narrator (episode_genre)
                frozen = built_genre(r, day_id) or (day["genre"] if has_episode(day_id, day["genre"]) else None)
                if frozen:
                    changes["episode_genre"] = frozen
        if changes:
            with r.tx():
                r.update_day(day_id, **changes)
        return day_out(r, day_id, acc)


@router.delete("/days/{day_id}")
def delete_day(day_id: str, who: Caller = Depends(caller)):
    """The Room's "Delete day": the day and everything of it, for good. The host only (403 for other
    members, 404 for anyone else); local backend: anyone, as for every change there. 409 while a build is queued or
    running: it would write into a day that's gone.

    Order (suggestion, Claude): the rows first, in one transaction, then the files. Once the rows are gone nobody can
    open the day (every route answers 404) and nothing points at a missing file; if deleting the files then fails, what
    is left is invisible to everyone (private buckets, no row) and goes to the server log. Files first would instead
    leave, after a failure, a day people can still open with its photos and episode broken.
    Answers {"id", "files_deleted"}: files_deleted false when files are left over (see the log)."""
    import shutil

    import jobs   # here, not at the top: jobs imports this module

    supa = store.supabase()
    if supa:
        jobs.recover(day_id)   # a job whose API instance is gone doesn't block the day for good
    # _lock: no upload or join of this process half-way while the rows go; jobs._start_lock: no build starts here
    # meanwhile. Other API instances: the row lock (lock_day) and the foreign keys catch them.
    with _lock, jobs._start_lock, store.repo() as r:
        acc = open_day(r, day_id, who)
        only_host(acc, "delete the day")
        with r.tx():
            r.lock_day(day_id)
            last = r.latest_job(day_id)
            if last is not None and last["status"] in ("queued", "running"):
                raise HTTPException(409, "This day is being built right now. Delete it when the build is done.")
            r.delete_day(day_id)
    try:
        if supa:
            storage.SupabaseFiles().delete_day(day_id)   # both buckets: photos/<day>/..., builds/<day>/...
        elif store.day_dir(day_id).exists():
            shutil.rmtree(store.day_dir(day_id))
    except Exception as exc:   # the rows are gone already: nobody sees what's left (see the docstring)
        print(f"[delete {day_id}] the day's rows are deleted, but deleting its files failed: {exc!r}. "
              "They are left over in Storage (or the day folder).", flush=True)
        return {"id": day_id, "files_deleted": False}
    print(f"[delete {day_id}] deleted the day, its rows and its files", flush=True)
    return {"id": day_id, "files_deleted": True}


# ------------------------------------------------------------------ a login's days
@router.get("/days")
def my_days(who: Caller = Depends(caller)):
    """The Home screen's "Your days". Supabase backend: the days the caller hosts or has a person in, never anyone
    else's. Local backend (suggestion, Claude): every day, since without logins everyone may open every day anyway;
    is_host is None there (the browser remembers it, frontend/src/me.ts)."""
    with store.repo() as r:
        if who.demo:   # the demo account: only the demo day (demo.py), as its host
            d = r.day(demo.demo_day()) if demo.demo_day() else None
            rows = [{**d, "is_host": True, "built_job": r.latest_job(d["id"], status="done") is not None}] if d else []
        else:
            rows = r.user_days(who.user_id) if store.supabase() else r.all_days()
    # a day counts as built after an app build, or with its episode file (CLI-built or imported days: episode_genre);
    # the file check is one Storage request per day, so only for days without a finished build, side by side
    unknown = [d for d in rows if not d["built_job"]]
    with ThreadPoolExecutor(max_workers=8) as pool:
        episodes = dict(zip((d["id"] for d in unknown), pool.map(lambda d: has_episode(d["id"], d.get("episode_genre") or d["genre"]), unknown)))
    return [{"id": d["id"], "name": d["name"], "date": d["date"], "built": d["built_job"] or episodes[d["id"]],
             "is_host": d["is_host"]} for d in rows]


class MergeIn(BaseModel):
    from_token: str


@router.post("/me/merge")
def merge_logins(body: MergeIn, who: Caller = Depends(caller)):
    """A browser with an old anonymous login (from before sign-in came first) tried to link Google and found
    the Google account already in use (another phone, cleared site data): the browser signed in with Google and sends
    the anonymous login it had before (from_token, its access token). The caller is a real login (auth.caller). That login's
    days move to the caller: its people rows and the days it hosts (store_pg.PgRepo.merge_user, one transaction).

    from_token is checked like any login token (auth.verified_claims: signature, expiry, audience, issuer), and must
    belong to an anonymous user, by its claims and by Auth's users table now. Never from a real account: holding a
    token of someone's account would otherwise be enough to pull their days for good. Holding an anonymous login's
    token already gives full access to its days, so moving them gives nothing new.

    Local backend: 404, there are no logins to merge (suggestion, Claude)."""
    if not store.supabase():
        raise HTTPException(404, "Not found")
    try:
        claims = auth.verified_claims(body.from_token.strip())
    except HTTPException as exc:
        # 403, not 401: the caller's own login is fine (a 401 would make the app renew it and retry). An expired token
        # (an hour after it was issued) ends here too; the app then says those days couldn't be moved.
        if exc.status_code != 401:
            raise
        raise HTTPException(403, "That earlier sign-in isn't valid any more, so its days can't be moved.")
    from_user = str(claims["sub"])
    if from_user == who.user_id:
        return {"days": [], "people": 0, "hosted": 0, "unlinked": []}
    if claims.get("is_anonymous") is not True:
        raise HTTPException(403, "Only the days of an anonymous login can be moved.")
    with store.repo() as r:
        if r.user_is_anonymous(from_user) is not True:   # linked to an account since the token was issued, or deleted
            raise HTTPException(403, "Only the days of an anonymous login can be moved.")
        try:
            with r.tx():
                return r.merge_user(from_user, who.user_id)
        except store.Conflict:   # the caller joined one of those days at the same moment
            raise HTTPException(409, "Something changed at the same moment. Try again.")


# ------------------------------------------------------------------ people
def selfie_jpeg(upload: UploadFile | None) -> bytes | None:
    """The uploaded selfie as an upright JPEG, shrunk like the photos and without EXIF (face matching only needs the
    face), or None when no file was sent. Any image OpenCV reads (JPEG, PNG, ...) is accepted."""
    data = upload.file.read() if upload is not None else b""
    if not data:
        return None
    picture = shrink(data, keep_exif=False)
    if picture is None:
        raise HTTPException(415, "Couldn't read that selfie. Try a JPEG or PNG photo.")
    return picture


@router.post("/days/{day_id}/people", status_code=201)
def add_person(
    request: Request,
    day_id: str,
    name: str = Form(...),
    color: str = Form(...),
    pronouns: str = Form(""),
    consent: str = Form("true"),
    host: str = Form("false"),
    t: str = Form(""),
    selfie: UploadFile | None = File(None),
    who: Caller = Depends(caller),
):
    """t (form field or query parameter): the invite token; the host joins without it (Supabase backend)."""
    name = name.strip()
    if not name:
        raise HTTPException(422, "Please enter your name.")
    pal = people_palette()
    if color not in pal:
        raise HTTPException(422, f"Unknown colour {color!r}.")
    agreed = is_true(consent)
    token = t or request.query_params.get("t")
    with _lock, store.repo() as r:
        # who may join is checked before the selfie is even read
        acc = open_day(r, day_id, who, token=token)
        if acc.me is not None:
            raise HTTPException(409, f"You've already joined this day as {acc.me['name']}.")
        # A selfie is only kept with consent to face matching; it's converted before anyone is added, so a bad file adds nobody.
        picture = selfie_jpeg(selfie) if agreed else None
        day = acc.day
        holder = r.color_holder(day_id, color)
        if holder is not None:
            raise HTTPException(409, f"{color.capitalize()} is already taken by {holder}. Pick another colour.")
        base = slug(name, "person")
        taken = {p["id"] for p in r.people(day_id)}
        pid, n = base, 2
        while pid in taken:
            pid, n = f"{base}-{n}", n + 1
        fs = storage.files()
        selfie_rel = None
        if picture:
            selfie_rel = f"selfies/{pid}.jpg"
            fs.put(day_id, selfie_rel, picture)
        if not store.supabase():
            (store.day_dir(day_id) / "photos" / pid).mkdir(parents=True, exist_ok=True)
        try:
            with r.tx():
                r.insert_person(day_id, pid, name, pronouns.strip() or None, color, selfie_rel, agreed, user_id=who.user_id)
                if is_true(host) and acc.host and not day["host_person"]:
                    r.update_day(day_id, host_person=pid)
        except store.Conflict as exc:   # Postgres: another request got there first
            if exc.constraint == "people_day_id_user_id_key":
                raise HTTPException(409, "You've already joined this day.")
            if exc.constraint == "people_day_id_color_key":
                raise HTTPException(409, f"{color.capitalize()} was just taken. Pick another colour.")
            raise HTTPException(409, "Someone joined with that name at the same moment. Try again.")
        if not store.supabase():
            write_people_json(r, day_id)
        return person_out(r.person(day_id, pid), 0)


def person_files(day_id: str, person: dict, photos: list[dict]) -> list[str]:
    """Every stored file of a person, day-relative: their photos and the small copies made on upload (Supabase), their
    selfie, and the leftover look crop of the dropped hair and skin step (out/looks/<person>.jpg, in moved days), a
    picture of their face. Shared build files (out/day.json and the caches) stay: see remove_person."""
    rels = [p["file"] for p in photos]
    rels += [storage.thumb_rel(rel) for rel in rels]
    if person["selfie"]:
        rels.append(person["selfie"])
    rels.append(f"out/looks/{person['id']}.jpg")
    return [rel for rel in rels if storage.safe_rel(rel)]


def delete_local_person_files(day_id: str, person_id: str, rels: list[str]) -> None:
    """Local backend: the person's files in the day folder, their photos/<person> folder, and the small copies the
    file route made of their photos and selfie (out/thumbs/<width>/...)."""
    import shutil

    base = store.day_dir(day_id)
    for rel in rels:
        (base / rel).unlink(missing_ok=True)
    folders = [base / "photos" / person_id, *(base / "out" / "thumbs").glob(f"*/photos/{person_id}")]
    for folder in folders:
        if folder.is_dir():
            shutil.rmtree(folder)
    for thumb in (base / "out" / "thumbs").glob(f"*/selfies/{person_id}.*"):
        thumb.unlink(missing_ok=True)


@router.delete("/days/{day_id}/people/{person_id}")
def remove_person(day_id: str, person_id: str, who: Caller = Depends(caller)):
    """Remove someone from the day, for good: their person row, their photos (rows and files, with the
    small copies) and their selfie. The Room's remove control (the host, for anyone but the host's own person) and
    "Leave this day" (a guest, for their own person). Local backend: anyone, as for every change there. The host's
    own person (day.host_person) can't go: 409, the host deletes the day instead. Anyone else: 403; an unknown person:
    404; and 409 while a build is queued or running, which would read files that are being deleted.

    Same order and reasons as delete_day: the rows first, in one transaction, then the files. A built day keeps its
    episode until the host builds again (a paid build: the people are part of the cache key); jobs.episode drops the
    removed person's photos from it at once.

    Not deleted: shared build files that mention the person, mainly out/day.json (per photo, which faces matched them
    and how close each face came to their selfie) and the cached descriptions and scripts that name them. They are the
    cache of the whole day, read by every later build; the next build writes day.json anew without them.
    Answers {"id", "files_deleted"}: files_deleted false when files are left over (see the log)."""
    import jobs   # here, not at the top: jobs imports this module

    supa = store.supabase()
    if supa:
        jobs.recover(day_id)   # a job whose API instance is gone doesn't block the day for good
    # the same locks as delete_day: no upload or join of this process half-way, no build starting meanwhile
    with _lock, jobs._start_lock, store.repo() as r:
        acc = open_day(r, day_id, who)
        person = r.person(day_id, person_id)
        if person is None:
            raise HTTPException(404, f"No person {person_id!r} in this day.")
        own = acc.me is not None and acc.me["id"] == person_id
        if not (acc.host or own):
            raise HTTPException(403, "Only the host can remove someone else.")
        if person_id == acc.day["host_person"] or (supa and acc.host and own):
            raise HTTPException(409, "The host can't leave; delete the day instead.")
        with r.tx():
            r.lock_day(day_id)
            last = r.latest_job(day_id)
            if last is not None and last["status"] in ("queued", "running"):
                raise HTTPException(409, "This day is being built right now. Try again when the build is done.")
            rels = person_files(day_id, person, r.photos(day_id, person_id))
            r.delete_person(day_id, person_id)
        if not supa:
            write_people_json(r, day_id)
            dayfolder.write_faces_json(store.day_dir(day_id), r.photo_faces(day_id))   # without their photos' faces
    try:
        if supa:
            fs = storage.SupabaseFiles()
            for i in range(0, len(rels), 500):
                fs.delete(day_id, rels[i:i + 500])
        else:
            delete_local_person_files(day_id, person_id, rels)
    except Exception as exc:   # the rows are gone already: nothing points at what's left (see delete_day)
        print(f"[remove {day_id}/{person_id}] the person's rows are deleted, but deleting their files failed: {exc!r}. "
              "They are left over in Storage (or the day folder).", flush=True)
        return {"id": person_id, "files_deleted": False}
    print(f"[remove {day_id}/{person_id}] removed the person, their {len(rels)} file paths deleted", flush=True)
    return {"id": person_id, "files_deleted": True}


# ------------------------------------------------------------------ photos
def safe_filename(name: str) -> str:
    """A plain file name with a .jpg/.jpeg extension (the pipeline only reads those)."""
    base = Path(name or "").name
    stem, ext = (base.rsplit(".", 1) + [""])[:2] if "." in base else (base, "")
    stem = re.sub(r"[^A-Za-z0-9_-]+", "-", unicodedata.normalize("NFKD", stem).encode("ascii", "ignore").decode()).strip("-")[:80]
    ext = ext.lower() if ext.lower() in ("jpg", "jpeg") else "jpg"
    return f"{stem or 'photo'}.{ext}"


def free_local_name(target: Path, fname: str, small: bytes, data: bytes) -> str | None:
    """Local backend: the file name to store under in the person's folder (-2, -3, ... when taken), or None when the
    same photo is already there."""
    stem, ext = fname.rsplit(".", 1)
    path, n = target / fname, 2
    while path.exists():
        if path.read_bytes() in (small, data):   # data: a photo stored before shrinking
            return None
        path, n = target / f"{stem}-{n}.{ext}", n + 1
    return path.name


def free_supabase_name(r, day_id: str, person_id: str, fname: str, small: bytes, data: bytes) -> str | None:
    """Supabase backend: the same, by the database. The same photo anywhere in the day (by SHA-256 of the stored file,
    or of the upload for a photo stored as it came, such as a moved day's or a CLI push's) counts as already added."""
    if r.has_photo_hash(day_id, {hashlib.sha256(small).hexdigest(), hashlib.sha256(data).hexdigest()}):
        return None
    stem, ext = fname.rsplit(".", 1)
    taken = r.photo_ids(day_id, person_id)
    name, n = fname, 2
    while f"{person_id}/{name}" in taken:
        name, n = f"{stem}-{n}.{ext}", n + 1
    return name


def small_copy(data: bytes, width: int) -> bytes | None:
    """A JPEG copy at most width pixels wide, or None when the photo is narrow enough already."""
    import cv2
    import numpy as np

    img = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
    if img is None:
        return None
    h, w = img.shape[:2]
    if w <= width:
        return None
    img = cv2.resize(img, (width, max(1, round(h * width / w))), interpolation=cv2.INTER_AREA)
    ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, THUMB_QUALITY])
    return buf.tobytes() if ok else None


@router.post("/days/{day_id}/people/{person_id}/photos", status_code=201)
def upload_photos(day_id: str, person_id: str, files: list[UploadFile] = File(...), who: Caller = Depends(caller)):
    added, skipped = [], []
    supa = store.supabase()
    with _lock, store.repo() as r:
        open_day(r, day_id, who)
        person = r.person(day_id, person_id)
        if person is None:
            raise HTTPException(404, f"No person {person_id!r} in this day.")
        if supa and person["user_id"] != who.user_id:
            raise HTTPException(403, "You can only add your own photos.")
        fs = storage.files()
        target = store.day_dir(day_id) / "photos" / person_id
        if not supa:
            target.mkdir(parents=True, exist_ok=True)
        for f in files:
            label = f.filename or "unnamed file"
            data = f.file.read()
            if data[:2] != JPEG_MAGIC:
                skipped.append({"file": label, "reason": "only JPEG photos for now"})
                continue
            img = upright(data)   # full size, decoded once: for the faces, then the small copy
            small = shrink(data, img=img) if img is not None else None   # 1024 px, upright, time and GPS kept; the original isn't kept
            if small is None:
                skipped.append({"file": label, "reason": "couldn't read this photo"})
                continue
            fname = safe_filename(f.filename or "")
            name = (free_supabase_name(r, day_id, person_id, fname, small, data) if supa
                    else free_local_name(target, fname, small, data))
            if name is None:
                skipped.append({"file": label, "reason": "already added"})
                continue
            faces = find_faces(img, label)
            del img   # the original's pixels: not kept
            rel = f"photos/{person_id}/{name}"
            fs.put(day_id, rel, small)
            thumb = small_copy(small, storage.THUMB_W) if supa else None   # local: made on request (?w=)
            if thumb:
                fs.put(day_id, storage.thumb_rel(rel), thumb)
            try:
                with r.tx():
                    added.append(insert_photo(r, day_id, person_id, name, small, faces))
            except store.Conflict:   # Postgres: the same photo was added at the same moment by another request
                fs.delete(day_id, [rel, storage.thumb_rel(rel)])
                skipped.append({"file": label, "reason": "already added"})
        return {"added": photos_out(day_id, added), "skipped": skipped}


@router.get("/days/{day_id}/photos")
def list_photos(day_id: str, person: str | None = None, who: Caller = Depends(caller)):
    with store.repo() as r:
        open_day(r, day_id, who)
        rows = r.photos(day_id, person)
    return sorted(photos_out(day_id, rows), key=photo_sort_key)


# Smaller copies of the photos for the player (its photo poles, the photo pins on the map and the panel's strip):
# ?w=<width> on the file route. The full photos are up to 12 MP; the poles show them about 1 m wide.
THUMB_WIDTHS = range(32, 2049)
THUMB_EXTS = {".jpg", ".jpeg", ".png"}
THUMB_QUALITY = 85


def thumbnail(base: Path, target: Path, width: int) -> Path:
    """A copy of the photo at most width pixels wide (JPEG), cached in <day>/out/thumbs/<width>/<path>; rebuilt when
    the photo is newer. A photo that is already narrow enough is served as it is."""
    import cv2

    cache = base / "out" / "thumbs" / str(width) / target.relative_to(base)
    if target.suffix.lower() == ".png":
        cache = cache.with_suffix(".jpg")
    if cache.is_file() and cache.stat().st_mtime >= target.stat().st_mtime:
        return cache
    img = cv2.imread(str(target), cv2.IMREAD_COLOR)   # applies the EXIF orientation, as browsers do
    if img is None:
        raise HTTPException(415, "Couldn't read that photo.")
    h, w = img.shape[:2]
    if w <= width:
        return target
    img = cv2.resize(img, (width, max(1, round(h * width / w))), interpolation=cv2.INTER_AREA)
    ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, THUMB_QUALITY])
    if not ok:
        raise HTTPException(500, "Couldn't make a thumbnail of that photo.")
    cache.parent.mkdir(parents=True, exist_ok=True)
    tmp = cache.with_name(cache.name + f".{secrets.token_hex(4)}.tmp")   # two requests at once: no half-written file
    tmp.write_bytes(buf.tobytes())
    tmp.replace(cache)
    return cache


@router.get("/days/{day_id}/files/{path:path}")
def day_file(day_id: str, path: str, w: int | None = None, who: Caller = Depends(caller)):
    """A file of the day. Local backend: served from the day folder (?w= makes a smaller copy). Supabase backend: a
    redirect to a signed URL (?w= picks the stored small copy, if there is one); the API's own lists already carry
    signed URLs, so this is only for paths the browser builds itself."""
    with store.repo() as r:
        open_day(r, day_id, who)
    if store.supabase():
        if not storage.safe_rel(path):
            raise HTTPException(403, "That path is outside the day folder.")
        if w is not None and w not in THUMB_WIDTHS:
            raise HTTPException(422, f"w must be between {THUMB_WIDTHS.start} and {THUMB_WIDTHS.stop - 1}.")
        fs = storage.files()
        rels = [path] if w is None else [storage.thumb_rel(path), path]
        urls = fs.urls(day_id, rels)
        url = next((urls[rel] for rel in rels if urls[rel]), None)
        if url is None:
            raise HTTPException(404, "No such file in this day.")
        return RedirectResponse(url, status_code=307)
    base = store.day_dir(day_id).resolve()
    target = (base / path).resolve()
    if not target.is_relative_to(base):
        raise HTTPException(403, "That path is outside the day folder.")
    if not target.is_file():
        raise HTTPException(404, "No such file in this day.")
    if w is not None:
        if w not in THUMB_WIDTHS:
            raise HTTPException(422, f"w must be between {THUMB_WIDTHS.start} and {THUMB_WIDTHS.stop - 1}.")
        if target.suffix.lower() not in THUMB_EXTS:
            raise HTTPException(415, "Only photos have smaller copies.")
        return FileResponse(thumbnail(base, target, w))
    return FileResponse(target)

