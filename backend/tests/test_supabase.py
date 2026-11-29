"""The Supabase backend (REMEMBER_WHEN_BACKEND=supabase): who may see and change a day, and that photos round-trip through
Postgres and Storage exactly as in the local backend.

Runs only against the LOCAL Supabase stack (`npx --yes supabase@3.1.0 start`), never a hosted project: the settings
come from .env.supabase-local or `npx --yes supabase@3.1.0 status`, and every URL must point at this machine.
Without the stack the tests skip. Logins are email users made with the local Auth's admin API, standing in for Google
users (Google can't run locally): 3 per run plus one per merge test, each signed in once (the local limit is 30
sign-ins per 5 minutes). One anonymous sign-in per run (the limit is 30 per hour) stands in for a browser's old
anonymous login, for the merge and to check it's refused. Every day, file and user made here is deleted again.
"""
import hashlib
import json
import os
import subprocess
from pathlib import Path
from urllib.parse import urlparse

import pytest

from conftest import on_this_machine

REPO = Path(__file__).resolve().parents[2]
BERLIN = REPO / "testdata" / "berlin-day"
BEN_PHOTO = BERLIN / "photos" / "ben" / "20260718_092031.jpg"
ENV_FILE = REPO / ".env.supabase-local"
CLI = ["npx", "--yes", "supabase@3.1.0"]


# ------------------------------------------------------------------ the local stack
def local_settings() -> dict | None:
    """DATABASE_URL, SUPABASE_URL, SUPABASE_SECRET_KEY, SUPABASE_PUBLISHABLE_KEY of the local stack, or None."""
    if ENV_FILE.is_file():
        cfg = {}
        for line in ENV_FILE.read_text().splitlines():
            key, sep, value = line.partition("=")
            if sep and not key.strip().startswith("#"):
                cfg[key.strip()] = value.strip()
    else:
        try:
            out = subprocess.run([*CLI, "status", "-o", "json"], cwd=REPO, capture_output=True, text=True, timeout=60)
            st = json.loads(out.stdout) if out.returncode == 0 else None
        except (OSError, subprocess.TimeoutExpired, ValueError):
            st = None
        if not st:
            return None
        cfg = {"DATABASE_URL": st.get("DB_URL"), "SUPABASE_URL": st.get("API_URL"),
               "SUPABASE_SECRET_KEY": st.get("SECRET_KEY"), "SUPABASE_PUBLISHABLE_KEY": st.get("PUBLISHABLE_KEY")}
    keys = ("DATABASE_URL", "SUPABASE_URL", "SUPABASE_SECRET_KEY", "SUPABASE_PUBLISHABLE_KEY")
    return {k: cfg[k] for k in keys} if all(cfg.get(k) for k in keys) else None


def refuse_hosted(cfg: dict) -> None:
    """Skip unless both URLs point at this machine: never a hosted project, whatever the settings say."""
    for key in ("DATABASE_URL", "SUPABASE_URL"):
        if not on_this_machine(cfg.get(key)):
            pytest.skip(f"{key} isn't on this machine: these tests only run against the local Supabase stack, "
                        "never a hosted project")


@pytest.fixture(scope="session")
def supa():
    import httpx
    import psycopg

    cfg = local_settings()
    if cfg is None:
        pytest.skip("local Supabase stack not running (npx --yes supabase@3.1.0 start)")
    refuse_hosted(cfg)
    try:
        httpx.get(f"{cfg['SUPABASE_URL']}/auth/v1/health", headers={"apikey": cfg["SUPABASE_PUBLISHABLE_KEY"]}, timeout=3).raise_for_status()
        psycopg.connect(cfg["DATABASE_URL"], connect_timeout=3).close()
    except (httpx.HTTPError, psycopg.Error):
        pytest.skip("local Supabase stack not reachable (npx --yes supabase@3.1.0 start)")
    return cfg


def email_login(supa) -> dict:
    """A real (not anonymous) login, standing in for a Google user: an email user made with the local Auth's admin
    API, signed in with its password -> {token, id}. The caller deletes the user."""
    import secrets

    import httpx

    base = supa["SUPABASE_URL"]
    email, password = f"relive-test-{secrets.token_hex(6)}@example.test", secrets.token_urlsafe(18)
    r = httpx.post(f"{base}/auth/v1/admin/users", json={"email": email, "password": password, "email_confirm": True},
                   headers={"apikey": supa["SUPABASE_SECRET_KEY"]})
    r.raise_for_status()
    user_id = r.json()["id"]
    r = httpx.post(f"{base}/auth/v1/token?grant_type=password", json={"email": email, "password": password},
                   headers={"apikey": supa["SUPABASE_PUBLISHABLE_KEY"]})
    if r.status_code == 429:
        delete_user(supa, user_id)
        pytest.skip("local Auth's sign-in limit reached (30 per 5 minutes); try again later")
    r.raise_for_status()
    return {"token": r.json()["access_token"], "id": user_id}


def delete_user(supa, user_id: str) -> None:
    import httpx

    httpx.delete(f"{supa['SUPABASE_URL']}/auth/v1/admin/users/{user_id}", headers={"apikey": supa["SUPABASE_SECRET_KEY"]})


@pytest.fixture(scope="session")
def users(supa):
    """Three real logins on the local Auth (host, guest, outsider) and one anonymous login (anon), as a browser kept
    from before sign-in came first -> {token, id}. Deleted at the end."""
    import httpx

    made = {}
    try:
        for name in ("host", "guest", "outsider"):
            made[name] = email_login(supa)
        r = httpx.post(f"{supa['SUPABASE_URL']}/auth/v1/signup", json={}, headers={"apikey": supa["SUPABASE_PUBLISHABLE_KEY"]})
        if r.status_code == 429:
            pytest.skip("local Auth's anonymous sign-in limit reached (30 per hour); try again later")
        r.raise_for_status()
        made["anon"] = {"token": r.json()["access_token"], "id": r.json()["user"]["id"]}
        yield made
    finally:
        for u in made.values():
            delete_user(supa, u["id"])


@pytest.fixture
def supa_env(supa, users, tmp_path, monkeypatch):
    """The process set to the Supabase backend on the local stack. Afterwards, every day the test users host is
    deleted, with its files."""
    import psycopg

    monkeypatch.setenv("REMEMBER_WHEN_BACKEND", "supabase")
    monkeypatch.setenv("REMEMBER_WHEN_DATA_DIR", str(tmp_path / "data"))
    for k, v in supa.items():
        monkeypatch.setenv(k, v)
    yield
    import files

    monkeypatch.setenv("REMEMBER_WHEN_BACKEND", "supabase")
    with psycopg.connect(supa["DATABASE_URL"], autocommit=True) as conn:
        ids = [u["id"] for u in users.values()]
        days = [r[0] for r in conn.execute("DELETE FROM days WHERE host_user = ANY(%s::uuid[]) RETURNING id", (ids,))]
    for day_id in days:
        files.SupabaseFiles().delete_day(day_id)


@pytest.fixture
def api(supa_env):
    from fastapi.testclient import TestClient

    import main

    with TestClient(main.app) as c:
        yield c


def h(user) -> dict:
    return {"Authorization": f"Bearer {user['token']}"}


def make_day(c, host, name="Big Saturday"):
    r = c.post("/api/days", json={"name": name, "date": "2026-07-18"}, headers=h(host))
    assert r.status_code == 201, r.text
    return r.json()


def join(c, day, user, name, color, **form):
    return c.post(f"/api/days/{day['id']}/people", data={"name": name, "color": color, **form}, headers=h(user))


def upload(c, day, user, person, *named):
    return c.post(f"/api/days/{day['id']}/people/{person}/photos", headers=h(user),
                  files=[("files", (n, data, "image/jpeg")) for n, data in named])


def db(supa, sql, args=()):
    import psycopg

    with psycopg.connect(supa["DATABASE_URL"]) as conn:
        return conn.execute(sql, args).fetchall()


# ------------------------------------------------------------------ logins
def test_bad_tokens_are_refused(api, users):
    import jwt

    url = "/api/days/nope-0000"
    assert api.get(url).status_code == 401
    assert api.get(url, headers={"Authorization": "Bearer nonsense"}).status_code == 401
    # a real token with someone else's user id put in: the signature no longer fits
    head, payload, sig = users["outsider"]["token"].split(".")
    claims = jwt.decode(users["outsider"]["token"], options={"verify_signature": False})
    forged = jwt.utils.base64url_encode(json.dumps({**claims, "sub": users["host"]["id"]}).encode()).decode()
    assert api.get(url, headers={"Authorization": f"Bearer {head}.{forged}.{sig}"}).status_code == 401
    # a shared-secret token made up by someone without the project's secret (checked by Auth, which refuses it)
    hs = jwt.encode({**claims, "sub": users["host"]["id"]}, "not-the-projects-secret-not-the-projects-secret", algorithm="HS256")
    assert api.get(url, headers={"Authorization": f"Bearer {hs}"}).status_code == 401
    # signed in: an unknown day is a plain 404; the public routes need no login
    assert api.get(url, headers=h(users["outsider"])).status_code == 404
    assert all(api.get(f"/api/{p}").status_code == 200 for p in ("health", "palette", "genres"))


# ------------------------------------------------------------------ who may see a day
def test_non_member_cannot_read_a_day(api, users):
    """Someone with a login but no person in the day learns nothing, not even that it exists; members see it all."""
    import files
    import httpx

    host, guest, outsider = users["host"], users["guest"], users["outsider"]
    day = make_day(api, host)
    assert join(api, day, host, "Mia", "fuchsia", host="true").status_code == 201
    assert upload(api, day, host, "mia", ("a.jpg", BEN_PHOTO.read_bytes())).status_code == 201
    fs = files.SupabaseFiles()
    fs.put(day["id"], "out/episode-nature.json", json.dumps({"day": {"genre": "nature"}, "photos": [
        {"id": "mia/a.jpg", "file": "photos/mia/a.jpg", "by": "mia"}]}).encode(), "application/json")
    fs.put(day["id"], "out/map.json", b'{"areas": []}', "application/json")

    base = f"/api/days/{day['id']}"
    unknown = api.get("/api/days/nope-0000", headers=h(outsider)).json()["detail"]
    for path in ("", "/photos", "/episode", "/map", "/build", "/files/photos/mia/a.jpg"):
        r = api.get(base + path, headers=h(outsider), follow_redirects=False)
        assert r.status_code == 404, (path, r.text)
        assert r.json()["detail"] == unknown.replace("nope-0000", day["id"])   # the same answer as for no day at all
    assert join(api, day, outsider, "Lea", "emerald").status_code == 404   # no invite token: can't join either

    assert join(api, day, guest, "Ben", "tangerine", t=day["invite_token"]).status_code == 201
    got = api.get(base, headers=h(guest)).json()
    assert [p["id"] for p in got["people"]] == ["mia", "ben"] and got["has_episode"] is True
    assert "invite_token" not in got                                      # only the host gets the invite token
    assert api.get(base, headers=h(host)).json()["invite_token"] == day["invite_token"]
    ep = api.get(base + "/episode", headers=h(guest)).json()
    [p] = ep["photos"]
    assert httpx.get(p["url"]).content == fs.read(day["id"], "photos/mia/a.jpg")
    assert httpx.get(p["thumb"]).content == fs.read(day["id"], "thumbs/640/photos/mia/a.jpg")
    assert api.get(base + "/map", headers=h(guest)).json() == {"areas": []}


def test_join_needs_the_invite_token(api, users, supa):
    host, guest = users["host"], users["guest"]
    day = make_day(api, host)
    base = f"/api/days/{day['id']}"
    wrong = "x" * len(day["invite_token"])
    assert join(api, day, guest, "Ben", "tangerine").status_code == 404
    assert join(api, day, guest, "Ben", "tangerine", t=wrong).status_code == 404
    assert api.get(f"{base}?t={wrong}", headers=h(guest)).status_code == 404
    # the join screen shows the day with the token, without the token itself
    seen = api.get(f"{base}?t={day['invite_token']}", headers=h(guest))
    assert seen.status_code == 200 and "invite_token" not in seen.json()
    assert db(supa, "SELECT count(*) FROM people WHERE day_id = %s", (day["id"],))[0][0] == 0

    # the token as a query parameter works too (the invite link carries ?t=)
    r = api.post(f"{base}/people?t={day['invite_token']}", data={"name": "Ben", "color": "tangerine", "host": "true"}, headers=h(guest))
    assert r.status_code == 201, r.text
    assert join(api, day, guest, "Ben again", "cobalt", t=day["invite_token"]).status_code == 409   # one person per login
    # the host joins without a token; "host" from a guest didn't make them the host
    assert join(api, day, host, "Mia", "fuchsia", host="true").status_code == 201
    got = api.get(base, headers=h(host)).json()
    assert got["host_person"] == "mia" and [p["id"] for p in got["people"]] == ["ben", "mia"]


def test_who_am_i_and_selfie_urls(api, users):
    """The day tells each caller which person is theirs and whether they're the host (the frontend's "who am I" in
    Supabase mode). Selfies come as signed URLs for members only, not for someone who just holds the invite link."""
    import httpx

    host, guest = users["host"], users["guest"]
    day = make_day(api, host)
    assert (day["me"], day["is_host"]) == (None, True)
    base = f"/api/days/{day['id']}"
    selfie = (BERLIN / "selfies" / "mia.jpg").read_bytes()
    r = api.post(f"{base}/people", data={"name": "Mia", "color": "fuchsia", "host": "true"}, headers=h(host),
                 files={"selfie": ("mia.jpg", selfie, "image/jpeg")})
    assert r.status_code == 201, r.text

    invited = api.get(f"{base}?t={day['invite_token']}", headers=h(guest)).json()
    assert (invited["me"], invited["is_host"]) == (None, False)
    assert [p["selfie_url"] for p in invited["people"]] == [None]    # not a member yet: no selfies
    assert join(api, day, guest, "Ben", "tangerine", t=day["invite_token"]).status_code == 201
    got = api.get(base, headers=h(guest)).json()
    assert (got["me"], got["is_host"]) == ("ben", False)
    mia = next(p for p in got["people"] if p["id"] == "mia")
    assert httpx.get(mia["selfie_url"]).status_code == 200
    mine = api.get(base, headers=h(host)).json()
    assert (mine["me"], mine["is_host"]) == ("mia", True)


def test_config_never_gives_the_secret_key(monkeypatch):
    """/api/config is public: in Supabase mode it gives the browser the project URL and the publishable key only."""
    from fastapi.testclient import TestClient

    import main

    monkeypatch.setenv("REMEMBER_WHEN_BACKEND", "supabase")
    monkeypatch.setenv("SUPABASE_URL", "http://127.0.0.1:54321/")
    monkeypatch.setenv("SUPABASE_PUBLISHABLE_KEY", "sb_publishable_test")
    monkeypatch.setenv("SUPABASE_SECRET_KEY", "sb_secret_must_not_leak")
    r = TestClient(main.app).get("/api/config")   # no lifespan: no database needed
    assert r.json() == {"backend": "supabase", "supabaseUrl": "http://127.0.0.1:54321", "publishableKey": "sb_publishable_test"}
    assert "sb_secret" not in r.text
    monkeypatch.setenv("REMEMBER_WHEN_BACKEND", "local")
    assert TestClient(main.app).get("/api/config").json() == {"backend": "local"}


# ------------------------------------------------------------------ Google sign-in: your days, merging logins
@pytest.fixture
def account(api, supa):
    """A fresh real login for a merge test (standing in for the Google account the days move to). Afterwards its days,
    files and the user are deleted."""
    import files

    user = email_login(supa)
    try:
        yield user
    finally:
        days = [row[0] for row in db(supa, "DELETE FROM days WHERE host_user = %s RETURNING id", (user["id"],))]
        for day_id in days:
            files.SupabaseFiles().delete_day(day_id)
        delete_user(supa, user["id"])


def hand_to(supa, anon, day_id, *, host=False, person=None):
    """Make a day (host=True) or a person in it the anonymous login's, as for days made before sign-in came first: the API no
    longer lets an anonymous login create or join a day, so a real login does that and the rows are handed over here."""
    if host:
        db(supa, "UPDATE days SET host_user = %s WHERE id = %s RETURNING id", (anon["id"], day_id))
    if person:
        db(supa, "UPDATE people SET user_id = %s WHERE day_id = %s AND id = %s RETURNING id", (anon["id"], day_id, person))


def merge(c, into, from_token):
    return c.post("/api/me/merge", json={"from_token": from_token}, headers=h(into) if into else {})


def test_my_days_lists_only_the_callers_days(api, users):
    host, guest, outsider = users["host"], users["guest"], users["outsider"]
    first, second = make_day(api, host, "First"), make_day(api, host, "Second")
    assert join(api, second, guest, "Ben", "tangerine", t=second["invite_token"]).status_code == 201
    theirs = make_day(api, outsider, "Not yours")

    def listed(user):
        r = api.get("/api/days", headers=h(user))
        assert r.status_code == 200, r.text
        return {d["id"]: d["is_host"] for d in r.json()}

    assert listed(host) == {first["id"]: True, second["id"]: True}
    assert listed(guest) == {second["id"]: False}             # a guest sees the day they joined, nothing else
    assert listed(outsider) == {theirs["id"]: True}
    assert api.get("/api/days").status_code == 401


def test_anonymous_logins_are_refused(api, users):
    """Sign-in comes first, with Google: a browser's old anonymous login gets 401 on every route that needs a login,
    also with the invite token, so it can't make, open or join a day (the app shows its sign-in page instead)."""
    anon = users["anon"]
    day = make_day(api, users["host"])
    for r in (api.post("/api/days", json={"name": "Big Saturday", "date": "2026-07-18"}, headers=h(anon)),
              api.get(f"/api/days/{day['id']}?t={day['invite_token']}", headers=h(anon)),
              join(api, day, anon, "Ben", "tangerine", t=day["invite_token"]),
              api.get("/api/days", headers=h(anon))):
        assert r.status_code == 401, r.text
        assert r.json()["detail"] == "Sign in with Google first."


def test_merge_moves_an_anonymous_logins_days(api, users, account, supa):
    """The second phone: Google is already someone's account, so the app signs in with it and moves the old anonymous
    login's days over: the day it hosts and the day it joined."""
    anon, host, outsider = users["anon"], users["host"], users["outsider"]
    own = make_day(api, outsider, "Hosted by the anonymous login")
    assert join(api, own, outsider, "Mia", "fuchsia", host="true").status_code == 201
    hand_to(supa, anon, own["id"], host=True, person="mia")
    joined = make_day(api, host, "Joined by the anonymous login")
    assert join(api, joined, outsider, "Ben", "tangerine", t=joined["invite_token"]).status_code == 201
    hand_to(supa, anon, joined["id"], person="ben")

    r = merge(api, account, anon["token"])
    assert r.status_code == 200, r.text
    assert r.json() == {"days": sorted([own["id"], joined["id"]]), "people": 2, "hosted": 1, "unlinked": []}
    got = api.get(f"/api/days/{own['id']}", headers=h(account)).json()
    assert (got["me"], got["is_host"]) == ("mia", True) and got["invite_token"] == own["invite_token"]
    got = api.get(f"/api/days/{joined['id']}", headers=h(account)).json()
    assert (got["me"], got["is_host"]) == ("ben", False)
    left = db(supa, "SELECT (SELECT count(*) FROM days WHERE host_user = %s) + (SELECT count(*) FROM people WHERE user_id = %s)",
              (anon["id"], anon["id"]))
    assert left == [(0,)]                                                          # the anonymous login has nothing left
    assert merge(api, account, anon["token"]).json()["days"] == []                 # again: nothing to move
    assert merge(api, account, account["token"]).json()["days"] == []              # from yourself: nothing to do


def test_merge_refuses_real_accounts_and_bad_tokens(api, users, account, supa):
    """Only an anonymous login's days can be moved, and only with its valid token: otherwise any token of a real
    account would be enough to pull its days for good."""
    import jwt

    other = users["guest"]
    day = make_day(api, account, "The account's own day")
    assert merge(api, other, account["token"]).status_code == 403               # a real account's token
    head, _, sig = account["token"].split(".")
    claims = jwt.decode(account["token"], options={"verify_signature": False})
    faked = jwt.utils.base64url_encode(json.dumps({**claims, "is_anonymous": True}).encode()).decode()
    assert merge(api, other, f"{head}.{faked}.{sig}").status_code == 403        # its claims changed: bad signature
    assert merge(api, other, "nonsense").status_code == 403
    assert merge(api, None, account["token"]).status_code == 401                # no login of your own
    assert merge(api, users["anon"], account["token"]).status_code == 401       # an anonymous login of your own
    assert db(supa, "SELECT host_user::text FROM days WHERE id = %s", (day["id"],)) == [(account["id"],)]


def test_merge_keeps_the_callers_person_in_a_shared_day(api, users, account, supa):
    """Both logins are in the same day: the caller keeps their own person; the anonymous one's person stays in the day
    without a login, and the hosting still moves."""
    anon, outsider = users["anon"], users["outsider"]
    day = make_day(api, outsider)
    assert join(api, day, outsider, "Mia", "fuchsia", host="true").status_code == 201
    hand_to(supa, anon, day["id"], host=True, person="mia")
    assert join(api, day, account, "Ben", "tangerine", t=day["invite_token"]).status_code == 201

    r = merge(api, account, anon["token"])
    assert r.status_code == 200, r.text
    assert r.json() == {"days": [day["id"]], "people": 0, "hosted": 1, "unlinked": [day["id"]]}
    got = api.get(f"/api/days/{day['id']}", headers=h(account)).json()
    assert (got["me"], got["is_host"], got["host_person"]) == ("ben", True, "mia")
    assert db(supa, "SELECT id, user_id::text FROM people WHERE day_id = %s ORDER BY seq", (day["id"],)) == [
        ("mia", None), ("ben", account["id"])]


# ------------------------------------------------------------------ who may change a day
def test_only_the_host_changes_or_builds(api, users, supa):
    host, guest = users["host"], users["guest"]
    day = make_day(api, host)
    base = f"/api/days/{day['id']}"
    join(api, day, host, "Mia", "fuchsia", host="true")
    join(api, day, guest, "Ben", "tangerine", t=day["invite_token"])
    assert api.patch(base, json={"name": "Ben's day", "genre": "sports"}, headers=h(guest)).status_code == 403
    assert api.post(base + "/build/estimate", headers=h(guest)).status_code == 403
    assert api.post(base + "/build", json={"confirm_paid": True}, headers=h(guest)).status_code == 403
    got = api.get(base, headers=h(guest)).json()
    assert (got["name"], got["genre"]) == ("Big Saturday", "nature")
    assert api.get(base + "/build", headers=h(guest)).json() is None   # members may watch the build screen

    r = api.patch(base, json={"name": "Picnic", "genre": "sports"}, headers=h(host))
    assert r.status_code == 200 and (r.json()["name"], r.json()["genre"]) == ("Picnic", "sports")
    # the host gets as far as the estimate, which needs photos; nothing was queued
    assert api.post(base + "/build/estimate", headers=h(host)).status_code == 422
    assert api.post(base + "/build", json={"confirm_paid": True}, headers=h(host)).status_code == 422
    assert db(supa, "SELECT count(*) FROM jobs WHERE day_id = %s", (day["id"],))[0][0] == 0


def test_upload_only_into_own_person(api, users):
    import files

    host, guest, outsider = users["host"], users["guest"], users["outsider"]
    day = make_day(api, host)
    join(api, day, host, "Mia", "fuchsia", host="true")
    join(api, day, guest, "Ben", "tangerine", t=day["invite_token"])
    photo = ("a.jpg", BEN_PHOTO.read_bytes())
    assert upload(api, day, guest, "mia", photo).status_code == 403
    assert upload(api, day, host, "ben", photo).status_code == 403      # not even the host
    assert upload(api, day, outsider, "ben", photo).status_code == 404
    assert api.get(f"/api/days/{day['id']}/photos", headers=h(host)).json() == []
    fs = files.SupabaseFiles()
    assert not fs.exists(day["id"], "photos/mia/a.jpg") and not fs.exists(day["id"], "photos/ben/a.jpg")


# ------------------------------------------------------------------ photos
def sample_photos() -> list[tuple[str, bytes]]:
    """Photos whose times are easy to get wrong: Berlin (+02:00), a sideways iPhone photo in New York (-04:00, turned
    and shrunk on upload), a camera without a UTC offset, and a JPEG without EXIF."""
    import cv2
    import numpy as np

    from services.photos import exif_segment, write_exif

    sideways = np.full((1500, 2000, 3), 90, np.uint8)
    ok, big = cv2.imencode(".jpg", sideways, [cv2.IMWRITE_JPEG_QUALITY, 95])
    ny = write_exif(big.tobytes(), exif_segment("Apple", "iPhone 15", "2026:07:04 14:03:12", "-04:00", (40.712345, -74.006789), orientation=6))
    ok, small = cv2.imencode(".jpg", np.full((600, 800, 3), 140, np.uint8))
    no_offset = write_exif(small.tobytes(), exif_segment("Canon", "EOS", "2026:07:18 11:30:00", None, None))
    ok, bare = cv2.imencode(".jpg", np.full((8, 8, 3), 100, np.uint8))
    return [("berlin.jpg", BEN_PHOTO.read_bytes()), ("IMG_0001.jpg", ny), ("canon.jpg", no_offset), ("bare.jpg", bare.tobytes())]


def test_faces_from_upload_same_from_both_backends(supa_env, supa, users, monkeypatch, tmp_path):
    """The faces found at upload come back from Postgres' jsonb and from SQLite as the same faces.json text, which the
    build's cache key hashes: a day moved between the backends stays cached. Removing the person takes them along."""
    from fastapi.testclient import TestClient

    import dayfolder
    import main
    import store

    group = ("group.jpg", (BERLIN / "photos" / "mia" / "IMG_4115.JPG").read_bytes())   # four faces
    texts = {}
    for backend in ("local", "supabase"):
        monkeypatch.setenv("REMEMBER_WHEN_BACKEND", backend)
        with TestClient(main.app) as c:
            if backend == "local":
                day = c.post("/api/days", json={"name": "Local", "date": "2026-07-18"}).json()
                c.post(f"/api/days/{day['id']}/people", data={"name": "Ben", "color": "tangerine"})
                assert c.post(f"/api/days/{day['id']}/people/ben/photos", files=[("files", group)]).status_code == 201
            else:
                host, guest = users["host"], users["guest"]
                day = make_day(c, host)
                assert join(c, day, host, "Mia", "fuchsia", host="true").status_code == 201
                assert join(c, day, guest, "Ben", "tangerine", t=day["invite_token"]).status_code == 201
                assert upload(c, day, guest, "ben", group).status_code == 201
            with store.repo() as r:
                (tmp_path / backend).mkdir()
                dayfolder.write_faces_json(tmp_path / backend, r.photo_faces(day["id"]))
            texts[backend] = (tmp_path / backend / "faces.json").read_text()
    assert len(json.loads(texts["local"])["photos/ben/group.jpg"]) == 4
    assert texts["supabase"] == texts["local"]
    with TestClient(main.app) as c:
        assert c.delete(f"/api/days/{day['id']}/people/ben", headers=h(host)).status_code == 200
    with store.repo() as r:
        assert r.photo_faces(day["id"]) == {}


def test_upload_round_trip_matches_local(supa_env, supa, users, monkeypatch):
    """The same uploads through both backends give the same photos list (ids, times with their own offsets, places),
    and the signed URL downloads the very file the local backend stores: shrunk, at most 1024 px."""
    import cv2
    import httpx
    import numpy as np
    from fastapi.testclient import TestClient

    import files
    import main
    import store

    photos = sample_photos()
    monkeypatch.setenv("REMEMBER_WHEN_BACKEND", "local")
    with TestClient(main.app) as c:
        day = c.post("/api/days", json={"name": "Local", "date": "2026-07-18"}).json()
        c.post(f"/api/days/{day['id']}/people", data={"name": "Ben", "color": "tangerine"})
        c.post(f"/api/days/{day['id']}/people/ben/photos", files=[("files", (n, d, "image/jpeg")) for n, d in photos])
        local = c.get(f"/api/days/{day['id']}/photos").json()
        local_bytes = {p["id"]: (store.day_dir(day["id"]) / p["file"]).read_bytes() for p in local}

    monkeypatch.setenv("REMEMBER_WHEN_BACKEND", "supabase")
    host = users["host"]
    with TestClient(main.app) as c:
        day = make_day(c, host)
        join(c, day, host, "Ben", "tangerine", host="true")
        r = upload(c, day, host, "ben", *photos)
        assert r.status_code == 201 and r.json()["skipped"] == [], r.text
        remote = c.get(f"/api/days/{day['id']}/photos", headers=h(host)).json()

    fields = ("id", "person_id", "file", "taken_at", "lat", "lng", "has_time", "has_place")
    assert [{k: p[k] for k in fields} for p in remote] == [{k: p[k] for k in fields} for p in local]
    by_id = {p["id"]: p for p in remote}
    assert by_id["ben/berlin.jpg"]["taken_at"] == "2026-07-18T09:20:31+02:00"
    assert by_id["ben/IMG_0001.jpg"]["taken_at"] == "2026-07-04T14:03:12-04:00"
    assert by_id["ben/canon.jpg"]["taken_at"] == "2026-07-18T11:30:00"
    assert by_id["ben/bare.jpg"]["taken_at"] is None
    rows = dict(db(supa, "SELECT id, taken_offset_min FROM photos WHERE day_id = %s", (day["id"],)))
    assert rows == {"ben/berlin.jpg": 120, "ben/IMG_0001.jpg": -240, "ben/canon.jpg": None, "ben/bare.jpg": None}

    for p in remote:
        assert urlparse(p["url"]).path.startswith("/storage/v1/object/sign/photos/") and "token=" in p["url"]
        got = httpx.get(p["url"])
        assert got.status_code == 200 and got.content == local_bytes[p["id"]]
        assert max(cv2.imdecode(np.frombuffer(got.content, np.uint8), cv2.IMREAD_COLOR).shape[:2]) <= 1024
    thumb = files.SupabaseFiles().read(day["id"], "thumbs/640/photos/ben/IMG_0001.jpg")
    assert cv2.imdecode(np.frombuffer(thumb, np.uint8), cv2.IMREAD_COLOR).shape[:2] == (853, 640)
    assert httpx.get(remote[0]["url"].replace("token=", "token=x")).status_code != 200   # the signature matters


def test_duplicate_photo_by_sha256(api, users, supa):
    import files

    host, guest = users["host"], users["guest"]
    day = make_day(api, host)
    join(api, day, host, "Mia", "fuchsia", host="true")
    join(api, day, guest, "Ben", "tangerine", t=day["invite_token"])
    jpeg = BEN_PHOTO.read_bytes()
    assert [p["id"] for p in upload(api, day, guest, "ben", ("a.jpg", jpeg)).json()["added"]] == ["ben/a.jpg"]
    # the same photo under another name, and from another person: one photo in the day
    again = upload(api, day, guest, "ben", ("b.jpg", jpeg)).json()
    assert again["added"] == [] and again["skipped"] == [{"file": "b.jpg", "reason": "already added"}]
    assert upload(api, day, host, "mia", ("c.jpg", jpeg)).json()["skipped"][0]["reason"] == "already added"
    # another photo under a taken name gets -2
    other = next(f for f in sorted(BEN_PHOTO.parent.glob("*.jpg")) if f != BEN_PHOTO).read_bytes()
    assert [p["id"] for p in upload(api, day, guest, "ben", ("a.jpg", other)).json()["added"]] == ["ben/a-2.jpg"]

    rows = db(supa, "SELECT id, sha256 FROM photos WHERE day_id = %s ORDER BY id", (day["id"],))
    fs = files.SupabaseFiles()
    assert [(i, s) for i, s in rows] == [(i, hashlib.sha256(fs.read(day["id"], f"photos/{i}")).hexdigest()) for i, _ in rows]
    assert [i for i, _ in rows] == ["ben/a-2.jpg", "ben/a.jpg"]
    assert not fs.exists(day["id"], "photos/ben/b.jpg") and not fs.exists(day["id"], "photos/mia/c.jpg")


# ------------------------------------------------------------------ the build (step 3)
def berlin_on_supabase(host) -> str:
    """The Berlin test day in the local stack, as the Berlin days on lore got there: a local copy (conftest.berlin_day,
    with its ceremony cached) moved in with tools/move_day.py, host as its host and Mia. Returns the day id."""
    from conftest import berlin_day
    from tools import move_day

    day_id = berlin_day()
    move_day.move(day_id, host["id"], say=lambda *a: None)
    return day_id


def wait_for(c, day, user, timeout=180):
    import time

    t0 = time.time()
    while time.time() - t0 < timeout:
        job = c.get(f"/api/days/{day['id']}/build", headers=h(user)).json()
        if job["status"] in ("done", "error"):
            return job
        time.sleep(0.2)
    raise AssertionError("the build didn't finish")


def add_job(supa, day_id, status, age_seconds=0, running_step=None) -> str:
    """A job row as another API instance would leave it, last updated age_seconds ago."""
    import secrets

    import jobs

    job_id = secrets.token_hex(6)
    progress = jobs.new_progress("nature", True)
    if running_step is not None:
        progress["steps"][running_step]["status"] = "running"
    db(supa, "INSERT INTO jobs (id, day_id, status, progress, updated_at) VALUES (%s, %s, %s, %s::jsonb, "
             "now() - %s * interval '1 second') RETURNING id", (job_id, day_id, status, json.dumps(progress), age_seconds))
    return job_id


def no_work_left():
    import store

    work = store.data_dir() / "work"
    return not work.exists() or not any(work.iterdir())


needs_berlin_cache = pytest.mark.skipif(not (BERLIN / "out" / "day.json").is_file(), reason="testdata/berlin-day/out missing")


@needs_berlin_cache
def test_cached_build_of_berlin_on_supabase(api, users, supa, no_network):
    """The Berlin day builds on Supabase for $0.00 with Gemini blocked, from a download of the day, and the build
    uploads nothing: every out/ file in Storage is the local copy's file, untouched (same MD5 and time)."""
    import dayfolder
    import files
    import store

    host = users["host"]
    day_id = berlin_on_supabase(host)
    day = api.get(f"/api/days/{day_id}", headers=h(host)).json()
    assert day["host_person"] == "mia" and day["built"] is True and (day["me"], day["is_host"]) == ("mia", True)
    people = db(supa, "SELECT id, user_id::text, name, pronouns, color FROM people WHERE day_id = %s ORDER BY seq", (day["id"],))
    profiles = json.loads((BERLIN / "people.json").read_text())
    assert [(i, n, p, c) for i, _, n, p, c in people] == [(k, v["name"], v["pronouns"], v["color"]) for k, v in profiles.items()]
    assert {i: u for i, u, *_ in people} == {"mia": host["id"], "jonas": None, "ben": None, "lea": None}
    fs = files.SupabaseFiles()
    stored = fs.list(day["id"], "photos")
    assert all(dayfolder.etag_md5(stored[f"photos/{p.parent.name}/{p.name}"]) == dayfolder.md5(p.read_bytes())
               for p in (BERLIN / "photos").glob("*/*.jpg"))   # as stored: the descriptions are keyed by these bytes
    assert len(fs.list(day["id"], "thumbs")) == len(stored)

    before = fs.list(day["id"], "out")
    assert {rel: dayfolder.etag_md5(m) for rel, m in before.items()} == dayfolder.out_files(store.day_dir(day_id))

    est = api.post(f"/api/days/{day['id']}/build/estimate", headers=h(host)).json()
    assert est["total"] == 0 and all(s["cached"] for s in est["steps"]) and (est["photos"], est["places"]) == (34, 3)
    r = api.post(f"/api/days/{day['id']}/build", json={}, headers=h(host))
    assert r.status_code == 202 and r.json()["paid"] is False, r.text
    job = wait_for(api, day, host)
    assert job["status"] == "done", job
    assert [s["status"] for s in job["steps"]] == ["done"] * 15 and job["cost_so_far"] == 0
    assert {s["key"]: s["detail"] for s in job["steps"]}["describe"] == "25 photos · cached"
    assert no_network == []

    after = fs.list(day["id"], "out")
    changed = sorted(rel for rel in before.keys() | after.keys() if before.get(rel) != after.get(rel))
    # nothing else uploaded or deleted: same eTag, size and time for every file. Only the script review page (for
    # reading, not a cache) is rewritten for what this build ran, titled with the day folder's name, as locally
    assert changed == ["out/script/review.html"]
    assert f"Script review: {day['id']}".encode() in fs.read(day["id"], "out/script/review.html")
    assert no_work_left()
    ep = api.get(f"/api/days/{day['id']}/episode", headers=h(host)).json()
    assert ep["day"]["genre"] == "nature" and len(ep["places"]) == 3 and "token=" in ep["photos"][0]["url"]


@needs_berlin_cache
def test_blocked_build_stops_on_a_cache_miss_on_supabase(api, users, supa, no_network):
    """If the estimate were wrong, a free build on Supabase errors instead of calling Gemini."""
    import files
    import jobs

    host = users["host"]
    day_id = berlin_on_supabase(host)
    fs = files.SupabaseFiles()
    ceremony = [rel for rel in fs.list(day_id, "out/awards/cache") if rel.split("/")[-1].startswith("nature.")]
    assert ceremony
    fs.delete(day_id, ceremony)   # the awards call is now uncached
    job_id = add_job(supa, day_id, "queued")
    jobs.run_job(job_id, day_id, "nature", blocked=True)   # downloads the day itself
    job = api.get(f"/api/days/{day_id}/build", headers=h(host)).json()
    assert job["status"] == "error" and "Stopped before an unexpected model call" in job["error"]
    assert {s["key"]: s["status"] for s in job["steps"]}["awards"] == "error"
    assert no_network == [] and no_work_left()


def test_second_build_while_one_runs(api, users, supa):
    """A day with a queued or running build can't start another (paying twice); nothing is downloaded for it."""
    host = users["host"]
    day = make_day(api, host)
    join(api, day, host, "Mia", "fuchsia", host="true")
    upload(api, day, host, "mia", ("a.jpg", BEN_PHOTO.read_bytes()))
    running = add_job(supa, day["id"], "running", running_step=0)
    r = api.post(f"/api/days/{day['id']}/build", json={"confirm_paid": True}, headers=h(host))
    assert r.status_code == 409 and r.json()["detail"]["job"]["id"] == running
    assert db(supa, "SELECT count(*) FROM jobs WHERE day_id = %s", (day["id"],))[0][0] == 1
    assert no_work_left()


@needs_berlin_cache
def test_paid_builds_capped_per_login(api, users, supa, no_network, monkeypatch):
    """At most 3 paid builds per login (money): a paid build that fails before spending gives its build back, one that
    spent keeps it counted, the 4th is refused before a job exists, and a free (all cached) build still runs. The
    pipeline is faked for the paid builds: nothing here can make a model call."""
    import jobs

    host, real_build = users["host"], jobs.build.build
    day = make_day(api, host)
    join(api, day, host, "Mia", "fuchsia", host="true")
    upload(api, day, host, "mia", ("a.jpg", BEN_PHOTO.read_bytes()))   # uncached: this day's build is paid
    used = lambda: (db(supa, "SELECT used FROM paid_builds WHERE user_id = %s", (host["id"],)) or [(0,)])[0][0]

    def fails_before_spending(day, genre, on_step=None, **kw):
        raise RuntimeError("boom")

    def fails_after_spending(day, genre, on_step=None, **kw):
        on_step("describe", "running", {})
        on_step("describe", "done", {"detail": "1 photo", "cost": 0.0025})
        raise RuntimeError("boom")

    try:
        db(supa, "INSERT INTO paid_builds (user_id, used) VALUES (%s, 2) RETURNING used", (host["id"],))
        est = api.post(f"/api/days/{day['id']}/build/estimate", headers=h(host)).json()
        assert est["paid"] is True and (est["builds_left"], est["build_limit"]) == (1, 3)
        for fake, after in ((fails_before_spending, 2), (fails_after_spending, 3)):
            monkeypatch.setattr(jobs.build, "build", fake)
            r = api.post(f"/api/days/{day['id']}/build", json={"confirm_paid": True}, headers=h(host))
            assert r.status_code == 202 and r.json()["paid"] is True, r.text
            assert wait_for(api, day, host)["status"] == "error"
            assert used() == after

        jobs_before = db(supa, "SELECT count(*) FROM jobs WHERE day_id = %s", (day["id"],))[0][0]
        r = api.post(f"/api/days/{day['id']}/build", json={"confirm_paid": True}, headers=h(host))
        assert r.status_code == 429 and r.json()["detail"]["code"] == "build_limit", r.text
        assert "all 3 builds" in r.json()["detail"]["message"]
        assert db(supa, "SELECT count(*) FROM jobs WHERE day_id = %s", (day["id"],))[0][0] == jobs_before
        assert used() == 3 and no_work_left()
        assert api.post(f"/api/days/{day['id']}/build/estimate", headers=h(host)).json()["builds_left"] == 0

        monkeypatch.setattr(jobs.build, "build", real_build)   # the real pipeline: the cached Berlin day builds for $0.00, blocked, and doesn't count
        day_id = berlin_on_supabase(host)
        r = api.post(f"/api/days/{day_id}/build", json={}, headers=h(host))
        assert r.status_code == 202 and r.json()["paid"] is False, r.text
        assert wait_for(api, {"id": day_id}, host)["status"] == "done"
        assert used() == 3 and no_network == []
    finally:
        db(supa, "DELETE FROM paid_builds WHERE user_id = %s RETURNING used", (host["id"],))


def test_stale_job_recovery_spares_fresh_jobs(api, users, supa):
    """With several API instances, recovery only fails jobs whose instance stopped sending heartbeats."""
    import jobs

    host = users["host"]
    fresh_day, stale_day = make_day(api, host, "Fresh"), make_day(api, host, "Stale")
    fresh = add_job(supa, fresh_day["id"], "running", age_seconds=jobs.HEARTBEAT_SECONDS * 2, running_step=3)
    stale = add_job(supa, stale_day["id"], "running", age_seconds=jobs.STALE_SECONDS + 60, running_step=3)
    jobs.recover()
    rows = dict(db(supa, "SELECT id, status FROM jobs WHERE id IN (%s, %s)", (fresh, stale)))
    assert rows == {fresh: "running", stale: "error"}
    got = api.get(f"/api/days/{stale_day['id']}/build", headers=h(host)).json()
    assert got["error"] == "interrupted" and got["steps"][3]["status"] == "error"
    assert api.get(f"/api/days/{fresh_day['id']}/build", headers=h(host)).json()["status"] == "running"


# ------------------------------------------------------------------ never a hosted project (step 5)
def test_tests_never_reach_a_hosted_project(tmp_path):
    """A developer's .env holds the hosted project's settings, and the app loads them by default (store.load_env_file). The
    tests never get them: conftest turns the loading off and drops a shell's hosted settings, a local stack's settings
    are never topped up with a hosted project's keys, and the Supabase tests skip for anything not on this machine."""
    import store

    hosted = {"SUPABASE_URL": "https://abcdefghijklmnopqrst.supabase.co",
              "SUPABASE_PUBLISHABLE_KEY": "sb_publishable_hosted", "SUPABASE_SECRET_KEY": "sb_secret_hosted",
              "DATABASE_URL": "postgresql://postgres.abcdefghijklmnopqrst:pw@aws-0-eu-west-1.pooler.supabase.com:5432/postgres"}
    env_file = tmp_path / ".env"
    env_file.write_text("GEMINI_API_KEY=x\n" + "".join(f"{k}={v}\n" for k, v in hosted.items()))

    assert os.environ["REMEMBER_WHEN_DOTENV"] == "0"
    assert all(on_this_machine(os.environ[k]) for k in ("SUPABASE_URL", "DATABASE_URL") if os.environ.get(k))
    environ = {"REMEMBER_WHEN_DOTENV": os.environ["REMEMBER_WHEN_DOTENV"]}
    assert store.load_env_file(env_file, environ) == [] and environ == {"REMEMBER_WHEN_DOTENV": "0"}
    # without the switch the file would be read (so the switch is what keeps it out of the tests) ...
    environ = {}
    assert store.load_env_file(env_file, environ) == list(hosted) and environ == hosted
    # ... but never on top of a local stack's settings, not even the keys
    local = {"SUPABASE_URL": "http://127.0.0.1:54321", "DATABASE_URL": "postgresql://postgres:postgres@127.0.0.1:54322/postgres"}
    environ = dict(local)
    assert store.load_env_file(env_file, environ) == [] and environ == local

    for cfg in (hosted, {**local, "SUPABASE_URL": hosted["SUPABASE_URL"]}, {**local, "DATABASE_URL": hosted["DATABASE_URL"]}):
        with pytest.raises(pytest.skip.Exception, match="isn't on this machine"):
            refuse_hosted(cfg)
    refuse_hosted(local)


# ------------------------------------------------------------------ moving a local day (step 5)
@needs_berlin_cache
def test_move_a_local_day_keeps_it_free(supa_env, supa, users, monkeypatch, no_network, tmp_path, capsys):
    """A local day moves into Supabase with its id, people, photo rows and files, and builds there for $0.00 with
    Gemini blocked, also when local mode rewrote its people.json in the indented layout (which changes the day-inputs
    key). A move that fails half-way leaves nothing behind; a second move of the same day is refused."""
    import re

    from fastapi.testclient import TestClient

    import cli
    import dayfolder
    import days
    import files
    import main
    import store
    from conftest import berlin_day
    from tools import move_day

    host = users["host"]
    fields = ("id", "person_id", "file", "taken_at", "lat", "lng", "has_time", "has_place")
    person_fields = ("id", "name", "pronouns", "color", "has_selfie", "consent", "photo_count")

    # a local Berlin day whose people.json local mode rewrote (as after someone joins), built locally for free
    monkeypatch.setenv("REMEMBER_WHEN_BACKEND", "local")
    with TestClient(main.app) as c:
        day_id = berlin_day()
        folder = store.day_dir(day_id)
        with store.SqliteRepo() as r:
            days.write_people_json(r, day_id)
            people, rows = r.people(day_id), r.photos(day_id)
        assert (folder / "people.json").read_text() != dayfolder.people_json_text(people)   # the indented layout
        assert cli.main(["run-day", str(folder)]) == 0                                     # blocked, free
        assert move_day.estimate(folder, "nature")["total"] == 0
        local_day = c.get(f"/api/days/{day_id}").json()
        local_photos = c.get(f"/api/days/{day_id}/photos").json()
    # the problem is real: downloaded from Supabase as it is, the day would count its cached script and awards
    move_day.stage(folder, tmp_path / "check" / day_id, people, rows)
    assert move_day.estimate(tmp_path / "check" / day_id, "nature")["total"] > 0

    def in_supabase():
        return (db(supa, "SELECT count(*) FROM days WHERE id = %s", (day_id,))[0][0],
                sum(len(fs.list(day_id, top)) for top in ("photos", "selfies", "thumbs", "out")))

    # half-way: the upload breaks after some files; the rows and files already made are deleted again
    fs = files.SupabaseFiles()
    real_put, puts = files.SupabaseFiles.put, []

    def flaky_put(self, *args, **kw):
        puts.append(args[1])
        if len(puts) == 40:
            raise RuntimeError("the network went away")
        return real_put(self, *args, **kw)

    monkeypatch.setattr(files.SupabaseFiles, "put", flaky_put)
    with pytest.raises(RuntimeError, match="network went away"):
        cli.main(["move", day_id, "--host-user", host["id"]])
    assert len(puts) >= 40 and in_supabase() == (0, 0)
    monkeypatch.setattr(files.SupabaseFiles, "put", real_put)
    capsys.readouterr()

    assert cli.main(["move", day_id, "--host-user", host["id"]]) == 0
    out = capsys.readouterr().out
    assert "Refreshing the day's inputs" in out and re.search(r"Total\s+\$0\.00", out), out
    assert store.supabase()

    with TestClient(main.app) as c:
        got = c.get(f"/api/days/{day_id}", headers=h(host)).json()
        keys = ("id", "name", "date", "genre", "host_person", "built", "has_episode")
        assert {k: got[k] for k in keys} == {k: local_day[k] for k in keys}
        assert (got["me"], got["is_host"]) == ("mia", True) and len(got["invite_token"]) >= 22
        assert [{k: p[k] for k in person_fields} for p in got["people"]] == [{k: p[k] for k in person_fields} for p in local_day["people"]]
        remote_photos = c.get(f"/api/days/{day_id}/photos", headers=h(host)).json()
        assert [{k: p[k] for k in fields} for p in remote_photos] == [{k: p[k] for k in fields} for p in local_photos]

        est = c.post(f"/api/days/{day_id}/build/estimate", headers=h(host)).json()
        assert est["total"] == 0 and all(s["cached"] for s in est["steps"])
        r = c.post(f"/api/days/{day_id}/build", json={}, headers=h(host))
        assert r.status_code == 202 and r.json()["paid"] is False, r.text
        job = wait_for(c, {"id": day_id}, host)
        assert job["status"] == "done" and job["cost_so_far"] == 0, job
    assert no_network == []

    users_of = dict(db(supa, "SELECT id, user_id::text FROM people WHERE day_id = %s", (day_id,)))
    assert users_of == {"mia": host["id"], "jonas": None, "ben": None, "lea": None}
    stored = fs.list(day_id, "photos")   # as stored, byte for byte: the cached descriptions are keyed by these bytes
    assert {rel: dayfolder.etag_md5(m) for rel, m in stored.items()} == {p["file"]: dayfolder.md5((folder / p["file"]).read_bytes()) for p in rows}
    assert len(fs.list(day_id, "thumbs")) == len(rows) and len(fs.list(day_id, "selfies")) == 4

    assert cli.main(["move", day_id, "--host-user", host["id"]]) == 1   # already there
    assert "already has a day" in capsys.readouterr().err


# ------------------------------------------------------------------ demo login, delete day, give-day
def test_demo_account_reads_one_day_and_changes_nothing(api, users, supa, monkeypatch):
    """The demo login gives a normal, non-anonymous session marked demo (app_metadata, which only the secret key sets),
    always the same user. That login sees exactly the demo day, as its host but without the invite token, and every
    change or paid call answers 403: no new day, no build or estimate, no upload, join, rename, narrator pick, delete
    or merge. Other days are missing for it, also with their invite token. Local mode has no demo login."""
    import jwt
    from fastapi.testclient import TestClient

    import demo
    import main

    host = users["host"]
    day = make_day(api, host, "Demo day")
    other = make_day(api, host, "Someone's day")
    assert join(api, day, host, "Mia", "fuchsia", host="true").status_code == 201
    monkeypatch.setenv("REMEMBER_WHEN_DEMO_DAY", day["id"])
    try:
        r = api.post("/api/demo-login")
        assert r.status_code == 200, r.text
        s = r.json()
        assert set(s) == {"access_token", "refresh_token", "expires_in", "expires_at", "token_type"}
        claims = jwt.decode(s["access_token"], options={"verify_signature": False})
        assert claims["is_anonymous"] is False and claims["app_metadata"]["demo"] is True
        again = jwt.decode(api.post("/api/demo-login").json()["access_token"], options={"verify_signature": False})
        assert again["sub"] == claims["sub"]
        me = {"Authorization": f"Bearer {s['access_token']}"}

        mine = api.get("/api/days", headers=me).json()
        assert [(d["id"], d["is_host"]) for d in mine] == [(day["id"], True)]
        base = f"/api/days/{day['id']}"
        got = api.get(base, headers=me).json()
        assert (got["me"], got["is_host"]) == ("mia", True) and "invite_token" not in got
        assert api.get(base + "/photos", headers=me).status_code == 200
        assert api.get(base + "/build", headers=me).status_code == 200
        for url in (f"/api/days/{other['id']}", f"/api/days/{other['id']}?t={other['invite_token']}"):
            assert api.get(url, headers=me).status_code == 404

        refused = [
            api.post("/api/days", json={"name": "Mine", "date": "2026-07-18"}, headers=me),
            api.patch(base, json={"name": "Renamed", "genre": "sports"}, headers=me),
            api.delete(base, headers=me),
            api.post(base + "/build/estimate", headers=me),
            api.post(base + "/build", json={"confirm_paid": True}, headers=me),
            api.post(base + "/people", data={"name": "Ben", "color": "tangerine", "t": other["invite_token"]}, headers=me),
            api.post(f"/api/days/{other['id']}/people", data={"name": "Ben", "color": "tangerine", "t": other["invite_token"]}, headers=me),
            api.delete(base + "/people/mia", headers=me),
            api.post(base + "/people/mia/photos", headers=me, files=[("files", ("a.jpg", BEN_PHOTO.read_bytes(), "image/jpeg"))]),
            api.post("/api/me/merge", json={"from_token": users["anon"]["token"]}, headers=me),
        ]
        assert [x.status_code for x in refused] == [403] * len(refused)
        after = api.get(base, headers=h(host)).json()
        assert (after["name"], after["genre"], len(after["people"])) == ("Demo day", "nature", 1)
        assert db(supa, "SELECT count(*) FROM days WHERE host_user = %s", (claims["sub"],))[0][0] == 0
        assert db(supa, "SELECT count(*) FROM jobs WHERE day_id = %s", (day["id"],))[0][0] == 0
        assert db(supa, "SELECT count(*) FROM people WHERE user_id = %s", (claims["sub"],))[0][0] == 0

        monkeypatch.setenv("REMEMBER_WHEN_BACKEND", "local")
        assert TestClient(main.app).post("/api/demo-login").status_code == 404
    finally:
        monkeypatch.setenv("REMEMBER_WHEN_BACKEND", "supabase")
        for user_id, in db(supa, "SELECT id::text FROM auth.users WHERE email = %s", (demo.DEMO_EMAIL,)):
            delete_user(supa, user_id)


def objects_under(day_id: str) -> dict[str, list[str]]:
    """Every Storage object under the day's prefix, per bucket."""
    import files

    fs = files.SupabaseFiles()
    with fs._http() as http:
        return {bucket: sorted(fs._keys(http, bucket, day_id)) for bucket in ("photos", "builds")}


def test_delete_day_host_only_and_complete(api, users, supa):
    """Only the host deletes a day (403 for a member, 404 for anyone else), never while a build runs (409); then no
    row of it is left in any table and no object under it in either bucket."""
    import files

    host, guest, outsider = users["host"], users["guest"], users["outsider"]
    day = make_day(api, host)
    keep = make_day(api, host, "Another day")
    assert join(api, day, host, "Mia", "fuchsia", host="true").status_code == 201
    assert join(api, day, guest, "Ben", "tangerine", t=day["invite_token"],
                consent="true").status_code == 201
    assert upload(api, day, guest, "ben", ("a.jpg", BEN_PHOTO.read_bytes())).status_code == 201
    fs = files.SupabaseFiles()
    fs.put(day["id"], "selfies/ben.jpg", BEN_PHOTO.read_bytes())
    fs.put(day["id"], "out/map.json", b"{}", "application/json")
    fs.put(keep["id"], "out/map.json", b"{}", "application/json")
    before = objects_under(day["id"])
    assert len(before["photos"]) == 3 and before["builds"] == [f"{day['id']}/out/map.json"]

    url = f"/api/days/{day['id']}"
    assert api.delete(url, headers=h(guest)).status_code == 403
    assert api.delete(url, headers=h(outsider)).status_code == 404
    assert api.delete(url).status_code == 401
    job = add_job(supa, day["id"], "running", running_step=0)
    assert api.delete(url, headers=h(host)).status_code == 409
    db(supa, "UPDATE jobs SET status = 'done' WHERE id = %s RETURNING id", (job,))
    assert objects_under(day["id"]) == before   # nothing was deleted by the refused calls

    r = api.delete(url, headers=h(host))
    assert r.status_code == 200 and r.json() == {"id": day["id"], "files_deleted": True}, r.text
    for table, col in (("days", "id"), ("people", "day_id"), ("photos", "day_id"), ("jobs", "day_id")):
        assert db(supa, f"SELECT count(*) FROM {table} WHERE {col} = %s", (day["id"],))[0][0] == 0, table
    assert objects_under(day["id"]) == {"photos": [], "builds": []}
    assert api.get(url, headers=h(host)).status_code == 404 and api.get(url, headers=h(guest)).status_code == 404
    assert [d["id"] for d in api.get("/api/days", headers=h(host)).json()] == [keep["id"]]
    assert objects_under(keep["id"])["builds"] == [f"{keep['id']}/out/map.json"]   # the other day is untouched



def test_remove_person_who_may_and_complete(api, users, supa):
    """The host removes anyone but their own person (409: delete the day instead), a guest only themselves (403 for
    someone else), anyone else gets 404, never while a build runs (409). Removing deletes the person's rows, photos,
    small copies and selfie, and their photos leave the built episode."""
    import files

    host, guest, outsider = users["host"], users["guest"], users["outsider"]
    day = make_day(api, host)
    assert join(api, day, host, "Mia", "fuchsia", host="true").status_code == 201
    selfie = {"selfie": ("me.jpg", (BERLIN / "selfies" / "ben.jpg").read_bytes(), "image/jpeg")}
    r = api.post(f"/api/days/{day['id']}/people", headers=h(guest), files=selfie,
                 data={"name": "Ben", "color": "tangerine", "consent": "true", "t": day["invite_token"]})
    assert r.status_code == 201 and r.json()["has_selfie"], r.text
    assert upload(api, day, guest, "ben", ("a.jpg", BEN_PHOTO.read_bytes())).status_code == 201
    fs = files.SupabaseFiles()
    fs.put(day["id"], "out/episode-nature.json", json.dumps({"day": {"genre": "nature"}, "places": [], "awards": None,
        "photos": [{"id": "p01", "file": "photos/ben/a.jpg", "by": "ben"}]}).encode(), "application/json")
    before = objects_under(day["id"])
    assert before["photos"] == sorted(f"{day['id']}/{rel}" for rel in
                                      ("photos/ben/a.jpg", "thumbs/640/photos/ben/a.jpg", "selfies/ben.jpg"))
    assert len(api.get(f"/api/days/{day['id']}/episode", headers=h(host)).json()["photos"]) == 1

    url = f"/api/days/{day['id']}/people"
    assert api.delete(f"{url}/ben").status_code == 401
    assert api.delete(f"{url}/ben", headers=h(outsider)).status_code == 404
    assert api.delete(f"{url}/mia", headers=h(guest)).status_code == 403
    r = api.delete(f"{url}/mia", headers=h(host))
    assert r.status_code == 409 and "delete the day" in r.json()["detail"]
    job = add_job(supa, day["id"], "running", running_step=0)
    assert api.delete(f"{url}/ben", headers=h(host)).status_code == 409
    db(supa, "UPDATE jobs SET status = 'done' WHERE id = %s RETURNING id", (job,))
    # a guest leaves: only their own person goes, and the day is closed to them afterwards
    assert join(api, day, outsider, "Lea", "emerald", t=day["invite_token"]).status_code == 201
    assert api.delete(f"{url}/ben", headers=h(outsider)).status_code == 403
    assert api.delete(f"{url}/lea", headers=h(outsider)).status_code == 200
    assert api.get(f"/api/days/{day['id']}", headers=h(outsider)).status_code == 404
    assert objects_under(day["id"]) == before   # nothing of Ben's was deleted by the refused calls

    r = api.delete(f"{url}/ben", headers=h(host))
    assert r.status_code == 200 and r.json() == {"id": "ben", "files_deleted": True}, r.text
    assert db(supa, "SELECT id FROM people WHERE day_id = %s ORDER BY id", (day["id"],)) == [("mia",)]
    assert db(supa, "SELECT count(*) FROM photos WHERE day_id = %s", (day["id"],))[0][0] == 0
    assert objects_under(day["id"])["photos"] == []
    got = api.get(f"/api/days/{day['id']}", headers=h(host)).json()
    assert got["host_person"] == "mia" and [p["id"] for p in got["people"]] == ["mia"]
    assert api.get(f"/api/days/{day['id']}/episode", headers=h(host)).json()["photos"] == []
    assert api.get(f"/api/days/{day['id']}", headers=h(guest)).status_code == 404

@needs_berlin_cache
def test_give_day_keeps_berlin_free(supa_env, supa, users, capsys, no_network):
    """give-day hands the Berlin day to another login (host and host person) without changing people.json, so its
    build stays at $0.00; a login that already is someone else in the day is refused, with nothing changed."""
    import re

    from fastapi.testclient import TestClient

    import cli
    import dayfolder
    import main
    import store_pg

    host, guest, outsider = users["host"], users["guest"], users["outsider"]
    day_id = berlin_on_supabase(host)
    with store_pg.PgRepo() as r:
        people_json = dayfolder.people_json_text(r.people(day_id))
    capsys.readouterr()

    assert cli.main(["give-day", day_id, "--to-user", guest["id"]]) == 0
    out = capsys.readouterr().out
    assert "'mia' is theirs" in out and re.search(r"Total\s+\$0\.00", out), out
    with store_pg.PgRepo() as r:
        assert dayfolder.people_json_text(r.people(day_id)) == people_json   # names, pronouns, colours, order
    assert db(supa, "SELECT host_user::text FROM days WHERE id = %s", (day_id,))[0][0] == guest["id"]
    assert dict(db(supa, "SELECT id, user_id::text FROM people WHERE day_id = %s", (day_id,))) == {
        "mia": guest["id"], "jonas": None, "ben": None, "lea": None}
    with TestClient(main.app) as c:
        got = c.get(f"/api/days/{day_id}", headers=h(guest)).json()
        assert (got["me"], got["is_host"]) == ("mia", True)
        assert c.get(f"/api/days/{day_id}", headers=h(host)).status_code == 404   # the earlier host has no person left
        db(supa, "UPDATE people SET user_id = %s WHERE day_id = %s AND id = 'ben' RETURNING id", (outsider["id"], day_id))
    assert cli.main(["give-day", day_id, "--to-user", outsider["id"]]) == 1
    assert "already 'ben'" in capsys.readouterr().err
    assert db(supa, "SELECT host_user::text FROM days WHERE id = %s", (day_id,))[0][0] == guest["id"]
    assert no_network == []
