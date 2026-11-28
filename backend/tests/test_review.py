"""The visual review (services/review.py): paid once and cached by the venue result it reviews, counted in the
estimate, blocked like every paid call, skipped where nothing can render, and patches that can't be right refused."""
import json
import shutil

import pytest

from services import REPO, build, gemini, render, review, run_day

BERLIN = REPO / "testdata" / "berlin-day"
needs_berlin_cache = pytest.mark.skipif(not (BERLIN / "out" / "day.json").is_file(), reason="testdata/berlin-day/out missing")


@pytest.fixture
def berlin(tmp_path):
    day = tmp_path / "berlin-day"
    day.mkdir()
    for name in ("photos", "selfies", "out"):
        shutil.copytree(BERLIN / name, day / name)
    shutil.copy(BERLIN / "people.json", day / "people.json")
    return day


def layouts(day):
    return {f.name: f.read_bytes() for f in sorted((day / "out").glob("layout-*.json"))}


def review_step(est):
    return next(s for s in est["steps"] if s["key"] == "review")


@needs_berlin_cache
def test_review_is_cached_by_the_venue_result_and_needs_no_renderer(berlin, no_network, monkeypatch):
    """A cached review applies its patches without rendering or a call, and the layouts come out as before; without
    it, the estimate counts review.ROUNDS calls per place, the paid-call block stops the build, and where nothing can
    render the step skips with a warning and costs nothing."""
    assert list((berlin / "out" / "review").glob("*.json")), "testdata/berlin-day/out/review missing"
    before = layouts(berlin)
    monkeypatch.setattr(render, "render", lambda *a, **k: pytest.fail("rendered although cached"))
    monkeypatch.setattr(render, "available", lambda: None)
    assert review_step(build.estimate(berlin, ["nature"]))["calls"] == 0
    with gemini.paid_calls_blocked():
        run_day.run(berlin)
    assert layouts(berlin) == before

    shutil.rmtree(berlin / "out" / "review")
    est = build.estimate(berlin, ["nature"])
    assert review_step(est)["calls"] == 3 * review.ROUNDS and review_step(est)["cost"] == pytest.approx(3 * review.ROUNDS * build.COST_REVIEW_ROUND)
    monkeypatch.setattr(render, "render", lambda layout, **k: [{"name": "top", "label": "top", "jpeg": b"\xff\xd8"}])
    with gemini.paid_calls_blocked(), pytest.raises(gemini.PaidCallBlocked):
        run_day.run(berlin)

    monkeypatch.setattr(render, "available", lambda: "no browser here")
    est = build.estimate(berlin, ["nature"])
    assert review_step(est)["calls"] == 0 and any("no scene renderer" in w for w in est["warnings"])
    with gemini.paid_calls_blocked():
        run_day.run(berlin)
    assert all("review" not in json.loads(b)["_meta"] for b in layouts(berlin).values())
    assert no_network == []


def test_cache_key_follows_the_venue_result():
    v = {"props": [{"id": "grill", "type": "kettleGrill", "at": [0, 0]}]}
    k = review.cache_key("venuekey", v)
    assert k == review.cache_key("venuekey", json.loads(json.dumps(v)))
    assert k != review.cache_key("venuekey", {"props": [{"id": "grill", "type": "kettleGrill", "at": [1, 0]}]})   # a redone venue call
    assert k != review.cache_key("otherkey", v)


def test_patches_that_cant_be_right_are_refused():
    layout = {"plinth": {"size": [12, 10]}, "props": [
        {"id": "table", "type": "picnicTable", "at": [0, 0], "rot": 0},
        {"id": "cake", "type": "block", "at": [0, 0], "rot": 0, "size": [0.3, 0.2, 0.3], "on": "table"},
        {"id": "chair", "type": "campingChair", "at": [3, 3], "rot": 0}],
        "people": [{"name": "Lea", "at": [3, 3], "prop": "chair"}, {"name": "Ben", "at": [0, 0.6], "prop": "table"}]}
    log = review.apply(layout, [
        {"op": "remove", "id": "chair", "reason": "x"},                                  # Lea sits in it
        {"op": "add", "id": "table", "type": "bench", "at": [1, 1], "reason": "x"},     # the id exists
        {"op": "add", "id": "tv", "type": "television", "at": [1, 1], "reason": "x"},   # not in the catalog
        {"op": "move", "id": "ghost", "at": [1, 1], "reason": "x"},                      # no such prop
        {"op": "move", "id": "table", "at": [-2, 1], "reason": "x"},
    ])
    assert [p["id"] for p in layout["props"]] == ["table", "cake", "chair"]
    assert layout["props"][1]["at"] == [-2, 1]                                  # what stands on it moves along
    assert layout["people"][1]["at"] == [-2, 1.6] and layout["people"][0]["at"] == [3, 3]
    assert sum(line.startswith(("kept", "skipped")) for line in log) == 4
