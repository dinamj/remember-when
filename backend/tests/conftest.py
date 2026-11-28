import sys
from pathlib import Path

import pytest

# main.py and store.py are top-level modules in backend/ (uvicorn runs with --app-dir backend).
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("RELIVE_DATA_DIR", str(tmp_path / "data"))
    from fastapi.testclient import TestClient

    import main

    with TestClient(main.app) as c:  # the with-block runs startup, which creates the db
        yield c
