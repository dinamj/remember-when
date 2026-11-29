"""The demo login (for the live demo): "Try the demo" on the landing page signs anyone into
one shared demo account in one click, without Google and without a password. Supabase backend only; in the deployed
app too, with no switch. It replaced the team's test login (test users Ben and Mia, TEST_LOGIN=1).

What the demo account may do (enforced here and in auth.py / days.py, the app's dialogs only explain it):
- see exactly one day, the demo day (demo_day()), as its host would see it (people, photos, Watch), but without the
  invite link;
- nothing else: every other day answers 404 as for anyone outside it (also with an invite token), "Your days" lists
  only the demo day, and every request that isn't GET or HEAD answers 403 (auth.caller). So no new day, no build, no upload,
  no join, no narrator change, no delete, no paid call.
The demo account owns nothing: the demo day stays with its real host. No row points at the demo user.

How the API knows the demo account: app_metadata.demo = true on its Auth user. Only the secret key can set
app_metadata (users can edit user_metadata, never app_metadata), and Auth copies it into every access token.

Which day: REMEMBER_WHEN_DEMO_DAY (environment or .env; ./deploy.sh passes it to Cloud Run). Unset, there is no demo
day and the demo login answers 503. Swap in another: build it under any login, set the variable to its id, ./deploy.sh.

How the session is made (as the test login did): with the secret key, the server makes sure the demo user exists
(Auth admin API: email confirmed, no password, app_metadata.demo), asks Auth for a magic link (admin generate_link,
which sends no email) and redeems that link's hashed token itself (POST /auth/v1/verify). Auth answers with a normal
session, which goes to the browser; supabase-js takes it with setSession(). No password exists anywhere.
"""
import os

import httpx
from fastapi import APIRouter, HTTPException

import store

router = APIRouter()


def demo_day() -> str | None:
    """The one day the demo account sees (REMEMBER_WHEN_DEMO_DAY), or None when it isn't set."""
    return (store.setting("DEMO_DAY") or "").strip() or None


# example.com can't receive mail, so a magic link could never reach anyone even if Auth sent one
DEMO_EMAIL = "demo@example.com"
DEMO_NAME = "Demo"


def auth_call(http: httpx.Client, method: str, path: str, key: str, body: dict) -> httpx.Response:
    try:
        return http.request(method, f"{os.environ['SUPABASE_URL'].rstrip('/')}/auth/v1{path}", json=body,
                            headers={"apikey": key})
    except httpx.HTTPError:
        raise HTTPException(503, "Can't reach the sign-in service right now. Try again in a moment.")


def failed(what: str, r: httpx.Response) -> HTTPException:
    # Auth's own message (no secret in it) goes to the server log; the browser gets one sentence
    print(f"[demo-login] {what} failed: HTTP {r.status_code} {r.text[:300]}", flush=True)
    return HTTPException(502, "The demo login didn't work. Try again in a moment.")


def is_demo(app_metadata) -> bool:
    return isinstance(app_metadata, dict) and app_metadata.get("demo") is True


@router.post("/demo-login")
def demo_login():
    """A session for the demo account: {access_token, refresh_token, expires_in, expires_at, token_type}."""
    if not store.supabase():
        raise HTTPException(404, "Not Found")   # local mode has no logins
    if not demo_day():
        raise HTTPException(503, "The demo isn't set up on this server.")
    secret = os.environ["SUPABASE_SECRET_KEY"]
    flag = {"demo": True}
    with httpx.Client(timeout=15) as http:
        # make sure the user exists; "already registered" is the usual answer after the first time
        r = auth_call(http, "POST", "/admin/users", secret,
                      {"email": DEMO_EMAIL, "email_confirm": True, "user_metadata": {"name": DEMO_NAME}, "app_metadata": flag})
        if r.status_code != 200 and not (r.status_code == 422 and r.json().get("error_code") == "email_exists"):
            raise failed("creating the demo user", r)
        r = auth_call(http, "POST", "/admin/generate_link", secret, {"type": "magiclink", "email": DEMO_EMAIL})
        link = r.json() if r.status_code == 200 else {}
        if not link.get("hashed_token") or not link.get("id"):
            raise failed("making the magic link", r)
        if not is_demo(link.get("app_metadata")):   # made before the flag existed: set it before the token is issued
            r = auth_call(http, "PUT", f"/admin/users/{link['id']}", secret, {"app_metadata": flag})
            if r.status_code != 200:
                raise failed("marking the demo user", r)
        r = auth_call(http, "POST", "/verify", os.environ.get("SUPABASE_PUBLISHABLE_KEY") or secret,
                      {"type": "magiclink", "token_hash": link["hashed_token"]})
        if r.status_code != 200 or not r.json().get("access_token"):
            raise failed("redeeming the magic link", r)
    s = r.json()
    # never hand out the demo user's session without the flag: it would be an ordinary login with full rights
    if not is_demo((s.get("user") or {}).get("app_metadata")):
        raise failed("checking the demo flag", r)
    return {k: s.get(k) for k in ("access_token", "refresh_token", "expires_in", "expires_at", "token_type")}
