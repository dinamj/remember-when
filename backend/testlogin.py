"""The team's test login: "Continue as test user" on the landing page signs in as a shared test
account in one click, without Google and without a password. For `lore`, the team's dev/test project; never for a
release.

Only when switched on: Supabase backend and TEST_LOGIN=1 in the server's environment (or the repo's .env,
store.load_env_file). Otherwise /api/config doesn't offer it and POST /api/test-login answers 404, as for any
unknown route.

How the session is made (suggestion, Claude): with the secret key, the server makes sure the test user exists (Auth
admin API: email confirmed, no password), asks Auth for a magic link (admin generate_link, which sends no email) and
redeems that link's hashed token itself (POST /auth/v1/verify). Auth answers with a normal session, which goes to the
browser; supabase-js takes it with setSession(). So no password exists anywhere: not in the repo, not in the browser,
not in .env. The link is single use and redeemed at once.

The test users are ordinary email users (not anonymous), so every API rule applies to them unchanged; their days are
theirs like anyone's. user_metadata only carries the name the account menu shows, never anything the API decides on.

Risk: whoever reaches the API can click it, e.g. everyone on the Wi-Fi with ./dev.sh --lan, and then sees and changes
the test users' days. Fine for a dev project with made-up data; never set TEST_LOGIN on a project with real people.
"""
import os
from typing import Literal

import httpx
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

import store

router = APIRouter()

# Fixed addresses on example.com, which can't receive mail, so a magic link could never reach anyone even if Auth sent one.
# Named after two of the Berlin test day's people: on lore, Ben hosts berlin-test-day-j3w7 and is its
# Ben, Mia is its Mia, and Ben is the fourth person of new-york-day-9ybf.
TEST_USERS = {1: ("test-user-1@example.com", "Ben"), 2: ("test-user-2@example.com", "Mia")}


def enabled() -> bool:
    return store.supabase() and os.environ.get("TEST_LOGIN", "").strip() == "1"


class TestLoginIn(BaseModel):
    user: Literal[1, 2] = 1


def auth_call(http: httpx.Client, method: str, path: str, key: str, body: dict) -> httpx.Response:
    try:
        return http.request(method, f"{os.environ['SUPABASE_URL'].rstrip('/')}/auth/v1{path}", json=body,
                            headers={"apikey": key})
    except httpx.HTTPError:
        raise HTTPException(503, "Can't reach the sign-in service right now. Try again in a moment.")


def failed(what: str, r: httpx.Response) -> HTTPException:
    # Auth's own message (no secret in it) goes to the server log; the browser gets one sentence
    print(f"[test-login] {what} failed: HTTP {r.status_code} {r.text[:300]}", flush=True)
    return HTTPException(502, "The test login didn't work. See the API's log.")


@router.post("/test-login")
def test_login(body: TestLoginIn):
    """A session for test user 1 or 2: {access_token, refresh_token, expires_in, expires_at, token_type}."""
    if not enabled():
        raise HTTPException(404, "Not Found")   # the same answer as for a route that doesn't exist
    email, name = TEST_USERS[body.user]
    secret = os.environ["SUPABASE_SECRET_KEY"]
    with httpx.Client(timeout=15) as http:
        # make sure the user exists; "already registered" is the usual answer after the first time
        r = auth_call(http, "POST", "/admin/users", secret,
                      {"email": email, "email_confirm": True, "user_metadata": {"name": name}})
        if r.status_code != 200 and not (r.status_code == 422 and r.json().get("error_code") == "email_exists"):
            raise failed("creating the test user", r)
        r = auth_call(http, "POST", "/admin/generate_link", secret, {"type": "magiclink", "email": email})
        if r.status_code != 200 or not r.json().get("hashed_token"):
            raise failed("making the magic link", r)
        r = auth_call(http, "POST", "/verify", os.environ.get("SUPABASE_PUBLISHABLE_KEY") or secret,
                      {"type": "magiclink", "token_hash": r.json()["hashed_token"]})
        if r.status_code != 200 or not r.json().get("access_token"):
            raise failed("redeeming the magic link", r)
    s = r.json()
    return {k: s.get(k) for k in ("access_token", "refresh_token", "expires_in", "expires_at", "token_type")}
