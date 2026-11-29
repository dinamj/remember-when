"""Storage for the app: days, people, photos and build jobs, behind a switch.

REMEMBER_WHEN_BACKEND picks where they live (read on every call, so tests can flip it):
- "local": SQLite at <data>/app.db, and each day's files at <data>/days/<day id>/ (the pipeline's day-folder layout).
  <data> is $REMEMBER_WHEN_DATA_DIR, or <repo>/backend/data. No logins.
- "supabase": Postgres (DATABASE_URL, store_pg.py) and Supabase Storage (files.py), with Supabase Auth logins
  (auth.py).
- not set: "supabase" when SUPABASE_URL and DATABASE_URL are set, else "local" (step 5).

The settings (REMEMBER_WHEN_BACKEND, SUPABASE_URL, SUPABASE_PUBLISHABLE_KEY, SUPABASE_SECRET_KEY, DATABASE_URL, and the
switch TEST_LOGIN) come from the environment, and from the repo's .env for those the environment doesn't set
(load_env_file, at import). So with `lore`'s settings in .env the app runs on `lore` by default.

The routes talk to the database only through a repository: `with store.repo() as r:` gives a SqliteRepo or a
store_pg.PgRepo with the same methods and the same plain-dict rows, and `with r.tx():` groups writes into one
transaction.
"""
import datetime as dt
import json
import os
import re
import sqlite3
from contextlib import contextmanager
from pathlib import Path

BACKEND = Path(__file__).resolve().parent
MODES = ("local", "supabase")
ENV_FILE = BACKEND.parent / ".env"
SUPABASE_SETTINGS = ("SUPABASE_URL", "SUPABASE_PUBLISHABLE_KEY", "SUPABASE_SECRET_KEY", "DATABASE_URL")
# TEST_LOGIN=1: the team's one-click test login (testlogin.py); a switch, not a key, so outside the Supabase group
SETTINGS = ("REMEMBER_WHEN_BACKEND", "RELIVE_BACKEND", *SUPABASE_SETTINGS, "TEST_LOGIN")


def setting(name: str, environ=os.environ) -> str | None:
    """REMEMBER_WHEN_<name> (BACKEND, DATA_DIR, DOTENV), or its old name RELIVE_<name> (before the rename), so
    an older .env or shell keeps working."""
    return environ.get(f"REMEMBER_WHEN_{name}") or environ.get(f"RELIVE_{name}")

SCHEMA = """
CREATE TABLE IF NOT EXISTS days (
  id TEXT PRIMARY KEY,
  name TEXT,
  date TEXT,
  host_person TEXT,
  genre TEXT,
  created_at TEXT,
  episode_genre TEXT
);
CREATE TABLE IF NOT EXISTS people (
  id TEXT,
  day_id TEXT,
  name TEXT,
  pronouns TEXT,
  color TEXT,
  selfie TEXT,
  consent INTEGER,
  created_at TEXT,
  PRIMARY KEY (day_id, id)
);
CREATE TABLE IF NOT EXISTS photos (
  id TEXT,
  day_id TEXT,
  person_id TEXT,
  file TEXT,
  taken_at TEXT,
  lat REAL,
  lng REAL,
  created_at TEXT,
  faces TEXT,
  PRIMARY KEY (day_id, id)
);
CREATE TABLE IF NOT EXISTS jobs (
  id TEXT PRIMARY KEY,
  day_id TEXT,
  kind TEXT,
  status TEXT,
  progress TEXT,
  error TEXT,
  created_at TEXT,
  updated_at TEXT
);
"""


def load_env_file(path: Path = ENV_FILE, environ=os.environ) -> list[str]:
    """The backend's settings (SETTINGS) from the repo's .env, for those the environment doesn't set: the environment
    always wins. The Supabase ones only come as a group: if the environment has any of them (e.g. the local stack's,
    from .env.supabase-local), none come from the file, so a local stack's settings never mix with a hosted project's
    keys. Off with REMEMBER_WHEN_DOTENV=0 (the tests set it: they must never reach a hosted project). Same parsing as
    services/gemini.py. Returns the names it set."""
    if (setting("DOTENV", environ) or "1").strip() == "0" or not Path(path).is_file():
        return []
    found = {}
    for line in Path(path).read_text().splitlines():
        m = re.match(r"\s*(?:export\s+)?([A-Z_]+)\s*=\s*(.*?)\s*$", line)
        if m and m.group(1) in SETTINGS:
            found[m.group(1)] = m.group(2).strip().strip('"').strip("'")
    group_set = any(environ.get(k) for k in SUPABASE_SETTINGS)
    taken = [k for k in SETTINGS if found.get(k) and not environ.get(k) and not (group_set and k in SUPABASE_SETTINGS)]
    for k in taken:
        environ[k] = found[k]
    return taken


load_env_file()


def mode() -> str:
    """"local" or "supabase": REMEMBER_WHEN_BACKEND if set; otherwise "supabase" when SUPABASE_URL and DATABASE_URL are set,
    else "local"."""
    m = (setting("BACKEND") or "").strip().lower()
    if not m:
        m = "supabase" if os.environ.get("SUPABASE_URL") and os.environ.get("DATABASE_URL") else "local"
    if m not in MODES:
        raise RuntimeError(f"REMEMBER_WHEN_BACKEND must be one of {', '.join(MODES)}, not {m!r}.")
    return m


def supabase() -> bool:
    return mode() == "supabase"


def describe() -> str:
    """Which backend runs, for the logs: the mode and where (never a key or password)."""
    if supabase():
        from urllib.parse import urlparse

        host = urlparse(os.environ.get("SUPABASE_URL") or "").hostname or "SUPABASE_URL not set"
        return f"supabase ({host})"
    return f"local (SQLite and day folders in {data_dir()})"


def data_dir() -> Path:
    """The data folder, created if missing. Read on every call so tests can point it elsewhere."""
    path = Path(setting("DATA_DIR") or BACKEND / "data")
    path.mkdir(parents=True, exist_ok=True)
    return path


def db_path() -> Path:
    return data_dir() / "app.db"


def day_dir(day_id: str) -> Path:
    """The day's folder: photos/<person>/, selfies/, people.json and out/, as the pipeline expects."""
    return data_dir() / "days" / day_id


def connect() -> sqlite3.Connection:
    conn = sqlite3.connect(db_path())
    conn.row_factory = sqlite3.Row
    return conn


def init() -> None:
    """At startup: create the SQLite tables (local), or check the Supabase settings (supabase)."""
    if supabase():
        import store_pg

        store_pg.check_config()
        return
    with connect() as conn:
        conn.executescript(SCHEMA)
        add_missing_columns(conn)
    conn.close()


# Columns added after the first release, for app.db files made before them: (table, column, type).
LATER_COLUMNS = [("photos", "faces", "TEXT"),   # faces found at upload, JSON; NULL: not looked at
                 ("days", "episode_genre", "TEXT")]   # the episode's narrator (days.episode_genre)


def add_missing_columns(conn: sqlite3.Connection) -> None:
    for table, column, kind in LATER_COLUMNS:
        if column not in {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {kind}")


def now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


class Conflict(Exception):
    """A unique rule in the database refused a write (Postgres only): .constraint names it."""

    def __init__(self, constraint: str):
        super().__init__(constraint)
        self.constraint = constraint


def repo():
    """The repository for the current backend, as a context manager (one connection)."""
    if supabase():
        import store_pg

        return store_pg.PgRepo()
    return SqliteRepo()


class SqliteRepo:
    """The local backend's database. Rows come back as plain dicts, the same shapes as store_pg.PgRepo's:
    day {id, name, date, genre, host_person, host_user, invite_token}; person {id, name, pronouns, color, selfie
    (day-relative path or None), consent, user_id}; photo {id, day_id, person_id, file, taken_at (ISO string with the
    photo's own offset, or None), lat, lng}; job {id, day_id, status, progress (dict), error, created_at, updated_at}.
    Logins don't exist here: host_user, invite_token and user_id are always None."""

    def __enter__(self):
        self.conn = connect()
        return self

    def __exit__(self, *exc):
        self.conn.close()

    @contextmanager
    def tx(self):
        with self.conn:   # commits, or rolls back on an exception
            yield self

    def ping(self) -> None:
        self.conn.execute("SELECT 1 FROM days LIMIT 1")

    # ---------------------------------------------------------------- days
    def day(self, day_id: str) -> dict | None:
        row = self.conn.execute("SELECT * FROM days WHERE id = ?", (day_id,)).fetchone()
        if row is None:
            return None
        return {"id": row["id"], "name": row["name"], "date": row["date"], "genre": row["genre"],
                "host_person": row["host_person"], "host_user": None, "invite_token": None,
                "episode_genre": row["episode_genre"]}

    def insert_day(self, day_id, name, date, genre, host_person=None, host_user=None, invite_token=None) -> None:
        self.conn.execute("INSERT INTO days (id, name, date, host_person, genre, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                          (day_id, name, date, host_person, genre, now()))

    def update_day(self, day_id: str, **changes) -> None:
        """name, date, genre, host_person, episode_genre."""
        self.conn.execute(f"UPDATE days SET {', '.join(f'{k} = ?' for k in changes)} WHERE id = ?", (*changes.values(), day_id))

    def lock_day(self, day_id: str) -> None:
        """Postgres locks the day's row until the transaction ends; here the API's process locks do that (days.delete_day)."""

    def delete_day(self, day_id: str) -> None:
        """The day and its people, photos and jobs (SQLite has no foreign keys here, so each table by hand)."""
        for table in ("photos", "people", "jobs"):
            self.conn.execute(f"DELETE FROM {table} WHERE day_id = ?", (day_id,))
        self.conn.execute("DELETE FROM days WHERE id = ?", (day_id,))

    def all_days(self) -> list[dict]:
        """Every day, newest date first (days.my_days: no logins here, so everyone may open every day). Same keys as
        PgRepo.user_days; is_host None: the browser remembers that (frontend/src/me.ts)."""
        rows = self.conn.execute("SELECT id, name, date, genre, episode_genre, EXISTS (SELECT 1 FROM jobs j WHERE j.day_id = days.id "
                                 "AND j.status = 'done') AS built_job FROM days ORDER BY date DESC, created_at DESC, rowid DESC")
        return [{"id": r["id"], "name": r["name"], "date": r["date"], "genre": r["genre"], "is_host": None,
                 "episode_genre": r["episode_genre"], "built_job": bool(r["built_job"])} for r in rows]

    # ---------------------------------------------------------------- people
    @staticmethod
    def _person(row) -> dict:
        return {"id": row["id"], "name": row["name"], "pronouns": row["pronouns"], "color": row["color"],
                "selfie": row["selfie"], "consent": bool(row["consent"]), "user_id": None}

    def people(self, day_id: str) -> list[dict]:
        """In the order they joined."""
        return [self._person(r) for r in self.conn.execute("SELECT * FROM people WHERE day_id = ? ORDER BY rowid", (day_id,))]

    def person(self, day_id: str, person_id: str) -> dict | None:
        row = self.conn.execute("SELECT * FROM people WHERE day_id = ? AND id = ?", (day_id, person_id)).fetchone()
        return None if row is None else self._person(row)

    def person_of_user(self, day_id: str, user_id: str | None) -> dict | None:
        return None

    def color_holder(self, day_id: str, color: str) -> str | None:
        """The name of whoever has this colour in the day."""
        row = self.conn.execute("SELECT name FROM people WHERE day_id = ? AND color = ?", (day_id, color)).fetchone()
        return None if row is None else row["name"]

    def insert_person(self, day_id, person_id, name, pronouns, color, selfie, consent, user_id=None) -> None:
        self.conn.execute(
            "INSERT INTO people (id, day_id, name, pronouns, color, selfie, consent, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (person_id, day_id, name, pronouns, color, selfie, int(consent), now()),
        )

    def delete_person(self, day_id: str, person_id: str) -> None:
        """The person and their photos' rows (no foreign keys here, so both by hand). days.remove_person."""
        self.conn.execute("DELETE FROM photos WHERE day_id = ? AND person_id = ?", (day_id, person_id))
        self.conn.execute("DELETE FROM people WHERE day_id = ? AND id = ?", (day_id, person_id))

    # ---------------------------------------------------------------- photos
    @staticmethod
    def _photo(row) -> dict:
        return {"id": row["id"], "day_id": row["day_id"], "person_id": row["person_id"], "file": row["file"],
                "taken_at": row["taken_at"], "lat": row["lat"], "lng": row["lng"]}

    def photo_counts(self, day_id: str) -> dict[str, int]:
        return dict(self.conn.execute("SELECT person_id, COUNT(*) FROM photos WHERE day_id = ? GROUP BY person_id", (day_id,)).fetchall())

    def photos(self, day_id: str, person: str | None = None) -> list[dict]:
        sql, args = "SELECT * FROM photos WHERE day_id = ?", [day_id]
        if person:
            sql += " AND person_id = ?"
            args.append(person)
        return [self._photo(r) for r in self.conn.execute(sql, args)]

    def photo(self, day_id: str, photo_id: str) -> dict | None:
        row = self.conn.execute("SELECT * FROM photos WHERE day_id = ? AND id = ?", (day_id, photo_id)).fetchone()
        return None if row is None else self._photo(row)

    def photo_ids(self, day_id: str, person_id: str) -> set[str]:
        return {r["id"] for r in self.conn.execute("SELECT id FROM photos WHERE day_id = ? AND person_id = ?", (day_id, person_id))}

    def has_photo_hash(self, day_id: str, hashes) -> bool:
        """Postgres only: the local backend finds duplicates by comparing the files (days.py)."""
        return False

    def insert_photo(self, day_id, photo_id, person_id, file, taken_at: dt.datetime | None, lat, lng, sha256=None,
                     faces: list | None = None) -> None:
        """faces: what services.faces found at upload ([] for none), or None when nobody looked (days.upload_photos)."""
        self.conn.execute(
            "INSERT INTO photos (id, day_id, person_id, file, taken_at, lat, lng, created_at, faces) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (photo_id, day_id, person_id, file, taken_at.isoformat() if taken_at else None, lat, lng, now(),
             None if faces is None else json.dumps(faces)),
        )

    def photo_faces(self, day_id: str) -> dict[str, list]:
        """{file: faces} of the day's photos that have faces stored from upload (never in the photo rows: the browser
        doesn't get them). The build's faces.json (dayfolder.write_faces_json)."""
        rows = self.conn.execute("SELECT file, faces FROM photos WHERE day_id = ? AND faces IS NOT NULL", (day_id,))
        return {r["file"]: json.loads(r["faces"]) for r in rows}

    # ---------------------------------------------------------------- jobs
    @staticmethod
    def _job(row) -> dict:
        return {"id": row["id"], "day_id": row["day_id"], "status": row["status"], "progress": json.loads(row["progress"] or "{}"),
                "error": row["error"], "created_at": row["created_at"], "updated_at": row["updated_at"]}

    def latest_job(self, day_id: str, status: str | None = None) -> dict | None:
        sql, args = "SELECT * FROM jobs WHERE day_id = ?", [day_id]
        if status:
            sql += " AND status = ?"
            args.append(status)
        row = self.conn.execute(sql + " ORDER BY created_at DESC, rowid DESC LIMIT 1", args).fetchone()
        return None if row is None else self._job(row)

    def job(self, job_id: str) -> dict | None:
        row = self.conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
        return None if row is None else self._job(row)

    def active_jobs(self) -> list[dict]:
        return [self._job(r) for r in self.conn.execute("SELECT * FROM jobs WHERE status IN ('queued', 'running')")]

    def insert_job(self, job_id: str, day_id: str, progress: dict) -> None:
        self.conn.execute("INSERT INTO jobs (id, day_id, kind, status, progress, error, created_at, updated_at) "
                          "VALUES (?, ?, 'build', 'queued', ?, NULL, ?, ?)", (job_id, day_id, json.dumps(progress), now(), now()))

    def update_job(self, job_id: str, progress: dict, status: str | None = None, error: str | None = None) -> None:
        sets, args = ["progress = ?", "updated_at = ?"], [json.dumps(progress), now()]
        if status:
            sets.append("status = ?"); args.append(status)
        if error is not None:
            sets.append("error = ?"); args.append(error)
        self.conn.execute(f"UPDATE jobs SET {', '.join(sets)} WHERE id = ?", (*args, job_id))
