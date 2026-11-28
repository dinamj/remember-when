import os
import sys
import urllib.request
from pathlib import Path
from urllib.parse import urlparse

import pytest

# main.py, store.py, cli.py and the services package live in backend/ (uvicorn runs with --app-dir backend).
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

# Tests never reach a hosted Supabase project (`lore`, real data). Its settings live in the repo's .env, so:
# - store.load_env_file must not read .env in tests (it checks RELIVE_DOTENV before store is first imported);
# - settings a shell exported (e.g. after `set -a; . ./.env`) are dropped unless they point at this machine.
# The Supabase tests take the local stack's settings from .env.supabase-local or `supabase status` only, and refuse
# anything not on this machine too (test_supabase.refuse_hosted).
LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}
BACKEND_SETTINGS = ("RELIVE_BACKEND", "SUPABASE_URL", "SUPABASE_PUBLISHABLE_KEY", "SUPABASE_SECRET_KEY", "DATABASE_URL")


def on_this_machine(url: str | None) -> bool:
    return bool(url) and urlparse(url).hostname in LOCAL_HOSTS


os.environ["RELIVE_DOTENV"] = "0"
if any(os.environ.get(k) and not on_this_machine(os.environ[k]) for k in ("SUPABASE_URL", "DATABASE_URL")):
    for k in BACKEND_SETTINGS:
        os.environ.pop(k, None)


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("RELIVE_BACKEND", "local")   # these tests are about the local backend, whatever the shell says
    monkeypatch.setenv("RELIVE_DATA_DIR", str(tmp_path / "data"))
    from fastapi.testclient import TestClient

    import main

    with TestClient(main.app) as c:  # the with-block runs startup, which creates the db
        yield c


@pytest.fixture
def no_network(monkeypatch):
    """Any read of the Gemini key or any HTTP request fails the test. Returns the list of attempted URLs."""
    from services import gemini

    tried = []

    def no_key():
        tried.append("api_key")
        raise AssertionError("the Gemini key was read")

    def no_urlopen(req, *a, **k):
        tried.append(getattr(req, "full_url", str(req)))
        raise AssertionError(f"network access: {tried[-1]}")

    monkeypatch.setattr(gemini, "api_key", no_key)
    monkeypatch.setattr(urllib.request, "urlopen", no_urlopen)
    return tried


def ceremony_or_stand_in(day, genre="nature"):
    """The Berlin day's ceremony for its current award inputs. Until the real one is cached in testdata (the paid
    awards call: `cli.py build testdata/berlin-day --genre nature --allow-paid`, about $0.04), this writes a stand-in
    made by code from the chosen awards' facts, and the episode from it, so the cached-build tests still prove what they
    are about: a fully cached build makes no call and rewrites nothing. With the real ceremony cached it does nothing."""
    import json

    from services import awards, export, gemini

    with gemini.paid_calls_blocked():
        inp = awards.inputs(day, genre)
        if inp["file"].exists():
            return False
        names = inp["people"]
        given = [{"id": e["id"], "tease": f"Who wins the {e['name']}?", "why": e["why"], "line": e["why"],
                  "photo": e["proof"][0] if e["proof"] else None, "name": e["name"], "winner": e["winner"],
                  "facts": e["why"], "bonus": bool(e.get("bonus"))} for e in inp["chosen"]]
        star = names[inp["star"]] if inp["star"] else "nobody"
        res = {"genre": genre, "model": "stand-in (tests)", "n": len(given), "eligible": inp["eligible"],
               "data": {"intro": "The awards.", "awards": [], "outro": f"{star} is the star of the day."}, "awards": given,
               "star": inp["star"], "stars": {k: sum(g["winner"] == k for g in given) for k in names},
               "meta": {"seconds": 0, "cost": 0}, "problems": []}
        inp["file"].parent.mkdir(parents=True, exist_ok=True)
        inp["file"].write_text(json.dumps(res, indent=1, ensure_ascii=False))
        awards.ceremony(day, genre)   # cached now: writes the readable copy
        export.export(day, genre)
    return True
