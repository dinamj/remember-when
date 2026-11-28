import sys
import urllib.request
from pathlib import Path

import pytest

# main.py, store.py, cli.py and the services package live in backend/ (uvicorn runs with --app-dir backend).
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


@pytest.fixture
def client(tmp_path, monkeypatch):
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
