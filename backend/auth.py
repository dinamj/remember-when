"""Who is calling: the Supabase Auth login behind a request (Supabase backend only).

The browser signs in with Supabase (Google) and sends its access token as `Authorization: Bearer <token>`. We verify the token ourselves, the server-side equivalent of supabase-js getClaims():
- Asymmetric keys (ES256/RS256; what new projects and the local CLI stack sign with): the signature against the
  project's public keys (SUPABASE_URL/auth/v1/.well-known/jwks.json, cached by PyJWKClient), plus expiry, audience
  "authenticated" and issuer SUPABASE_URL/auth/v1.
- A project still on the legacy shared secret (HS256): we don't hold that secret, so Supabase Auth checks the token
  (GET /auth/v1/user), which also catches a signed-out session.
Only the user id (`sub`) is used, never user_metadata (users can edit that themselves). The other claims read are
`app_metadata.demo` (the demo account, below) and `is_anonymous`, the latter only to refuse: an anonymous login gets 401 on every route that needs a login (sign-in comes first,
with Google), and days.merge_logins only moves days out of an anonymous login, never a real account.
Old anonymous sessions (from before sign-in with Google came first) still exist in browsers: the app links Google to them, and until then
the API treats them as signed out.

The demo account (demo.py) is marked by app_metadata.demo in its token (only the secret key can set app_metadata).
It may only read: every request that isn't GET or HEAD answers 403 here, before any route runs, so no route (also a
future one) can build, upload or change anything for it. Which day it may read: days.open_day.

In the local backend there are no logins: every request is the same anonymous caller with no user id, and the
access rules in days.py let it do everything, as before.
"""
import os
from dataclasses import dataclass

import httpx
import jwt
from fastapi import Header, HTTPException, Request

import demo
import store

ASYMMETRIC = ["ES256", "RS256"]
_jwks: dict[str, jwt.PyJWKClient] = {}


@dataclass(frozen=True)
class Caller:
    user_id: str | None   # the Supabase user id; None in the local backend (no logins)
    demo: bool = False    # the shared demo account (demo.py): reads its one day, changes nothing


def unauthorized(msg: str) -> HTTPException:
    return HTTPException(401, msg, headers={"WWW-Authenticate": "Bearer"})


READ_ONLY = ("GET", "HEAD")


def caller(request: Request, authorization: str | None = Header(None)) -> Caller:
    """FastAPI dependency: the signed-in caller (Supabase backend), or the local backend's caller without a login.
    Supabase: a real login only. An anonymous one is refused like no login at all (the app shows its sign-in page);
    so is a token without the claim, rather than guessing (Auth always sets it)."""
    if not store.supabase():
        return Caller(None)
    scheme, _, token = (authorization or "").partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        raise unauthorized("Sign in first: this needs a login.")
    claims = verified_claims(token.strip())
    if claims.get("is_anonymous") is not False:
        raise unauthorized("Sign in with Google first.")
    is_demo = demo.is_demo(claims.get("app_metadata"))
    if is_demo and request.method not in READ_ONLY:
        raise HTTPException(403, "That isn't part of the demo. Sign in with Google to make your own day.")
    return Caller(str(claims["sub"]), demo=is_demo)


def jwks_client(url: str) -> jwt.PyJWKClient:
    if url not in _jwks:
        _jwks[url] = jwt.PyJWKClient(f"{url}/auth/v1/.well-known/jwks.json", cache_keys=True, lifespan=600, timeout=10)
    return _jwks[url]


def verified_claims(token: str) -> dict:
    """The claims of a valid Supabase access token (signature, expiry, audience, issuer): always sub, and is_anonymous
    as Auth sets it. HTTPException 401 otherwise (503 if Auth can't be reached)."""
    url = os.environ["SUPABASE_URL"].rstrip("/")
    try:
        alg = jwt.get_unverified_header(token).get("alg")
    except jwt.PyJWTError:
        raise unauthorized("That login token isn't valid. Sign in again.")
    if alg in ASYMMETRIC:
        try:
            key = jwks_client(url).get_signing_key_from_jwt(token)
            claims = jwt.decode(token, key.key, algorithms=ASYMMETRIC, audience="authenticated", issuer=f"{url}/auth/v1",
                                options={"require": ["exp", "sub", "iss", "aud"]}, leeway=30)
        except jwt.PyJWKClientConnectionError:
            raise HTTPException(503, "Can't check logins right now. Try again in a moment.")
        except jwt.PyJWTError:   # bad signature, unknown key, expired, wrong audience or issuer
            raise unauthorized("That login token isn't valid. Sign in again.")
    elif alg == "HS256":
        claims = user_from_auth(url, token)
    else:
        raise unauthorized("That login token isn't valid. Sign in again.")
    if claims.get("role") != "authenticated" or not claims.get("sub"):
        raise unauthorized("That token isn't a user's login. Sign in again.")
    return claims


def user_from_auth(url: str, token: str) -> dict:
    """For HS256 tokens: ask Supabase Auth whom the token belongs to."""
    try:
        r = httpx.get(f"{url}/auth/v1/user", timeout=10,
                      headers={"apikey": os.environ["SUPABASE_SECRET_KEY"], "Authorization": f"Bearer {token}"})
    except httpx.HTTPError:
        raise HTTPException(503, "Can't check logins right now. Try again in a moment.")
    if r.status_code in (401, 403):
        raise unauthorized("That login token isn't valid. Sign in again.")
    if r.status_code != 200:
        raise HTTPException(503, "Can't check logins right now. Try again in a moment.")
    user = r.json()
    return {"sub": user.get("id"), "role": user.get("role") or user.get("aud"), "is_anonymous": user.get("is_anonymous"),
            "app_metadata": user.get("app_metadata")}
