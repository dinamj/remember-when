"""The build: the paid-call guard, the estimate, the job and the episode. No test here may reach Gemini: every test
that touches the pipeline blocks the API key and all network access first (no_network)."""
import concurrent.futures
import json
import time
import urllib.request
from pathlib import Path

import pytest

import store

REPO = Path(__file__).resolve().parents[2]
BERLIN = REPO / "testdata" / "berlin-day"
BEN_PHOTO = BERLIN / "photos" / "ben" / "20260718_092031.jpg"
needs_berlin_cache = pytest.mark.skipif(not (BERLIN / "out" / "day.json").is_file(), reason="testdata/berlin-day/out missing")


@pytest.fixture
def no_network(monkeypatch):
    """Any read of the Gemini key or any HTTP request fails the test. Returns the list of attempted URLs."""
    from pipeline_bridge import gemini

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


def import_berlin(client):
    r = client.post("/api/days/import/berlin")
    assert r.status_code == 201, r.text
    return r.json()


def wait_for(client, day_id, timeout=180):
    t0 = time.time()
    while time.time() - t0 < timeout:
        job = client.get(f"/api/days/{day_id}/build").json()
        if job["status"] in ("done", "error"):
            return job
        time.sleep(0.2)
    raise AssertionError("the build didn't finish")


# ------------------------------------------------------------------ the guard
def test_guard_blocks_generate_json(no_network):
    from pipeline_bridge import gemini

    assert not gemini.calls_blocked()
    with gemini.paid_calls_blocked():
        assert gemini.calls_blocked()
        with pytest.raises(gemini.PaidCallBlocked, match="gemini-4-neon"):
            gemini.generate_json("gemini-4-neon", "system", [{"text": "hi"}], {"type": "object"})
        # the pipeline calls it from worker threads: blocked there too
        with concurrent.futures.ThreadPoolExecutor(2) as ex:
            fut = ex.submit(gemini.generate_json, "gemini-3.8-flash", "s", [{"text": "x"}], {"type": "object"})
            with pytest.raises(gemini.PaidCallBlocked):
                fut.result()
        with gemini.paid_calls_blocked():   # nests
            pass
        assert gemini.calls_blocked()
    assert not gemini.calls_blocked()
    assert no_network == []   # neither the key nor the network was touched


# ------------------------------------------------------------------ estimate
@needs_berlin_cache
def test_estimate_berlin_is_free(client, no_network):
    day = import_berlin(client)
    r = client.post(f"/api/days/{day['id']}/build/estimate")
    assert r.status_code == 200, r.text
    est = r.json()
    assert est["total"] == 0 and est["paid"] is False
    assert [s["key"] for s in est["steps"]] == ["places", "names", "route", "sortout", "faces", "describe", "venue", "script", "awards", "export"]
    assert all(s["cached"] and s["calls"] == 0 for s in est["steps"])
    assert est["photos"] == 30 and est["places"] == 3 and est["warnings"] == []
    assert no_network == []


def test_estimate_fresh_day_costs(client, no_network):
    day = client.post("/api/days", json={"name": "Fresh", "date": "2026-07-18"}).json()
    client.post(f"/api/days/{day['id']}/people", data={"name": "Ben", "color": "tomato", "consent": "false"})
    with BEN_PHOTO.open("rb") as f:
        assert client.post(f"/api/days/{day['id']}/people/ben/photos", files=[("files", ("a.jpg", f, "image/jpeg"))]).status_code == 201
    est = client.post(f"/api/days/{day['id']}/build/estimate").json()
    steps = {s["key"]: s for s in est["steps"]}
    assert steps["describe"]["calls"] == 1 and steps["script"]["calls"] == 1 and steps["awards"]["calls"] == 1
    assert est["total"] > 0 and est["paid"] is True
    # without confirmation the build is refused, with the estimate, and no job is made
    r = client.post(f"/api/days/{day['id']}/build", json={"confirm_paid": False})
    assert r.status_code == 409
    assert r.json()["detail"]["estimate"]["total"] == est["total"]
    assert client.get(f"/api/days/{day['id']}/build").json() is None
    assert no_network == []


def test_estimate_needs_photos(client):
    day = client.post("/api/days", json={"name": "Empty", "date": "2026-07-18"}).json()
    assert client.post(f"/api/days/{day['id']}/build/estimate").status_code == 422
    assert client.post("/api/days/nope-0000/build/estimate").status_code == 404


# ------------------------------------------------------------------ the build
@needs_berlin_cache
def test_cached_build_of_berlin(client, no_network):
    day = import_berlin(client)
    episode = store.day_dir(day["id"]) / "out" / "episode-nature.json"
    before = episode.stat().st_mtime_ns
    r = client.post(f"/api/days/{day['id']}/build", json={})
    assert r.status_code == 202, r.text
    assert r.json()["status"] in ("queued", "running") and r.json()["paid"] is False
    job = wait_for(client, day["id"])
    assert job["status"] == "done", job
    assert [s["status"] for s in job["steps"]] == ["done"] * 10
    assert job["cost_so_far"] == 0 and job["genre"] == "nature"
    assert {s["key"]: s["detail"] for s in job["steps"]}["describe"] == "21 photos · cached"
    assert episode.stat().st_mtime_ns > before
    assert no_network == []   # placenames and route came from out/, Gemini from the cache

    ep = client.get(f"/api/days/{day['id']}/episode").json()
    assert ep["day"]["genre"] == "nature" and len(ep["places"]) == 3
    p = ep["photos"][0]
    assert p["url"] == f"/api/days/{day['id']}/files/{p['file']}"
    assert client.get(p["url"]).status_code == 200
    assert "nature" in client.get(f"/api/days/{day['id']}").json()["built_genres"]
    assert client.get(f"/api/days/{day['id']}/episode?genre=opera").status_code == 422


@needs_berlin_cache
def test_blocked_build_stops_on_a_cache_miss(client, no_network):
    """If the estimate were wrong, a free build errors instead of calling Gemini."""
    import jobs

    day = import_berlin(client)
    aw = store.day_dir(day["id"]) / "out" / "awards" / "nature.json"
    aw.rename(aw.with_suffix(".json.moved"))   # the awards call is now uncached
    conn = store.connect()
    with conn:
        conn.execute("INSERT INTO jobs (id, day_id, kind, status, progress, error, created_at, updated_at) VALUES "
                     "('j1', ?, 'build', 'queued', ?, NULL, 'x', 'x')", (day["id"], json.dumps(jobs.new_progress("nature", True))))
    conn.close()
    jobs.run_job("j1", day["id"], "nature", blocked=True)
    job = client.get(f"/api/days/{day['id']}/build").json()
    assert job["status"] == "error" and "Stopped before a paid call" in job["error"]
    assert {s["key"]: s["status"] for s in job["steps"]}["awards"] == "error"
    assert no_network == []


def test_episode_missing(client):
    day = client.post("/api/days", json={"name": "Empty", "date": "2026-07-18"}).json()
    assert client.get(f"/api/days/{day['id']}/episode").status_code == 404
    assert client.get(f"/api/days/{day['id']}/build").json() is None
    assert client.get(f"/api/days/{day['id']}").json()["built_genres"] == []


def test_interrupted_job(client):
    import jobs

    day = client.post("/api/days", json={"name": "Stopped", "date": "2026-07-18"}).json()
    progress = jobs.new_progress("nature", True)
    progress["steps"][0]["status"] = "running"
    conn = store.connect()
    with conn:
        conn.execute("INSERT INTO jobs (id, day_id, kind, status, progress, error, created_at, updated_at) VALUES "
                     "('j2', ?, 'build', 'running', ?, NULL, 'x', 'x')", (day["id"], json.dumps(progress)))
    conn.close()
    jobs.recover()
    job = client.get(f"/api/days/{day['id']}/build").json()
    assert job["status"] == "error" and job["error"] == "interrupted"
    assert job["steps"][0]["status"] == "error"
