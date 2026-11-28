"""A day's files: photos, selfies, small copies of the photos and the build's out/ folder, behind the backend switch.

Paths are relative to the day, as the pipeline's day folder has them: "photos/<person>/<file>.jpg",
"selfies/<person>.jpg", "out/episode-nature.json", and (Supabase only) "thumbs/640/photos/<person>/<file>.jpg".

- LocalFiles: the day folder on disk (store.day_dir). The browser gets /api/days/<day>/files/<path> URLs.
- SupabaseFiles: two private buckets: "builds" holds <day>/out/..., "photos" holds the rest
  under <day>/. The browser gets signed URLs, valid for SIGNED_SECONDS.

Storage is plain HTTP to Supabase's Storage API with the secret key (httpx, already a dependency): five endpoints
(upload, download, HEAD, sign, delete/list), so no extra client library and no version to keep in step with it.
"""
import os
import time
from contextlib import contextmanager

import httpx

import store

SIGNED_SECONDS = 3600
THUMB_W = 640   # the player's small copies (frontend/src/player/episode.ts THUMB_W)


def files():
    return SupabaseFiles() if store.supabase() else LocalFiles()


def safe_rel(rel: str) -> bool:
    """A day-relative path that stays inside the day: no absolute path, no "." or ".." segments, no empty ones."""
    parts = rel.split("/")
    return bool(rel) and not rel.startswith("/") and "\\" not in rel and all(p not in ("", ".", "..") for p in parts)


def thumb_rel(rel: str, width: int = THUMB_W) -> str:
    return f"thumbs/{width}/{rel}"


class LocalFiles:
    def create_day(self, day_id: str) -> None:
        folder = store.day_dir(day_id)
        (folder / "photos").mkdir(parents=True)
        (folder / "selfies").mkdir()
        (folder / "people.json").write_text("{}\n")

    def put(self, day_id: str, rel: str, data: bytes, content_type: str = "image/jpeg") -> None:
        """Write the file, replacing one at that path."""
        path = store.day_dir(day_id) / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)

    def read(self, day_id: str, rel: str) -> bytes | None:
        path = store.day_dir(day_id) / rel
        return path.read_bytes() if path.is_file() else None

    def exists(self, day_id: str, rel: str) -> bool:
        return (store.day_dir(day_id) / rel).is_file()

    def urls(self, day_id: str, rels) -> dict[str, str | None]:
        return {rel: f"/api/days/{day_id}/files/{rel}" for rel in rels}


class RetryTransport(httpx.HTTPTransport):
    """Retries a Storage call that was rate limited (429) or briefly unavailable (503), waiting as the answer says
    (Retry-After) or 1, 2, 4, 8 s. Moving a whole day makes a few hundred calls, and lore answered 429 more than once."""

    def handle_request(self, request):
        for attempt in range(5):
            r = super().handle_request(request)
            if r.status_code not in (429, 503) or attempt == 4:
                return r
            r.read(); r.close()
            try:
                wait = min(30.0, float(r.headers.get("retry-after", "")))
            except ValueError:
                wait = 2.0 ** attempt
            time.sleep(wait)
        return r


class SupabaseFiles:
    def __init__(self):
        self.base = os.environ["SUPABASE_URL"].rstrip("/") + "/storage/v1"
        self.headers = {"apikey": os.environ["SUPABASE_SECRET_KEY"]}

    @staticmethod
    def where(day_id: str, rel: str) -> tuple[str, str]:
        """(bucket, key) of a day-relative path."""
        if not safe_rel(rel) or not safe_rel(day_id):
            raise ValueError(f"not a path inside the day: {rel!r}")
        return ("builds" if rel == "out" or rel.startswith("out/") else "photos"), f"{day_id}/{rel}"

    @contextmanager
    def _http(self):
        """A client for one call, or the shared one inside session()."""
        if getattr(self, "_shared", None) is not None:
            yield self._shared
            return
        with httpx.Client(timeout=30, headers=self.headers, transport=RetryTransport()) as http:
            yield http

    @contextmanager
    def session(self):
        """One connection pool for many calls (also from worker threads: httpx.Client is thread-safe), e.g. copying a
        whole day."""
        with httpx.Client(timeout=60, headers=self.headers, transport=RetryTransport(limits=httpx.Limits(max_connections=16))) as http:
            self._shared = http
            try:
                yield self
            finally:
                self._shared = None

    def create_day(self, day_id: str) -> None:
        pass   # buckets have no folders to make

    def put(self, day_id: str, rel: str, data: bytes, content_type: str = "image/jpeg") -> None:
        """Upload the file, replacing one at that path (x-upsert)."""
        bucket, key = self.where(day_id, rel)
        with self._http() as http:
            r = http.post(f"{self.base}/object/{bucket}/{key}", content=data,
                          headers={"Content-Type": content_type, "x-upsert": "true"})
        r.raise_for_status()

    def read(self, day_id: str, rel: str) -> bytes | None:
        bucket, key = self.where(day_id, rel)
        with self._http() as http:
            r = http.get(f"{self.base}/object/{bucket}/{key}")
        if r.status_code in (400, 404) and self._not_found(r):
            return None
        r.raise_for_status()
        return r.content

    @staticmethod
    def _not_found(r: httpx.Response) -> bool:
        # Storage answers a missing object with HTTP 400 and {"statusCode": "404", ...}
        try:
            return str(r.json().get("statusCode")) == "404"
        except ValueError:
            return r.status_code == 404

    def exists(self, day_id: str, rel: str) -> bool:
        bucket, key = self.where(day_id, rel)
        with self._http() as http:
            r = http.head(f"{self.base}/object/{bucket}/{key}")
        if r.status_code in (400, 404):
            return False
        r.raise_for_status()
        return True

    def urls(self, day_id: str, rels) -> dict[str, str | None]:
        """Signed URLs (SIGNED_SECONDS) for these paths, one request per bucket; None for a path with no file."""
        rels = list(dict.fromkeys(rels))
        out: dict[str, str | None] = {rel: None for rel in rels}
        by_bucket: dict[str, dict[str, str]] = {}
        for rel in rels:
            bucket, key = self.where(day_id, rel)
            by_bucket.setdefault(bucket, {})[key] = rel
        with self._http() as http:
            for bucket, keys in by_bucket.items():
                r = http.post(f"{self.base}/object/sign/{bucket}", json={"expiresIn": SIGNED_SECONDS, "paths": list(keys)})
                r.raise_for_status()
                for item in r.json():
                    if item.get("signedURL") and item.get("path") in keys:
                        out[keys[item["path"]]] = self.base + item["signedURL"]
        return out

    def delete(self, day_id: str, rels) -> None:
        by_bucket: dict[str, list[str]] = {}
        for rel in rels:
            bucket, key = self.where(day_id, rel)
            by_bucket.setdefault(bucket, []).append(key)
        with self._http() as http:
            for bucket, keys in by_bucket.items():
                http.request("DELETE", f"{self.base}/object/{bucket}", json={"prefixes": keys}).raise_for_status()

    def _keys(self, http: httpx.Client, bucket: str, prefix: str) -> dict[str, dict]:
        """Every object under prefix in the bucket, recursively: {key: its metadata (eTag, size, mimetype, ...)}."""
        found, folders = {}, [prefix]
        while folders:
            folder, offset = folders.pop(), 0
            while True:
                r = http.post(f"{self.base}/object/list/{bucket}", json={"prefix": folder, "limit": 1000, "offset": offset})
                r.raise_for_status()
                items = r.json()
                for item in items:
                    key = f"{folder}/{item['name']}"
                    if item.get("id"):
                        found[key] = item.get("metadata") or {}
                    else:
                        folders.append(key)
                if len(items) < 1000:
                    break
                offset += len(items)
        return found

    def list(self, day_id: str, folder: str) -> dict[str, dict]:
        """The day's files under a day-relative folder ("out", "photos"), recursively: {day-relative path: metadata}.
        metadata["eTag"] is the file's MD5 in quotes (for files uploaded in one piece, as ours are)."""
        bucket, key = self.where(day_id, folder)
        with self._http() as http:
            return {k[len(day_id) + 1:]: meta for k, meta in self._keys(http, bucket, key).items()}

    def delete_day(self, day_id: str) -> None:
        """Every file of the day in both buckets (tests and tools)."""
        if not safe_rel(day_id):
            raise ValueError(day_id)
        with self._http() as http:
            for bucket in ("photos", "builds"):
                keys = list(self._keys(http, bucket, day_id))
                for i in range(0, len(keys), 500):
                    http.request("DELETE", f"{self.base}/object/{bucket}", json={"prefixes": keys[i:i + 500]}).raise_for_status()
