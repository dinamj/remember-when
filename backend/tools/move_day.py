"""Move a day from the local backend (SQLite and its day folder) into Supabase, with the same day id (step 5).
Run it through the CLI, with the Supabase settings in the environment or the repo's .env:

    .venv/bin/python backend/cli.py move <day id> --host-user <Supabase auth user id>

What goes over:
- the day row (name, date, genre) with a new invite token; host_user is --host-user;
- the people (names, pronouns, colours, face consent, in joining order); the local host person gets --host-user as
  their login, the others none (they can't sign in as that person);
- the photos' rows as the local API returns them (time with its own UTC offset, GPS) plus the SHA-256 of the stored
  file, and the files exactly as stored: no shrinking, because the cached descriptions are keyed by their bytes;
- the selfies, the 640 px copies for the player, and the whole out/ folder (every cached Gemini result) to the
  builds bucket. Not: the local jobs rows (the day counts as built through its episode file) or out/thumbs/ (the
  local ?w= copies).

How it stays free: the build on Supabase writes people.json from the rows in one layout (dayfolder.people_json_text),
and the pipeline's day-inputs key hashes that file's text. A day whose people.json local mode rewrote (indented, after
someone joined in the app) would then count its cached script and awards as calls. So before anything is uploaded the
day is staged in a temporary folder exactly as a Supabase build will download it, and estimated there. If that costs
more than the local day does, run-day runs on the staged folder with Gemini blocked (free: every description and
venue is cached, so it only rewrites day.json, day-inputs.json and the layouts) and the day is estimated again. If it
still costs more, a cached result would really be asked for again: the move stops and nothing is created.

Safety: refuses a day id that Supabase already has (or has files for), an unknown host user, duplicate photos
(Supabase allows each photo once per day) and files the buckets don't take. The rows go in first, in one
transaction, which claims the id; then the files go up; then the day is downloaded from Supabase again and
estimated, and must cost what the staged folder did. If anything fails after the claim (Ctrl+C included), the day's
rows and every file under its id are deleted again.
"""
import datetime as dt
import hashlib
import secrets
import shutil
import tempfile
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import dayfolder
import files as storage
import store

# The buckets' limits (supabase/migrations/20261128164011_schema_and_buckets.sql)
PHOTO_LIMIT = 5 * 1024 * 1024
OUT_LIMIT = 20 * 1024 * 1024


class Refused(Exception):
    """The move didn't start, or was undone: nothing of the day is left in Supabase."""


def usd(x: float) -> str:
    return f"${x:.2f}" if x == 0 or x >= 0.1 else f"${x:.3f}"


def costs(est: dict | None) -> str:
    if est is None:
        return "no photos"
    paid = [f"{s['key']} {s['calls']} call{'s' if s['calls'] != 1 else ''}" for s in est["steps"] if s["paid"] and not s["cached"]]
    return usd(est["total"]) + (f" ({', '.join(paid)})" if paid else "")


def estimate(folder: Path, genre: str) -> dict | None:
    """services.build.estimate with Gemini blocked (it makes no call anyway), or None for a day without photos."""
    from services import build, gemini

    with gemini.paid_calls_blocked():
        try:
            return build.estimate(folder, [genre])
        except build.NoPhotos:
            return None


def total(est: dict | None) -> float:
    return 0.0 if est is None else est["total"]


def read_local(day_id: str) -> tuple[dict, list[dict], list[dict], Path]:
    if not store.db_path().is_file():
        raise Refused(f"No local database at {store.db_path()}.")
    with store.SqliteRepo() as r:
        day = r.day(day_id)
        if day is None:
            raise Refused(f"No local day with id {day_id!r} in {store.db_path()}.")
        people, photos = r.people(day_id), r.photos(day_id)
    folder = store.day_dir(day_id)
    if not folder.is_dir():
        raise Refused(f"No day folder at {folder}.")
    return day, people, photos, folder


def check_files(folder: Path, people: list[dict], photos: list[dict]) -> tuple[dict[str, str], list[str]]:
    """The photos' SHA-256s by photo id, and notes on files the move leaves behind. Refuses what Supabase wouldn't
    take: missing files, paths outside the day, files over the buckets' limits, duplicate photos, out/ files of a kind
    the builds bucket doesn't take."""
    problems, notes, hashes, seen = [], [], {}, {}
    for p in photos:
        rel = p["file"]
        path = folder / rel
        if not storage.safe_rel(rel) or not rel.startswith(f"photos/{p['person_id']}/"):
            problems.append(f"{rel}: not a photo path inside the day")
        elif not path.is_file():
            problems.append(f"{rel}: in the database but not in the folder")
        elif path.stat().st_size > PHOTO_LIMIT:
            problems.append(f"{rel}: {path.stat().st_size / 1e6:.1f} MB, over the photos bucket's 5 MB")
        else:
            h = hashlib.sha256(path.read_bytes()).hexdigest()
            if h in seen:
                problems.append(f"{rel}: the same file as {seen[h]} (Supabase keeps each photo once per day)")
            seen[h], hashes[p["id"]] = rel, h
    for p in people:
        if p["selfie"]:
            path = folder / p["selfie"]
            if not storage.safe_rel(p["selfie"]) or not path.is_file():
                problems.append(f"{p['selfie']}: {p['name']}'s selfie is missing")
            elif path.stat().st_size > PHOTO_LIMIT:
                problems.append(f"{p['selfie']}: over the photos bucket's 5 MB")
    for rel in dayfolder.out_files(folder):
        try:
            dayfolder.content_type(rel)
        except ValueError as exc:
            problems.append(str(exc))
            continue
        if (folder / rel).stat().st_size > OUT_LIMIT:
            problems.append(f"{rel}: over the builds bucket's 20 MB")
    if problems:
        raise Refused("Can't move this day:\n  " + "\n  ".join(problems))

    # what a Supabase build wouldn't see (the staged estimate shows whether it matters)
    known = {p["file"] for p in photos}
    ids = {p["id"] for p in people}
    extra = [f.relative_to(folder).as_posix() for f in sorted((folder / "photos").glob("*/*"))
             if f.suffix.lower() in (".jpg", ".jpeg") and f.relative_to(folder).as_posix() not in known]
    if extra:
        notes.append(f"{len(extra)} photo files without a row stay behind: {', '.join(extra[:5])}{' ...' if len(extra) > 5 else ''}")
    folders = [d.name for d in sorted((folder / "photos").iterdir()) if d.is_dir() and d.name not in ids]
    if folders:
        notes.append(f"photo folders of people not in the day stay behind: {', '.join(folders)}")
    selfies = {p["selfie"] for p in people if p["selfie"]}
    stray = [f"selfies/{f.name}" for f in sorted((folder / "selfies").glob("*.jpg"))
             if f"selfies/{f.name}" not in selfies] if (folder / "selfies").is_dir() else []
    if stray:
        notes.append(f"selfies without a person's consent or row stay behind: {', '.join(stray)}")
    return hashes, notes


def stage(folder: Path, staged: Path, people: list[dict], photos: list[dict], faces: dict | None = None) -> None:
    """The day as dayfolder.pull will download it from Supabase: the photos with a row, the selfies in the rows, a
    photos/<person>/ folder for everyone, people.json from the rows (people_json_text), faces.json (the faces found at
    upload: {file: faces}, from the rows) and out/ (dayfolder.out_files)."""
    (staged / "photos").mkdir(parents=True)
    (staged / "selfies").mkdir()
    for p in people:
        (staged / "photos" / p["id"]).mkdir()
    rels = [p["file"] for p in photos] + [p["selfie"] for p in people if p["selfie"]] + list(dayfolder.out_files(folder))
    for rel in rels:
        (staged / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(folder / rel, staged / rel)
    (staged / "people.json").write_text(dayfolder.people_json_text(people))
    dayfolder.write_faces_json(staged, faces or {})


def refresh_inputs(staged: Path) -> None:
    """run-day on the staged folder with Gemini blocked: rewrites out/day-inputs.json (and day.json, the layouts) for
    this people.json. Free only if every description and venue is cached; otherwise PaidCallBlocked stops it."""
    from services import gemini, run_day

    failed = []
    with gemini.paid_calls_blocked():
        run_day.run(staged, None, on_step=lambda key, status, info: failed.extend(info.get("failed") or []))
    if failed:
        raise Refused(f"run-day failed on the staged day: {failed[0]}. Nothing was moved.")


def check_target(r, fs, day_id: str, host_user: str) -> None:
    """Supabase has no day with this id, no files under it, and has the host user."""
    if r.day(day_id) is not None:
        raise Refused(f"Supabase already has a day {day_id!r}. Nothing was moved.")
    if not r.user_exists(host_user):
        raise Refused(f"No Supabase user {host_user}. Nothing was moved.")
    left = {rel for top in ("photos", "selfies", "thumbs", "out") for rel in fs.list(day_id, top)}
    if left:
        raise Refused(f"Supabase Storage already has {len(left)} files under {day_id}/ (from an earlier try?). "
                      "Nothing was moved.")


def move(day_id: str, host_user: str, say=print) -> dict | None:
    """Move the local day into Supabase (see the module docstring). Needs store.supabase() (cli.supabase_env). Returns
    the estimate of the moved day as a Supabase build sees it, or None for a day without photos. Raises Refused."""
    import days
    import store_pg
    from services import gemini

    if not store.supabase():
        raise RuntimeError("move needs the Supabase backend (cli.py supabase_env)")
    try:
        host_user = str(uuid.UUID(host_user))
    except ValueError:
        raise Refused(f"--host-user must be a Supabase auth user id (a UUID), not {host_user!r}.")
    day, people, photos, folder = read_local(day_id)
    with store.SqliteRepo() as r:
        faces = r.photo_faces(day_id)   # found at upload; they move with the rows
    if day["genre"] not in days.GENRES:
        raise Refused(f"The day's genre {day['genre']!r} isn't one of {', '.join(days.GENRES)}.")
    hashes, notes = check_files(folder, people, photos)
    fs = storage.SupabaseFiles()
    for n in notes:
        say("note:", n)
    host_person = day["host_person"] if any(p["id"] == day["host_person"] for p in people) else None
    if host_person is None:
        say("note: the day has no host person, so the host user gets no person in it (they can join with the invite link)")

    with store_pg.PgRepo() as r:   # before the slow part
        check_target(r, fs, day_id, host_user)

    work = store.data_dir() / "work"
    work.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix=f"move-{day_id}-", dir=work))
    claimed = False
    try:
        # 1. the cost on Supabase must not exceed the cost here; checked before anything is created
        dayfolder.write_faces_json(folder, faces)   # as a local build sees it (dayfolder.Workdir)
        local_est = estimate(folder, day["genre"])
        staged = tmp / "staged" / day_id   # named as the day folder (out/script/review.html shows the name)
        stage(folder, staged, people, photos, faces)
        staged_est = estimate(staged, day["genre"])
        say(f"Estimate here: {costs(local_est)}; as Supabase will download it: {costs(staged_est)}")
        if total(staged_est) > total(local_est):
            say("Refreshing the day's inputs for the people.json layout Supabase writes (run-day, Gemini blocked)...")
            try:
                refresh_inputs(staged)
            except gemini.PaidCallBlocked as exc:
                raise Refused(f"Refreshing the inputs would need a paid call ({exc}). Nothing was moved.")
            staged_est = estimate(staged, day["genre"])
            say(f"After the refresh: {costs(staged_est)}")
            if total(staged_est) > total(local_est):
                raise Refused(f"On Supabase this day would cost {costs(staged_est)}, here {costs(local_est)}: a cached "
                              "result would be asked for again. Nothing was moved.")

        # 2. claim the id: the rows, in one transaction
        with store_pg.PgRepo() as r:
            check_target(r, fs, day_id, host_user)   # again: it may have changed while staging
            try:
                with r.tx():   # all or nothing: a failure here leaves nothing of ours in the database
                    r.insert_day(day_id, day["name"], day["date"], day["genre"], host_user=host_user,
                                 invite_token=secrets.token_urlsafe(24))
                    for p in people:
                        r.insert_person(day_id, p["id"], p["name"], p["pronouns"], p["color"], p["selfie"], p["consent"],
                                        user_id=host_user if p["id"] == host_person else None)
                    for p in photos:
                        r.insert_photo(day_id, p["id"], p["person_id"], p["file"],
                                       dt.datetime.fromisoformat(p["taken_at"]) if p["taken_at"] else None,
                                       p["lat"], p["lng"], sha256=hashes[p["id"]], faces=faces.get(p["file"]))
                    if host_person:
                        r.update_day(day_id, host_person=host_person)
                    if (folder / "out" / f"episode-{day['genre']}.json").is_file():   # days.episode_genre
                        r.update_day(day_id, episode_genre=day["genre"])
            except store.Conflict:   # another day with this id got there first: its rows, not ours
                raise Refused(f"Supabase already has a day {day_id!r}. Nothing was moved.")
        claimed = True
        say(f"Rows: the day, {len(people)} people, {len(photos)} photos")

        # 3. the files, as staged
        items = [(rel, staged / rel, "image/jpeg") for rel in [p["file"] for p in photos] + [p["selfie"] for p in people if p["selfie"]]]
        with ThreadPoolExecutor(dayfolder.WORKERS) as ex:   # the 640 px copies (OpenCV lets go of the GIL)
            thumbs = list(ex.map(lambda p: days.small_copy((staged / p["file"]).read_bytes(), storage.THUMB_W), photos))
        items += [(storage.thumb_rel(p["file"]), t, "image/jpeg") for p, t in zip(photos, thumbs) if t]
        outs = dayfolder.out_files(staged)
        items += [(rel, staged / rel, dayfolder.content_type(rel)) for rel in outs]
        dayfolder.put_many(fs, day_id, items)
        say(f"Files: {len(photos)} photos, {sum(1 for t in thumbs if t)} small copies, "
            f"{sum(1 for p in people if p['selfie'])} selfies, {len(outs)} out/ files")

        # 4. download it from Supabase as a build does, and check it costs what the staged folder did
        pulled_dir = tmp / "pulled" / day_id
        pulled = dayfolder.pull(day_id, pulled_dir)
        if pulled != outs:
            raise Refused("out/ in Storage isn't what was uploaded. The move was undone.")
        final = estimate(pulled_dir, day["genre"])
        if total(final) > total(staged_est):
            raise Refused(f"Downloaded from Supabase the day costs {costs(final)}, staged {costs(staged_est)}. "
                          "The move was undone.")
        return final
    except BaseException:
        if claimed:
            say(f"Undoing: deleting {day_id} from Supabase (rows and files)...")
            try:
                fs.delete_day(day_id)
            finally:
                with store_pg.PgRepo() as r:
                    r.delete_day(day_id)
        raise
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
