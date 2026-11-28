"""Days, people and photos: the routes behind the Create, Join and Room screens.

Every day has a folder in the pipeline's layout (store.day_dir): photos/<person>/*.jpg, selfies/<person>.jpg,
people.json ({id: {name, pronouns, color}}) and later out/. The database mirrors it for quick lookups; people.json is
rewritten from the database after every change, so the pipeline can run on the folder unchanged.
"""
import datetime as dt
import json
import re
import secrets
import shutil
import string
import threading
import unicodedata
from pathlib import Path

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel

import store
from services import REPO
from services.export import people_palette
from services.photos import read_exif
from services.shrink import shrink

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

BERLIN = REPO / "testdata" / "berlin-day"
BERLIN_DATE = "2026-07-18"
JPEG_MAGIC = b"\xff\xd8"

# One writer at a time for people and photos: keeps "colour taken" and "file name taken" checks honest.
_lock = threading.Lock()


# ------------------------------------------------------------------ helpers
def slug(text: str, fallback: str) -> str:
    ascii_text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    s = re.sub(r"[^a-z0-9]+", "-", ascii_text.lower()).strip("-")[:40].strip("-")
    return s or fallback


def now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def is_true(value: str | None) -> bool:
    return (value or "").strip().lower() in ("true", "1", "yes", "on")


def day_row(conn, day_id: str):
    row = conn.execute("SELECT * FROM days WHERE id = ?", (day_id,)).fetchone()
    if row is None:
        raise HTTPException(404, f"No day with id {day_id!r}.")
    return row


def person_out(row, photo_count: int) -> dict:
    return {
        "id": row["id"],
        "name": row["name"],
        "pronouns": row["pronouns"] or None,
        "color": row["color"],
        "has_selfie": bool(row["selfie"]),
        "consent": bool(row["consent"]),
        "photo_count": photo_count,
    }


def people_of(conn, day_id: str) -> list[dict]:
    counts = dict(conn.execute("SELECT person_id, COUNT(*) FROM photos WHERE day_id = ? GROUP BY person_id", (day_id,)).fetchall())
    rows = conn.execute("SELECT * FROM people WHERE day_id = ? ORDER BY rowid", (day_id,)).fetchall()
    return [person_out(r, counts.get(r["id"], 0)) for r in rows]


def built_genre(conn, day_id: str) -> str | None:
    """The genre of the day's last successful build in the app (the jobs table), or None before one. A built day keeps
    its genre: another one would need a new script and awards, which cost money."""
    row = conn.execute("SELECT progress FROM jobs WHERE day_id = ? AND status = 'done' ORDER BY created_at DESC, rowid DESC "
                       "LIMIT 1", (day_id,)).fetchone()
    return None if row is None else json.loads(row["progress"] or "{}").get("genre") or DEFAULT_GENRE


def has_episode(day_id: str, genre: str) -> bool:
    """The day's episode file is in out/ (services/export.py), so the room can offer "Watch". out/ may hold other
    genres' episodes too (the CLI builds several for comparisons; the Berlin import copies all five): the app only
    plays the day's genre."""
    return (store.day_dir(day_id) / "out" / f"episode-{genre}.json").is_file()


def is_built(conn, day_id: str, genre: str) -> bool:
    """The day's genre is fixed: an app build finished, or its episode file exists (a day built with the CLI, such
    as the New York day, or the imported Berlin day, which comes with its episodes)."""
    return built_genre(conn, day_id) is not None or has_episode(day_id, genre)


def day_out(conn, day_id: str) -> dict:
    d = day_row(conn, day_id)
    return {
        "id": d["id"],
        "name": d["name"],
        "date": d["date"],
        "genre": d["genre"],
        "host_person": d["host_person"],
        "people": people_of(conn, day_id),
        "built": is_built(conn, day_id, d["genre"]),   # the genre is fixed from the first build on
        "has_episode": has_episode(day_id, d["genre"]),
    }


def photo_out(row) -> dict:
    return {
        "id": row["id"],
        "person_id": row["person_id"],
        "file": row["file"],
        "url": f"/api/days/{row['day_id']}/files/{row['file']}",
        "taken_at": row["taken_at"],
        "lat": row["lat"],
        "lng": row["lng"],
        "has_time": row["taken_at"] is not None,
        "has_place": row["lat"] is not None and row["lng"] is not None,
    }


def photo_sort_key(p: dict):
    """By time, photos without a time last. Times carry their own offset, so compare instants, not strings."""
    if not p["taken_at"]:
        return (1, 0.0, p["id"])
    t = dt.datetime.fromisoformat(p["taken_at"])
    return (0, t.timestamp(), p["id"])


def write_people_json(conn, day_id: str) -> None:
    """people.json in the pipeline's format, from the database."""
    people = {}
    for r in conn.execute("SELECT * FROM people WHERE day_id = ? ORDER BY rowid", (day_id,)):
        entry = {"name": r["name"]}
        if r["pronouns"]:
            entry["pronouns"] = r["pronouns"]
        entry["color"] = r["color"]
        people[r["id"]] = entry
    path = store.day_dir(day_id) / "people.json"
    path.write_text(json.dumps(people, ensure_ascii=False, indent=1) + "\n")


def insert_photo(conn, day_id: str, person_id: str, folder: Path, path: Path) -> dict:
    """Read the photo's EXIF and add its row. path is inside folder (the day folder)."""
    ex = read_exif(path)
    rel = path.relative_to(folder).as_posix()             # photos/<person>/<file>
    gps = ex.get("gps")
    conn.execute(
        "INSERT INTO photos (id, day_id, person_id, file, taken_at, lat, lng, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (f"{person_id}/{path.name}", day_id, person_id, rel, ex["time"].isoformat() if ex.get("time") else None,
         gps[0] if gps else None, gps[1] if gps else None, now()),
    )
    return photo_out(conn.execute("SELECT * FROM photos WHERE day_id = ? AND id = ?", (day_id, f"{person_id}/{path.name}")).fetchone())


def new_day_id(conn, name: str) -> str:
    base = slug(name, "day")
    alphabet = string.ascii_lowercase + string.digits
    while True:
        day_id = f"{base}-{''.join(secrets.choice(alphabet) for _ in range(4))}"
        if conn.execute("SELECT 1 FROM days WHERE id = ?", (day_id,)).fetchone() is None and not store.day_dir(day_id).exists():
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
def create_day(body: DayIn):
    name = body.name.strip()
    if not name:
        raise HTTPException(422, "The day needs a name.")
    conn = store.connect()
    try:
        with conn:
            day_id = new_day_id(conn, name)
            folder = store.day_dir(day_id)
            (folder / "photos").mkdir(parents=True)
            (folder / "selfies").mkdir()
            (folder / "people.json").write_text("{}\n")
            conn.execute("INSERT INTO days (id, name, date, host_person, genre, created_at) VALUES (?, ?, ?, NULL, ?, ?)",
                         (day_id, name, body.date.isoformat(), DEFAULT_GENRE, now()))
        return day_out(conn, day_id)
    finally:
        conn.close()


@router.get("/days/{day_id}")
def get_day(day_id: str):
    conn = store.connect()
    try:
        return day_out(conn, day_id)
    finally:
        conn.close()


@router.patch("/days/{day_id}")
def patch_day(day_id: str, body: DayPatch):
    conn = store.connect()
    try:
        day = day_row(conn, day_id)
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
            if is_built(conn, day_id, day["genre"]):
                raise HTTPException(409, f"This day is already built as {GENRES[day['genre']][0].lower()}. The narrator "
                                         "can't be changed after the build.")
            changes["genre"] = body.genre
        if changes:
            with conn:
                conn.execute(f"UPDATE days SET {', '.join(f'{k} = ?' for k in changes)} WHERE id = ?", (*changes.values(), day_id))
        return day_out(conn, day_id)
    finally:
        conn.close()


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
    day_id: str,
    name: str = Form(...),
    color: str = Form(...),
    pronouns: str = Form(""),
    consent: str = Form("true"),
    host: str = Form("false"),
    selfie: UploadFile | None = File(None),
):
    name = name.strip()
    if not name:
        raise HTTPException(422, "Please enter your name.")
    pal = people_palette()
    if color not in pal:
        raise HTTPException(422, f"Unknown colour {color!r}.")
    agreed = is_true(consent)
    # A selfie is only kept with consent to face matching; it's converted before anyone is added, so a bad file adds nobody.
    picture = selfie_jpeg(selfie) if agreed else None

    with _lock:
        conn = store.connect()
        try:
            day = day_row(conn, day_id)
            holder = conn.execute("SELECT name FROM people WHERE day_id = ? AND color = ?", (day_id, color)).fetchone()
            if holder is not None:
                raise HTTPException(409, f"{color.capitalize()} is already taken by {holder['name']}. Pick another colour.")
            base = slug(name, "person")
            taken = {r["id"] for r in conn.execute("SELECT id FROM people WHERE day_id = ?", (day_id,))}
            pid, n = base, 2
            while pid in taken:
                pid, n = f"{base}-{n}", n + 1
            folder = store.day_dir(day_id)
            selfie_rel = None
            if picture:
                (folder / "selfies").mkdir(parents=True, exist_ok=True)
                (folder / "selfies" / f"{pid}.jpg").write_bytes(picture)
                selfie_rel = f"selfies/{pid}.jpg"
            (folder / "photos" / pid).mkdir(parents=True, exist_ok=True)
            with conn:
                conn.execute(
                    "INSERT INTO people (id, day_id, name, pronouns, color, selfie, consent, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (pid, day_id, name, pronouns.strip() or None, color, selfie_rel, int(agreed), now()),
                )
                if is_true(host) and not day["host_person"]:
                    conn.execute("UPDATE days SET host_person = ? WHERE id = ?", (pid, day_id))
            write_people_json(conn, day_id)
            row = conn.execute("SELECT * FROM people WHERE day_id = ? AND id = ?", (day_id, pid)).fetchone()
            return person_out(row, 0)
        finally:
            conn.close()


# ------------------------------------------------------------------ photos
def safe_filename(name: str) -> str:
    """A plain file name with a .jpg/.jpeg extension (the pipeline only reads those)."""
    base = Path(name or "").name
    stem, ext = (base.rsplit(".", 1) + [""])[:2] if "." in base else (base, "")
    stem = re.sub(r"[^A-Za-z0-9_-]+", "-", unicodedata.normalize("NFKD", stem).encode("ascii", "ignore").decode()).strip("-")[:80]
    ext = ext.lower() if ext.lower() in ("jpg", "jpeg") else "jpg"
    return f"{stem or 'photo'}.{ext}"


@router.post("/days/{day_id}/people/{person_id}/photos", status_code=201)
def upload_photos(day_id: str, person_id: str, files: list[UploadFile] = File(...)):
    added, skipped = [], []
    with _lock:
        conn = store.connect()
        try:
            day_row(conn, day_id)
            if conn.execute("SELECT 1 FROM people WHERE day_id = ? AND id = ?", (day_id, person_id)).fetchone() is None:
                raise HTTPException(404, f"No person {person_id!r} in this day.")
            folder = store.day_dir(day_id)
            target = folder / "photos" / person_id
            target.mkdir(parents=True, exist_ok=True)
            for f in files:
                label = f.filename or "unnamed file"
                data = f.file.read()
                if data[:2] != JPEG_MAGIC:
                    skipped.append({"file": label, "reason": "only JPEG photos for now"})
                    continue
                small = shrink(data)   # 1024 px on the long side, upright, time and GPS kept; the original isn't kept
                if small is None:
                    skipped.append({"file": label, "reason": "couldn't read this photo"})
                    continue
                fname = safe_filename(f.filename or "")
                stem, ext = fname.rsplit(".", 1)
                path, n = target / fname, 2
                duplicate = False
                while path.exists():
                    if path.read_bytes() in (small, data):   # data: a photo stored before shrinking
                        duplicate = True
                        break
                    path, n = target / f"{stem}-{n}.{ext}", n + 1
                if duplicate:
                    skipped.append({"file": label, "reason": "already added"})
                    continue
                path.write_bytes(small)
                with conn:
                    added.append(insert_photo(conn, day_id, person_id, folder, path))
            return {"added": added, "skipped": skipped}
        finally:
            conn.close()


@router.get("/days/{day_id}/photos")
def list_photos(day_id: str, person: str | None = None):
    conn = store.connect()
    try:
        day_row(conn, day_id)
        sql, args = "SELECT * FROM photos WHERE day_id = ?", [day_id]
        if person:
            sql += " AND person_id = ?"
            args.append(person)
        photos = [photo_out(r) for r in conn.execute(sql, args)]
        return sorted(photos, key=photo_sort_key)
    finally:
        conn.close()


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
def day_file(day_id: str, path: str, w: int | None = None):
    conn = store.connect()
    try:
        day_row(conn, day_id)
    finally:
        conn.close()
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


# ------------------------------------------------------------------ the Berlin test day
@router.post("/days/import/berlin", status_code=201)
def import_berlin():
    """A copy of testdata/berlin-day as a new day: photos, selfies, people.json and the cached results in out/ (so the
    build costs nothing). Never raw/ or refs/ (internal reference photos)."""
    if not (BERLIN / "photos").is_dir() or not (BERLIN / "people.json").is_file():
        raise HTTPException(500, "testdata/berlin-day is missing its photos or people.json.")
    profiles = json.loads((BERLIN / "people.json").read_text())
    conn = store.connect()
    try:
        with _lock, conn:
            day_id = new_day_id(conn, "Berlin test day")
            folder = store.day_dir(day_id)
            folder.mkdir(parents=True)
            shutil.copytree(BERLIN / "photos", folder / "photos")
            if (BERLIN / "selfies").is_dir():
                shutil.copytree(BERLIN / "selfies", folder / "selfies")
            else:
                (folder / "selfies").mkdir()
            shutil.copy2(BERLIN / "people.json", folder / "people.json")
            has_out = (BERLIN / "out").is_dir()
            if has_out:
                shutil.copytree(BERLIN / "out", folder / "out")

            for pid, p in profiles.items():
                (folder / "photos" / pid).mkdir(exist_ok=True)
                selfie = f"selfies/{pid}.jpg" if (folder / "selfies" / f"{pid}.jpg").is_file() else None
                conn.execute(
                    "INSERT INTO people (id, day_id, name, pronouns, color, selfie, consent, created_at) VALUES (?, ?, ?, ?, ?, ?, 1, ?)",
                    (pid, day_id, p.get("name") or pid.capitalize(), p.get("pronouns") or None, p.get("color"), selfie, now()),
                )
            photos = []
            for path in sorted((folder / "photos").glob("*/*")):
                if path.suffix.lower() in (".jpg", ".jpeg") and path.parent.name in profiles:
                    photos.append(insert_photo(conn, day_id, path.parent.name, folder, path))
            times = sorted((dt.datetime.fromisoformat(p["taken_at"]) for p in photos if p["taken_at"]), key=lambda t: t.timestamp())
            date = times[0].date().isoformat() if times else BERLIN_DATE
            host = "mia" if "mia" in profiles else next(iter(profiles), None)
            conn.execute("INSERT INTO days (id, name, date, host_person, genre, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                         (day_id, "Berlin test day", date, host, DEFAULT_GENRE, now()))
        out = day_out(conn, day_id)
        if not has_out:
            out["warning"] = "testdata/berlin-day/out is missing, so building this day will make paid calls."
        return out
    finally:
        conn.close()
