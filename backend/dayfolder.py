"""A Supabase day as a folder on disk in the pipeline's layout, and back (Supabase backend only).

The pipeline (services/) reads and writes a day folder, and stays that way:
- pull(day_id, folder): photos/<person>/<file> (one per photos row), selfies/<person>.jpg (people rows), people.json
  (written from the people rows), faces.json (the faces found at upload, from the photos rows; only when a photo has
  them) and all of out/ from the builds bucket. Returns the MD5 of every out/ file pulled.
- push_out(...): uploads the out/ files that are new or changed (by MD5), with a content type per extension, and
  deletes a remote out/ file only when the pipeline deleted it locally (basemap drops raw map answers the day no
  longer uses). Nothing else is ever deleted.
- Workdir: the folder a build job runs on: the day folder itself (local backend, with faces.json written afresh from
  the rows), or a pull into a temporary folder that save() uploads from and close() deletes (Supabase backend).

MD5 rather than SHA-256: Storage reports each file's MD5 as its eTag, so the CLI's push can compare with what is in
Storage now without downloading it. Files are copied with up to WORKERS requests at a time.
"""
import hashlib
import json
import shutil
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import files as storage
import store

# What out/ holds, by extension, and the content type it is stored with. The builds bucket accepts exactly these
# (supabase/migrations/20261128164011_schema_and_buckets.sql); anything else stops the upload with an error.
OUT_TYPES = {".json": "application/json", ".gz": "application/gzip", ".html": "text/html", ".txt": "text/plain",
             ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".ogg": "audio/ogg"}
WORKERS = 8
PULLED = ".supabase-pull.json"   # in a folder pulled by the CLI: the day id and the out/ files pulled (for push)


def md5(data: bytes) -> str:
    return hashlib.md5(data).hexdigest()


def etag_md5(meta: dict) -> str | None:
    """The MD5 in a Storage object's metadata (its eTag), or None if the eTag isn't one."""
    tag = str((meta or {}).get("eTag") or "").strip('"')
    return tag if len(tag) == 32 and all(c in "0123456789abcdef" for c in tag) else None


def content_type(rel: str) -> str:
    ext = Path(rel).suffix.lower()
    if ext not in OUT_TYPES:
        raise ValueError(f"out/ file of a kind the builds bucket doesn't take: {rel}")
    return OUT_TYPES[ext]


def people_json_text(people: list[dict]) -> str:
    """people.json for the pipeline ({id: {name, pronouns, color}}, in joining order), one line per person: the layout
    of testdata/berlin-day/people.json. The pipeline's day-inputs key hashes this file's text, so a Berlin test day
    moved in (tools/move_day.py) keeps its cached results only with exactly this text."""
    lines = []
    for p in people:
        entry = {"name": p["name"]}
        if p["pronouns"]:
            entry["pronouns"] = p["pronouns"]
        entry["color"] = p["color"]
        lines.append(f" {json.dumps(p['id'])}: {json.dumps(entry, ensure_ascii=False)}")
    return "{\n" + ",\n".join(lines) + "\n}\n" if lines else "{}\n"


FACES = "faces.json"


def write_faces_json(folder: Path, faces: dict[str, list]) -> None:
    """<folder>/faces.json ({photo file: [{box, score, embedding}]}, services/faces.py) for the photos with faces
    stored at upload, one line per photo, sorted; no file at all when none has them, so a day without them (every day
    uploaded before faces were stored, the test days) keeps its build cache keys (run_day.inputs_key hashes this file's text)."""
    path = Path(folder) / FACES
    if not faces:
        path.unlink(missing_ok=True)
        return
    lines = [f" {json.dumps(rel)}: {json.dumps(faces[rel], separators=(',', ':'), sort_keys=True)}" for rel in sorted(faces)]
    path.write_text("{\n" + ",\n".join(lines) + "\n}\n")


def out_files(folder: Path) -> dict[str, str]:
    """{"out/...": MD5} of the folder's out/ files. Skips hidden files, half-written *.tmp files and out/thumbs/ (the
    local backend's ?w= copies; on Supabase the small copies live in the photos bucket)."""
    out = Path(folder) / "out"
    found = {}
    if out.is_dir():
        for f in sorted(out.rglob("*")):
            rel = f.relative_to(folder).as_posix()
            if (f.is_file() and not any(part.startswith(".") for part in f.relative_to(out).parts)
                    and f.suffix != ".tmp" and not rel.startswith("out/thumbs/")):
                found[rel] = md5(f.read_bytes())
    return found


def put_many(fs, day_id: str, items) -> None:
    """Upload [(day-relative path, bytes or a Path, content type)], WORKERS at a time."""
    def put(item):
        rel, data, ctype = item
        fs.put(day_id, rel, data.read_bytes() if isinstance(data, Path) else data, ctype)

    with fs.session(), ThreadPoolExecutor(WORKERS) as ex:
        list(ex.map(put, items))


# ------------------------------------------------------------------ pull
def pull(day_id: str, folder: Path) -> dict[str, str]:
    """Download the day into folder (new or empty) in the pipeline's layout. Returns {"out/...": MD5} of out/."""
    folder = Path(folder)
    if folder.exists() and any(folder.iterdir()):
        raise ValueError(f"{folder} isn't empty: pull into a new folder.")
    with store.repo() as r:
        if r.day(day_id) is None:
            raise LookupError(f"No day with id {day_id!r}.")
        people, photos, faces = r.people(day_id), r.photos(day_id), r.photo_faces(day_id)
    (folder / "photos").mkdir(parents=True)
    (folder / "selfies").mkdir()
    for p in people:   # every person has a photo folder, as in the local backend (people_of reads the folder names)
        (folder / "photos" / p["id"]).mkdir()
    (folder / "people.json").write_text(people_json_text(people))
    write_faces_json(folder, faces)

    fs = storage.SupabaseFiles()
    rels = [p["file"] for p in photos] + [p["selfie"] for p in people if p["selfie"]]
    pulled: dict[str, str] = {}

    def get(rel):
        if not storage.safe_rel(rel):
            raise ValueError(f"not a path inside the day: {rel!r}")
        data = fs.read(day_id, rel)
        if data is None:
            raise FileNotFoundError(f"{rel} is in the database but not in Storage.")
        path = folder / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        if rel.startswith("out/"):
            pulled[rel] = md5(data)

    with fs.session():
        rels += sorted(fs.list(day_id, "out"))
        with ThreadPoolExecutor(WORKERS) as ex:
            list(ex.map(get, rels))
    return dict(sorted(pulled.items()))


# ------------------------------------------------------------------ push
def push_out(day_id: str, folder: Path, compare: dict[str, str], deletable: dict[str, str] | None = None) -> dict:
    """Upload the folder's out/ files whose MD5 differs from compare ({"out/...": MD5}: what was pulled, or what
    Storage has now), and delete the remote files in deletable that are gone locally. Returns {uploaded, deleted}."""
    local = out_files(folder)
    todo = [rel for rel, h in local.items() if compare.get(rel) != h]
    items = [(rel, Path(folder) / rel, content_type(rel)) for rel in todo]   # every type checked before any upload
    gone = sorted(rel for rel in (deletable or {}) if rel not in local)
    fs = storage.SupabaseFiles()
    if items:
        put_many(fs, day_id, items)
    if gone:
        fs.delete(day_id, gone)
    return {"uploaded": todo, "deleted": gone}


# ------------------------------------------------------------------ the build job's folder
class Workdir:
    """The folder a build runs on. Local backend: the day folder itself; save() and close() do nothing. Supabase
    backend: a pull into a temporary folder under <data>/work/; save() uploads what the build changed in out/,
    close() deletes the folder (always call it: use `with Workdir(day) as w:` or a finally)."""

    def __init__(self, day_id: str):
        self.day_id, self.tmp, self.pulled = day_id, None, {}
        if not store.supabase():
            self.path = store.day_dir(day_id)
            with store.repo() as r:   # as the rows have them now (a removed person's photos are gone)
                write_faces_json(self.path, r.photo_faces(day_id))
            return
        base = store.data_dir() / "work"
        base.mkdir(exist_ok=True)
        self.tmp = Path(tempfile.mkdtemp(prefix=f"{day_id}-", dir=base))
        self.path = self.tmp / day_id   # named as the local backend's day folder (script/review.html shows the name)
        try:
            self.pulled = pull(day_id, self.path)
        except BaseException:
            self.close()
            raise

    def save(self) -> dict | None:
        """Supabase: upload the new and changed out/ files, delete the ones the build deleted. {uploaded, deleted}."""
        if self.tmp is None:
            return None
        return push_out(self.day_id, self.path, self.pulled, self.pulled)

    def close(self) -> None:
        if self.tmp is not None:
            shutil.rmtree(self.tmp, ignore_errors=True)
            self.tmp = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
