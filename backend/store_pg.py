"""The Supabase backend's database: Postgres through psycopg 3, plain SQL, real transactions.

Schema: supabase/migrations/. The connection string is DATABASE_URL: locally the CLI's ("npx supabase@3.1.0 status"),
for `lore` the Supavisor pooler URL. The role (postgres) owns the tables and so bypasses RLS on purpose: the browser
never talks to the database, only this API does.

Rows come back in the same plain-dict shapes as store.SqliteRepo's, so the routes don't care which backend runs:
- people in the order they joined (people.seq, SQLite's rowid before);
- a photo's taken_at as the ISO string the local backend stores: the instant (taken_at) shown in the photo's own UTC
  offset (taken_offset_min), e.g. "2026-07-18T09:20:31+02:00", or without an offset when the camera gave none;
- paths relative to the day ("photos/ben/a.jpg", "selfies/ben.jpg"); in the database they are bucket paths
  ("<day>/photos/ben/a.jpg").
"""
import datetime as dt
import os
from contextlib import contextmanager

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

import store

REQUIRED = ("DATABASE_URL", "SUPABASE_URL", "SUPABASE_SECRET_KEY")


def check_config() -> None:
    missing = [k for k in REQUIRED if not os.environ.get(k)]
    if missing:
        raise RuntimeError(f"REMEMBER_WHEN_BACKEND=supabase needs {', '.join(missing)}.")


def connect() -> psycopg.Connection:
    # prepare_threshold=None: no server-side prepared statements, which Supavisor's transaction mode doesn't keep.
    return psycopg.connect(os.environ["DATABASE_URL"], autocommit=True, row_factory=dict_row, prepare_threshold=None,
                           connect_timeout=10)


def _rel(day_id: str, path: str | None) -> str | None:
    """A bucket path ("<day>/selfies/x.jpg") as the day-relative path the API uses ("selfies/x.jpg")."""
    if path is None:
        return None
    prefix = f"{day_id}/"
    return path[len(prefix):] if path.startswith(prefix) else path


def _iso(value) -> str | None:
    return value.isoformat() if value is not None else None


def taken_parts(t: dt.datetime | None) -> tuple[dt.datetime | None, int | None]:
    """A photo's time (from EXIF) as (instant, offset in minutes). A time without an offset is stored as if it were UTC,
    with no offset, so it comes back unchanged."""
    if t is None:
        return None, None
    off = t.utcoffset()
    if off is None:
        return t.replace(tzinfo=dt.timezone.utc), None
    return t, int(off.total_seconds() // 60)


def taken_string(t: dt.datetime | None, offset_min: int | None) -> str | None:
    """The reverse of taken_parts, as the ISO string the local backend stores (datetime.isoformat())."""
    if t is None:
        return None
    if offset_min is None:
        return t.astimezone(dt.timezone.utc).replace(tzinfo=None).isoformat()
    return t.astimezone(dt.timezone(dt.timedelta(minutes=offset_min))).isoformat()


class PgRepo:
    """store.SqliteRepo's methods on Postgres (see there for the row shapes), plus the login columns."""

    def __enter__(self):
        self.conn = connect()
        return self

    def __exit__(self, *exc):
        self.conn.close()

    @contextmanager
    def tx(self):
        try:
            with self.conn.transaction():
                yield self
        except psycopg.errors.UniqueViolation as exc:
            raise store.Conflict(exc.diag.constraint_name or "") from exc

    # Results in binary: Supabase sets extra_float_digits = 0, so as text a double loses its last digits (a photo's
    # longitude -74.00678888888889 would come back as -74.0067888888889, unlike the local backend's).
    def _one(self, sql, args=()):
        return self.conn.execute(sql, args, binary=True).fetchone()

    def _all(self, sql, args=()):
        return self.conn.execute(sql, args, binary=True).fetchall()

    def ping(self) -> None:
        self._one("SELECT 1 FROM days LIMIT 1")

    # ---------------------------------------------------------------- days
    def day(self, day_id: str) -> dict | None:
        row = self._one("SELECT id, name, date, genre, episode_genre, host_person, host_user, invite_token FROM days "
                        "WHERE id = %s", (day_id,))
        if row is None:
            return None
        return {**row, "date": row["date"].isoformat(), "host_user": str(row["host_user"])}

    def insert_day(self, day_id, name, date, genre, host_person=None, host_user=None, invite_token=None) -> None:
        self.conn.execute("INSERT INTO days (id, name, date, genre, host_person, host_user, invite_token) "
                          "VALUES (%s, %s, %s, %s, %s, %s, %s)", (day_id, name, date, genre, host_person, host_user, invite_token))

    def lock_day(self, day_id: str) -> None:
        """Lock the day's row until the transaction ends (days.delete_day). A build's new jobs row needs a key-share lock
        on it (the foreign key), so no build can be queued between the "is it building?" check and the delete."""
        self._one("SELECT 1 FROM days WHERE id = %s FOR UPDATE", (day_id,))

    def update_day(self, day_id: str, **changes) -> None:
        allowed = {"name", "date", "genre", "episode_genre", "host_person"}
        assert set(changes) <= allowed, changes
        sets = ", ".join(f"{k} = %s" for k in changes)
        self.conn.execute(f"UPDATE days SET {sets} WHERE id = %s", (*changes.values(), day_id))

    # ---------------------------------------------------------------- people
    @staticmethod
    def _person(row) -> dict:
        return {"id": row["id"], "name": row["name"], "pronouns": row["pronouns"], "color": row["color"],
                "selfie": _rel(row["day_id"], row["selfie_path"]), "consent": row["face_consent"],
                "user_id": str(row["user_id"]) if row["user_id"] else None}

    def people(self, day_id: str) -> list[dict]:
        return [self._person(r) for r in self._all("SELECT * FROM people WHERE day_id = %s ORDER BY seq", (day_id,))]

    def person(self, day_id: str, person_id: str) -> dict | None:
        row = self._one("SELECT * FROM people WHERE day_id = %s AND id = %s", (day_id, person_id))
        return None if row is None else self._person(row)

    def person_of_user(self, day_id: str, user_id: str | None) -> dict | None:
        if not user_id:
            return None
        row = self._one("SELECT * FROM people WHERE day_id = %s AND user_id = %s", (day_id, user_id))
        return None if row is None else self._person(row)

    def color_holder(self, day_id: str, color: str) -> str | None:
        row = self._one("SELECT name FROM people WHERE day_id = %s AND color = %s", (day_id, color))
        return None if row is None else row["name"]

    def insert_person(self, day_id, person_id, name, pronouns, color, selfie, consent, user_id=None) -> None:
        self.conn.execute(
            "INSERT INTO people (day_id, id, user_id, name, pronouns, color, selfie_path, face_consent) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
            (day_id, person_id, user_id, name, pronouns, color, f"{day_id}/{selfie}" if selfie else None, bool(consent)),
        )

    def delete_person(self, day_id: str, person_id: str) -> None:
        """The person and (by the photos' "on delete cascade" to people) their photos' rows; days.host_person would be
        set to null by its foreign key, but days.remove_person never removes the host's person. Files: the caller."""
        self.conn.execute("DELETE FROM people WHERE day_id = %s AND id = %s", (day_id, person_id))

    # ---------------------------------------------------------------- photos
    # every column but faces (embeddings, about 1 kB per face): only photo_faces reads those
    PHOTO = "day_id, id, person_id, path, taken_at, taken_offset_min, lat, lng"

    @staticmethod
    def _photo(row) -> dict:
        return {"id": row["id"], "day_id": row["day_id"], "person_id": row["person_id"], "file": _rel(row["day_id"], row["path"]),
                "taken_at": taken_string(row["taken_at"], row["taken_offset_min"]), "lat": row["lat"], "lng": row["lng"]}

    def photo_counts(self, day_id: str) -> dict[str, int]:
        rows = self._all("SELECT person_id, count(*) AS n FROM photos WHERE day_id = %s GROUP BY person_id", (day_id,))
        return {r["person_id"]: r["n"] for r in rows}

    def photos(self, day_id: str, person: str | None = None) -> list[dict]:
        sql, args = f"SELECT {self.PHOTO} FROM photos WHERE day_id = %s", [day_id]
        if person:
            sql += " AND person_id = %s"
            args.append(person)
        return [self._photo(r) for r in self._all(sql + " ORDER BY created_at, id", args)]

    def photo(self, day_id: str, photo_id: str) -> dict | None:
        row = self._one(f"SELECT {self.PHOTO} FROM photos WHERE day_id = %s AND id = %s", (day_id, photo_id))
        return None if row is None else self._photo(row)

    def photo_ids(self, day_id: str, person_id: str) -> set[str]:
        return {r["id"] for r in self._all("SELECT id FROM photos WHERE day_id = %s AND person_id = %s", (day_id, person_id))}

    def has_photo_hash(self, day_id: str, hashes) -> bool:
        """A photo in the day whose stored file has one of these SHA-256s (unique per day)."""
        return self._one("SELECT 1 FROM photos WHERE day_id = %s AND sha256 = ANY(%s)", (day_id, list(hashes))) is not None

    def insert_photo(self, day_id, photo_id, person_id, file, taken_at: dt.datetime | None, lat, lng, sha256=None,
                     faces: list | None = None) -> None:
        instant, offset = taken_parts(taken_at)
        self.conn.execute(
            "INSERT INTO photos (day_id, id, person_id, path, taken_at, taken_offset_min, lat, lng, sha256, faces) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
            (day_id, photo_id, person_id, f"{day_id}/{file}", instant, offset, lat, lng, sha256,
             None if faces is None else Jsonb(faces)),
        )

    def photo_faces(self, day_id: str) -> dict[str, list]:
        """{file: faces} of the photos with faces stored from upload. Same as SqliteRepo.photo_faces."""
        rows = self._all("SELECT path, faces FROM photos WHERE day_id = %s AND faces IS NOT NULL", (day_id,))
        return {_rel(day_id, r["path"]): r["faces"] for r in rows}

    # ---------------------------------------------------------------- jobs
    @staticmethod
    def _job(row) -> dict:
        return {"id": row["id"], "day_id": row["day_id"], "status": row["status"], "progress": row["progress"] or {},
                "error": row["error"], "created_at": _iso(row["created_at"]), "updated_at": _iso(row["updated_at"])}

    def latest_job(self, day_id: str, status: str | None = None) -> dict | None:
        sql, args = "SELECT * FROM jobs WHERE day_id = %s", [day_id]
        if status:
            sql += " AND status = %s"
            args.append(status)
        row = self._one(sql + " ORDER BY created_at DESC, id DESC LIMIT 1", args)
        return None if row is None else self._job(row)

    def job(self, job_id: str) -> dict | None:
        row = self._one("SELECT * FROM jobs WHERE id = %s", (job_id,))
        return None if row is None else self._job(row)

    def active_jobs(self) -> list[dict]:
        return [self._job(r) for r in self._all("SELECT * FROM jobs WHERE status IN ('queued', 'running')")]

    def stale_jobs(self, seconds: int, day_id: str | None = None) -> list[dict]:
        """Queued or running jobs whose updated_at is older than seconds (no heartbeat: their API instance is gone;
        jobs.recover), locked until the transaction ends. Postgres only: the local backend has one server."""
        sql = ("SELECT * FROM jobs WHERE status IN ('queued', 'running') AND updated_at < now() - %s * interval '1 second'"
               + (" AND day_id = %s" if day_id else "") + " FOR UPDATE SKIP LOCKED")
        return [self._job(r) for r in self._all(sql, (seconds, day_id) if day_id else (seconds,))]

    def touch_job(self, job_id: str) -> None:
        """The heartbeat of a job this instance is running (jobs.heartbeat)."""
        self.conn.execute("UPDATE jobs SET updated_at = now() WHERE id = %s AND status IN ('queued', 'running')", (job_id,))

    def insert_job(self, job_id: str, day_id: str, progress: dict) -> None:
        self.conn.execute("INSERT INTO jobs (id, day_id, kind, status, progress) VALUES (%s, %s, 'build', 'queued', %s)",
                          (job_id, day_id, Jsonb(progress)))

    def update_job(self, job_id: str, progress: dict, status: str | None = None, error: str | None = None) -> None:
        sets, args = ["progress = %s", "updated_at = now()"], [Jsonb(progress)]
        if status:
            sets.append("status = %s"); args.append(status)
        if error is not None:
            sets.append("error = %s"); args.append(error)
        self.conn.execute(f"UPDATE jobs SET {', '.join(sets)} WHERE id = %s", (*args, job_id))

    # ---------------------------------------------------------------- paid builds per login (jobs.py)
    def paid_builds(self, user_id: str) -> dict:
        """{used, unlimited} of this login; {0, False} before its first paid build."""
        row = self._one("SELECT used, unlimited FROM paid_builds WHERE user_id = %s", (user_id,))
        return {"used": row["used"], "unlimited": row["unlimited"]} if row else {"used": 0, "unlimited": False}

    def take_paid_build(self, user_id: str, limit: int) -> dict | None:
        """Counts one paid build for this login if it has one left (used < limit, or unlimited), in one statement, so
        two starts at the same moment can't both take the last one. Call inside tx(), with the job's insert. Returns
        {used, unlimited} after counting, or None when none is left (nothing changed)."""
        row = self._one(
            "INSERT INTO paid_builds AS p (user_id, used) SELECT %(u)s, 1 WHERE %(limit)s > 0 "
            "ON CONFLICT (user_id) DO UPDATE SET used = p.used + 1, updated_at = now() "
            "WHERE p.unlimited OR p.used < %(limit)s RETURNING used, unlimited", {"u": user_id, "limit": limit})
        return {"used": row["used"], "unlimited": row["unlimited"]} if row else None

    def give_back_paid_build(self, user_id: str) -> None:
        """A paid build that spent nothing (jobs.run_job) doesn't count."""
        self.conn.execute("UPDATE paid_builds SET used = greatest(used - 1, 0), updated_at = now() WHERE user_id = %s",
                          (user_id,))

    # ---------------------------------------------------------------- a login's days
    def user_days(self, user_id: str) -> list[dict]:
        """The days this login hosts or has a person in, newest date first: {id, name, date, genre, episode_genre,
        is_host, built_job} (built_job: an app build finished; days.my_days also counts an episode file)."""
        rows = self._all(
            "SELECT d.id, d.name, d.date, d.genre, d.episode_genre, d.host_user = %(u)s AS is_host, "
            "EXISTS (SELECT 1 FROM jobs j WHERE j.day_id = d.id AND j.status = 'done') AS built_job "
            "FROM days d WHERE d.host_user = %(u)s "
            "OR EXISTS (SELECT 1 FROM people p WHERE p.day_id = d.id AND p.user_id = %(u)s) "
            "ORDER BY d.date DESC, d.created_at DESC", {"u": user_id})
        return [{**r, "date": r["date"].isoformat()} for r in rows]

    def user_is_anonymous(self, user_id: str) -> bool | None:
        """Whether the Auth user is anonymous now (None: no such user). A token keeps the is_anonymous it was issued
        with for up to an hour, also after its user linked Google, so the merge asks the database as well."""
        row = self._one("SELECT is_anonymous FROM auth.users WHERE id = %s", (user_id,))
        return None if row is None else bool(row["is_anonymous"])

    def merge_user(self, from_user: str, to_user: str) -> dict:
        """Moves from_user's days to to_user (days.merge_logins; call inside tx()). Their people rows get to_user as
        login, and the days they host get to_user as host. In a day where to_user already has a person, to_user's
        person stays theirs and from_user's stays in the day without a login (one person per login and day).
        Returns {days, people, hosted, unlinked}: the day ids touched, and how many rows each step changed."""
        unlinked = [r["day_id"] for r in self._all(
            "UPDATE people SET user_id = NULL WHERE user_id = %(f)s "
            "AND day_id IN (SELECT day_id FROM people WHERE user_id = %(t)s) RETURNING day_id",
            {"f": from_user, "t": to_user})]
        people = [r["day_id"] for r in self._all(
            "UPDATE people SET user_id = %(t)s WHERE user_id = %(f)s RETURNING day_id", {"f": from_user, "t": to_user})]
        hosted = [r["id"] for r in self._all(
            "UPDATE days SET host_user = %(t)s WHERE host_user = %(f)s RETURNING id", {"f": from_user, "t": to_user})]
        return {"days": sorted({*unlinked, *people, *hosted}), "people": len(people), "hosted": len(hosted),
                "unlinked": sorted(unlinked)}

    # ---------------------------------------------------------------- tests and tools
    def user_exists(self, user_id: str) -> bool:
        """A Supabase Auth user with this id (tools/move_day.py checks --host-user)."""
        return self._one("SELECT 1 FROM auth.users WHERE id = %s", (user_id,)) is not None

    def give_day(self, day_id: str, user_id: str) -> dict:
        """cli.py give-day (call inside tx()): user_id becomes the day's host (days.host_user), and the host person
        (days.host_person) gets user_id as its login. Only the two login columns change: names, pronouns, colours and
        order stay, so people.json (and the cached build keyed by it) stays the same. Raises LookupError for an unknown
        day, ValueError when user_id already has another person in the day (one person per login and day). Returns
        what it was before: {host_user, host_person, person_user}."""
        d = self._one("SELECT host_user, host_person FROM days WHERE id = %s FOR UPDATE", (day_id,))
        if d is None:
            raise LookupError(day_id)
        other = self._one("SELECT id FROM people WHERE day_id = %s AND user_id = %s", (day_id, user_id))
        if other is not None and other["id"] != d["host_person"]:
            raise ValueError(f"That login is already {other['id']!r} in {day_id}, not the host person "
                             f"{d['host_person']!r}. Nothing was changed.")
        person_user = None
        if d["host_person"]:
            row = self._one("SELECT user_id FROM people WHERE day_id = %s AND id = %s FOR UPDATE", (day_id, d["host_person"]))
            person_user = str(row["user_id"]) if row and row["user_id"] else None
            self.conn.execute("UPDATE people SET user_id = %s WHERE day_id = %s AND id = %s", (user_id, day_id, d["host_person"]))
        self.conn.execute("UPDATE days SET host_user = %s WHERE id = %s", (user_id, day_id))
        return {"host_user": str(d["host_user"]), "host_person": d["host_person"], "person_user": person_user}

    def delete_day(self, day_id: str) -> None:
        """The day and (by the migration's "on delete cascade") its people, photos and jobs. Its files in Storage stay:
        files.SupabaseFiles.delete_day. Used by days.delete_day (the Room's "Delete day") and to undo a failed move."""
        self.conn.execute("DELETE FROM days WHERE id = %s", (day_id,))
