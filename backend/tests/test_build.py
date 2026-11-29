"""The build: the paid-call guard, the estimate, the job and the episode. No test here may reach Gemini: every test
that touches the services blocks the API key and all network access first (no_network, in conftest.py)."""
import concurrent.futures
import json
import time
from pathlib import Path

import pytest

import store
from conftest import berlin_day

REPO = Path(__file__).resolve().parents[2]
BERLIN = REPO / "testdata" / "berlin-day"
BEN_PHOTO = BERLIN / "photos" / "ben" / "20260718_092031.jpg"
needs_berlin_cache = pytest.mark.skipif(not (BERLIN / "out" / "day.json").is_file(), reason="testdata/berlin-day/out missing")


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
    from services import gemini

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
    day_id = berlin_day()
    r = client.post(f"/api/days/{day_id}/build/estimate")
    assert r.status_code == 200, r.text
    est = r.json()
    assert est["total"] == 0 and est["paid"] is False
    assert [s["key"] for s in est["steps"]] == ["places", "names", "route", "map", "sortout", "faces", "describe", "venue", "review", "facts", "script", "awards", "trips", "voice", "export"]
    assert all(s["cached"] and s["calls"] == 0 for s in est["steps"])
    assert est["photos"] == 34 and est["places"] == 3 and est["credits"] == 0
    assert est["warnings"] == ["no TAVILY_API_KEY in .env: the narrator gets no background facts",   # tests never see
                               "no GRADIUM_API_KEY in .env: the episode gets no voice"]           # the real keys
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
    day_id = berlin_day()
    episode = store.day_dir(day_id) / "out" / "episode-nature.json"
    before = episode.stat().st_mtime_ns
    r = client.post(f"/api/days/{day_id}/build", json={})
    assert r.status_code == 202, r.text
    assert r.json()["status"] in ("queued", "running") and r.json()["paid"] is False
    job = wait_for(client, day_id)
    assert job["status"] == "done", job
    assert [s["status"] for s in job["steps"]] == ["done"] * 15
    assert job["cost_so_far"] == 0 and job["genre"] == "nature"
    assert {s["key"]: s["detail"] for s in job["steps"]}["describe"] == "25 photos · cached"
    assert episode.stat().st_mtime_ns > before
    assert no_network == []   # placenames and route came from out/, Gemini from the cache

    ep = client.get(f"/api/days/{day_id}/episode").json()
    assert ep["day"]["genre"] == "nature" and len(ep["places"]) == 3
    p = ep["photos"][0]
    assert p["url"] == f"/api/days/{day_id}/files/{p['file']}"
    assert client.get(p["url"]).status_code == 200
    after = client.get(f"/api/days/{day_id}").json()
    assert after["built"] is True and after["has_episode"] is True
    # another narrator after the build is for the next build: the episode stays the built one until then
    changed = client.patch(f"/api/days/{day_id}", json={"genre": "sports"}).json()
    assert changed["genre"] == "sports" and changed["episode_genre"] == "nature" and changed["has_episode"] is True
    assert client.get(f"/api/days/{day_id}/episode").json()["day"]["genre"] == "nature"


@needs_berlin_cache
def test_blocked_build_stops_on_a_cache_miss(client, no_network):
    """If the estimate were wrong, a free build errors instead of calling Gemini."""
    import jobs
    from services import awards

    day_id = berlin_day()
    aw = awards.cache_file(store.day_dir(day_id), "nature")
    aw.rename(aw.with_suffix(".json.moved"))   # the awards call is now uncached
    conn = store.connect()
    with conn:
        conn.execute("INSERT INTO jobs (id, day_id, kind, status, progress, error, created_at, updated_at) VALUES "
                     "('j1', ?, 'build', 'queued', ?, NULL, 'x', 'x')", (day_id, json.dumps(jobs.new_progress("nature", True))))
    conn.close()
    jobs.run_job("j1", day_id, "nature", blocked=True)
    job = client.get(f"/api/days/{day_id}/build").json()
    assert job["status"] == "error" and "Stopped before an unexpected model call" in job["error"]
    assert {s["key"]: s["status"] for s in job["steps"]}["awards"] == "error"
    assert no_network == []



# ------------------------------------------------------------------ the trip lines
@needs_berlin_cache
def test_trip_lines_are_paid_once_then_cached(client, no_network, monkeypatch):
    """Trip lines missing: the estimate counts one call and their characters for the voice, a free build stops before
    the call; written once, a build makes no call and the episode stays byte-identical. A changed script line makes
    new trip lines; a changed photo caption that isn't on a trip doesn't."""
    import jobs
    from services import build, gemini, script, trips

    calls = []

    def fake_generate(model, system, parts, schema, thinking="low", retries=3):
        if gemini.calls_blocked():
            raise gemini.PaidCallBlocked("blocked")
        calls.append(parts[0]["text"])
        n = len(schema["properties"]["trips"]["items"]["properties"]["trip"]["enum"])
        return {"trips": [{"trip": i + 1, "line": f"Trip {i + 1}, and Ben is still eating."} for i in range(n)]}, {"cost": 0.02, "seconds": 1}

    monkeypatch.setattr(trips, "generate_json", fake_generate)
    day_id = berlin_day()
    folder = store.day_dir(day_id)
    inp = trips.inputs(folder, "nature")
    assert inp and len(inp["travels"]) == 2
    if inp["file"].exists():
        inp["file"].unlink()
    est = jobs.estimate(folder, "nature")
    step = {s["key"]: s for s in est["steps"]}["trips"]
    assert step["calls"] == 1 and step["cost"] == build.COST_TRIPS and est["paid"] is True
    with gemini.paid_calls_blocked(), pytest.raises(gemini.PaidCallBlocked):   # a free build can't write them
        build.build(folder, "nature")
    assert calls == []

    ep = build.build(folder, "nature")
    assert len(calls) == 1 and [t["line"]["text"] for t in ep["travels"]] == ["Trip 1, and Ben is still eating.", "Trip 2, and Ben is still eating."]
    assert jobs.estimate(folder, "nature")["paid"] is False
    episode = folder / "out" / "episode-nature.json"
    first = episode.read_bytes()
    with gemini.paid_calls_blocked():
        build.build(folder, "nature")
    assert len(calls) == 1 and episode.read_bytes() == first

    # the key: a script line next to a trip changes it; nothing else in the script file does
    sf = script.cache_file(folder, "nature", "neon")
    data = json.loads(sf.read_text())
    key = trips.inputs(folder, "nature")["file"]
    data["meta"]["seconds"] = 999
    sf.write_text(json.dumps(data))
    assert trips.inputs(folder, "nature")["file"] == key
    data["data"]["chapters"][1]["intro"] += " Ben eats."
    sf.write_text(json.dumps(data))
    assert trips.inputs(folder, "nature")["file"] != key
    assert no_network == []


# ------------------------------------------------------------------ the voice (Gradium)
@pytest.fixture
def fake_gradium(monkeypatch):
    """A fake key and a fake Gradium call (behind the real paid-call check): every call is recorded, none leaves."""
    from services import gemini, gradium, voice

    calls = []

    def fake_tts(text, voice_id, json_config=None):
        if gemini.calls_blocked():
            raise gemini.PaidCallBlocked("blocked")
        calls.append(text)
        return b"OggS" + text.encode(), {"seconds": len(text) / 15, "segments": [], "request_id": "x", "credits": len(text)}

    monkeypatch.setattr(gradium, "api_key", lambda required=True: "test-key")
    monkeypatch.setattr(gradium, "tts", fake_tts)
    monkeypatch.setattr(voice, "retime", lambda data, meta, tempo: (data, meta))   # the fake clip isn't real Ogg
    return calls


def test_voice_cache_key():
    from services import voice

    k = voice.cache_key("Ben is eating again.", "W5htOuyiFI4Fwhxs", {"temp": 0.5})
    assert k == voice.cache_key("Ben is eating again.", "W5htOuyiFI4Fwhxs", {"temp": 0.5})
    assert len({k, voice.cache_key("Ben is eating again!", "W5htOuyiFI4Fwhxs", {"temp": 0.5}),
                voice.cache_key("Ben is eating again.", "x69x43aS-5mVLCX2", {"temp": 0.5}),
                voice.cache_key("Ben is eating again.", "W5htOuyiFI4Fwhxs", {"temp": 0.6}),
                voice.cache_key("Ben is eating again.", "W5htOuyiFI4Fwhxs", {"temp": 0.5}, 1.1)}) == 5
    # a genre without settings or tempo keeps the key its older clips were cached under
    assert voice.cache_key("Ben!", "x69x43aS-5mVLCX2", {}) == "4e6d76731f084a799e96"


@needs_berlin_cache
def test_voice_is_paid_once_then_cached(client, no_network, fake_gradium):
    """The estimate counts every uncached line in credits; once voiced, a build makes no Gradium call, the episode
    plays the clips with their real lengths and stays byte-identical; a lost clip costs only its own line again."""
    import jobs
    from services import build, export, gemini, voice

    day_id = berlin_day()
    folder = store.day_dir(day_id)
    texts = list(dict.fromkeys(x["text"] for x in voice.spoken(export.episode(folder, "nature"))))
    est = jobs.estimate(folder, "nature")
    step = {s["key"]: s for s in est["steps"]}["voice"]
    assert est["paid"] is True and est["total"] == 0 and est["credits"] == sum(map(len, texts)) == step["credits"]
    assert step["calls"] == len(texts) and step["paid"] and not step["cached"]
    with gemini.paid_calls_blocked(), pytest.raises(gemini.PaidCallBlocked):   # a free build can't voice it
        build.build(folder, "nature")
    assert fake_gradium == []

    build.build(folder, "nature")   # paid: voices each line once
    assert sorted(fake_gradium) == sorted(texts)
    est = jobs.estimate(folder, "nature")
    assert est["paid"] is False and est["credits"] == 0 and all(s["cached"] for s in est["steps"])

    episode = folder / "out" / "episode-nature.json"
    first = episode.read_bytes()
    with gemini.paid_calls_blocked():
        ep = build.build(folder, "nature")
    assert len(fake_gradium) == len(texts) and episode.read_bytes() == first
    assert ep["timing"]["source"] == "audio"
    line = ep["cold_open"]
    assert line["audio"].startswith("out/voice/") and line["seconds"] == round(len(line["text"]) / 15 + voice.PAD, 2)
    assert (folder / line["audio"]).read_bytes() == b"OggS" + line["text"].encode()
    served = client.get(f"/api/days/{day_id}/episode").json()["cold_open"]
    assert client.get(served["audio_url"]).content == b"OggS" + line["text"].encode()

    voice.meta_file(folder / "out", voice.clip_key("nature", texts[3])).unlink()
    est = jobs.estimate(folder, "nature")
    assert est["credits"] == len(texts[3]) and {s["key"]: s for s in est["steps"]}["voice"]["calls"] == 1
    assert no_network == []


def test_gradium_blocked_before_the_key(monkeypatch, no_network):
    from services import gemini, gradium

    def key(required=True):
        raise AssertionError("the Gradium key was read")

    monkeypatch.setattr(gradium, "api_key", key)
    with gemini.paid_calls_blocked(), pytest.raises(gemini.PaidCallBlocked, match="Gradium"):
        gradium.tts("Ben is eating again.", "W5htOuyiFI4Fwhxs")
    assert no_network == []


# ------------------------------------------------------------------ background facts (Tavily)
def tavily_answer(out, place, answer, results):
    """A cached search for this place, as tavily.cached_search files it."""
    from services import facts

    f = facts.cache_file(out, place)
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps({"request": {}, "response": {"answer": answer, "results": results}}))


def test_facts_background_skips_weak_sensitive_and_revisits(tmp_path):
    """What the script call gets: sensitive sentences dropped; nothing for a weak search, a memorial or a revisit."""
    from services import facts

    lake = {"id": "place1", "site": "place1", "label": "the shore of Schlachtensee", "area": "Schlachtensee, Berlin"}
    tavily_answer(tmp_path, lake, "A glacial lake about 15,000 years old. In 1950 a swimmer drowned here. It is 9 m deep.",
                  [{"title": "Schlachtensee - Wikipedia", "url": "https://en.wikipedia.org/wiki/Schlachtensee", "score": 0.67}])
    assert facts.background(tmp_path, lake) == "A glacial lake about 15,000 years old. It is 9 m deep."
    assert facts.background(tmp_path, {**lake, "id": "place4"}) is None   # a revisit of place1
    assert facts.background(tmp_path, {**lake, "label": "the lake"}) is None   # not searched: no background

    bakery = {"id": "place2", "label": "a bakery", "area": "Neukölln, Berlin"}
    tavily_answer(tmp_path, bakery, "A bakery.", [{"title": "Yelp", "url": "https://yelp.com/x", "score": 0.39}])
    assert facts.background(tmp_path, bakery) is None   # the web knows little

    plaza = {"id": "place3", "label": "the World Trade Center plaza", "area": "Manhattan, New York"}
    tavily_answer(tmp_path, plaza, "A five-acre plaza with a summer stage.",
                  [{"title": "World Trade Center (1973-2001)", "url": "https://en.wikipedia.org/wiki/WTC", "score": 0.74},
                   {"title": "Facts and Figures", "url": "https://www.911memorial.org/learn", "score": 0.66}])
    assert facts.background(tmp_path, plaza) is None   # a memorial site, whatever the answer says


@pytest.fixture
def fake_tavily(monkeypatch):
    """A fake key and a fake Tavily search (behind the real paid-call check): every query is recorded, none leaves."""
    from services import gemini, tavily

    calls = []

    def fake_call(path, body=None, timeout=60):
        if gemini.calls_blocked():
            raise AssertionError("a Tavily request while paid calls are blocked")
        calls.append(body["query"])
        return {"answer": f"Facts about {body['query'][:20]}.", "results": [{"title": "t", "url": "https://x.org", "score": 0.7}]}

    monkeypatch.setattr(tavily, "api_key", lambda required=True: "test-key")
    monkeypatch.setattr(tavily, "_call", fake_call)
    return calls


@needs_berlin_cache
def test_facts_are_paid_once_then_cached(client, no_network, fake_tavily):
    """Uncached searches count in the estimate, in dollars and Tavily credits, and make the script count too (its input
    changes); a blocked build makes no search; once searched, the estimate counts no search again."""
    import shutil

    import jobs
    from services import build, facts, gemini

    folder = store.day_dir(berlin_day())
    shutil.rmtree(folder / "out" / "tavily", ignore_errors=True)
    est = jobs.estimate(folder, "nature")
    steps = {s["key"]: s for s in est["steps"]}
    assert steps["facts"]["calls"] == 3 and steps["facts"]["credits"] == 6 and steps["facts"]["cost"] == round(3 * facts.COST_SEARCH, 4)
    assert steps["script"]["calls"] == 1 and est["paid"] is True and est["tavily_credits"] == 6
    with gemini.paid_calls_blocked(), pytest.raises(gemini.PaidCallBlocked, match="Tavily"):
        build.build(folder, "nature")
    assert fake_tavily == []

    with gemini.paid_calls_blocked():   # the step alone; the script would be a real (blocked) Gemini call
        with pytest.raises(gemini.PaidCallBlocked):
            facts.run(folder)
    facts.run(folder)
    assert len(fake_tavily) == 3 and all("history and interesting facts" in q for q in fake_tavily)
    est = jobs.estimate(folder, "nature")
    assert {s["key"]: s for s in est["steps"]}["facts"]["calls"] == 0
    assert no_network == []


def test_tavily_blocked_before_the_key(monkeypatch, no_network):
    from services import gemini, tavily

    def key(required=True):
        raise AssertionError("the Tavily key was read")

    monkeypatch.setattr(tavily, "api_key", key)
    with gemini.paid_calls_blocked(), pytest.raises(gemini.PaidCallBlocked, match="Tavily"):
        tavily.search("Schlachtensee: history")
    assert no_network == []


def add_job(day_id, job_id, status, genre="nature"):
    import jobs

    conn = store.connect()
    with conn:
        conn.execute("INSERT INTO jobs (id, day_id, kind, status, progress, error, created_at, updated_at) VALUES "
                     "(?, ?, 'build', ?, ?, NULL, ?, 'x')", (job_id, day_id, status, json.dumps(jobs.new_progress(genre, True)), job_id))
    conn.close()


def test_narrator_changes_between_builds(client):
    """The host may pick another narrator after a build too: it's for the next build, and the built
    one stays the episode's until that build is done (days.episode_genre). Not while a build runs: it read the old one."""
    day = client.post("/api/days", json={"name": "Picnic", "date": "2026-07-18"}).json()
    url = f"/api/days/{day['id']}"
    assert client.patch(url, json={"genre": "sports"}).json()["genre"] == "sports"
    add_job(day["id"], "j3", "done", "sports")
    got = client.patch(url, json={"genre": "reality"}).json()
    assert got["genre"] == "reality" and got["built"] is True
    import days
    with store.repo() as r:
        assert days.episode_genre(r, r.day(day["id"])) == "sports"   # the episode the player asks for
    add_job(day["id"], "j4", "running", "reality")
    r = client.patch(url, json={"genre": "nature"})
    assert r.status_code == 409 and "being built" in r.json()["detail"]
    assert client.get(url).json()["genre"] == "reality"
    # the name can still change, and sending the same genre along is fine
    assert client.patch(url, json={"name": "Picnic 2", "genre": "reality"}).json()["name"] == "Picnic 2"


def test_cli_built_day_keeps_its_episode_narrator(client):
    """A day built with the CLI has no jobs row and, from comparisons, every genre's episode file. Picking another
    narrator must not make an old comparison episode the one people watch."""
    day = client.post("/api/days", json={"name": "Lake", "date": "2026-07-18"}).json()
    url = f"/api/days/{day['id']}"
    out = store.day_dir(day["id"]) / "out"
    out.mkdir(parents=True, exist_ok=True)
    for g in ("nature", "sports", "reality"):
        (out / f"episode-{g}.json").write_text("{}")
    got = client.patch(url, json={"genre": "sports"}).json()
    assert got["genre"] == "sports" and got["episode_genre"] == "nature" and got["built"] is True
    # a second change keeps the first frozen one, not the genre in between
    got = client.patch(url, json={"genre": "reality"}).json()
    assert got["episode_genre"] == "nature"
    # an unbuilt day has nothing to freeze
    other = client.post("/api/days", json={"name": "New", "date": "2026-07-18"}).json()
    got = client.patch(f"/api/days/{other['id']}", json={"genre": "sports"}).json()
    assert got["episode_genre"] is None and got["built"] is False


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
