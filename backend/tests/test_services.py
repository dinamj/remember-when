"""The services and the CLI on a copy of the Berlin test day, from its cache, with paid calls blocked: a build writes
byte for byte the files that are already in out/, and the CLI refuses paid calls unless --allow-paid is given.
No test here may reach Gemini or the network (no_network, in conftest.py)."""
import json
import shutil
from pathlib import Path

import pytest

import cli
from services import build, gemini, photos

REPO = Path(__file__).resolve().parents[2]
BERLIN = REPO / "testdata" / "berlin-day"
needs_berlin_cache = pytest.mark.skipif(not (BERLIN / "out" / "day.json").is_file(), reason="testdata/berlin-day/out missing")

GENRE = "nature"
BUILT = ["day.json", "route.json", "layout-place1.json", "layout-place2.json", "layout-place3.json",
         f"script/{GENRE}.neon.json", f"awards/{GENRE}.json", f"episode-{GENRE}.json"]


@pytest.fixture
def berlin(tmp_path):
    """A copy of the Berlin day (photos, selfies, people.json, out/; not raw/ or refs/)."""
    day = tmp_path / "berlin-day"
    day.mkdir()
    for name in ("photos", "selfies", "out"):
        shutil.copytree(BERLIN / name, day / name)
    shutil.copy(BERLIN / "people.json", day / "people.json")
    return day


def snapshot(day, files):
    return {f: (day / "out" / f).read_bytes() for f in files}


@needs_berlin_cache
def test_build_writes_the_cached_files_unchanged(berlin, no_network):
    before = snapshot(berlin, BUILT)
    steps = []
    with gemini.paid_calls_blocked():
        ep = build.build(berlin, GENRE, on_step=lambda key, status, info: steps.append((key, status)))
    assert ep["day"]["genre"] == GENRE and len(ep["places"]) == 3
    assert [k for k, s in steps if s == "done"] == [k for k, _ in build.STEPS]
    after = snapshot(berlin, BUILT)
    assert [f for f in BUILT if after[f] != before[f]] == []
    assert no_network == []


@needs_berlin_cache
def test_cli_build_and_export_from_the_cache(berlin, no_network, capsys):
    episodes = [f"episode-{g}.json" for g in ("nature", "true-crime", "reality", "sports", "fairy-tale")]
    before = snapshot(berlin, BUILT + episodes)
    assert cli.main(["estimate", str(berlin), "--genre", "all"]) == 0
    assert "$0.00" in capsys.readouterr().out
    assert cli.main(["build", str(berlin), "--genre", GENRE]) == 0
    assert cli.main(["export", str(berlin), "--genre", "all"]) == 0
    after = snapshot(berlin, BUILT + episodes)
    assert [f for f in before if after[f] != before[f]] == []
    assert no_network == []


def fresh_day(tmp_path):
    """A day nobody built: one photo of Ben's and his selfie. Any place name is pre-filled, so no OSM request."""
    day = tmp_path / "fresh"
    (day / "photos" / "ben").mkdir(parents=True)
    (day / "selfies").mkdir()
    (day / "out").mkdir()
    shutil.copy(BERLIN / "photos" / "ben" / "20260718_092031.jpg", day / "photos" / "ben" / "a.jpg")
    shutil.copy(BERLIN / "selfies" / "ben.jpg", day / "selfies" / "ben.jpg")
    (day / "people.json").write_text(json.dumps({"ben": {"name": "Ben", "pronouns": "he/him", "color": "tangerine"}}))
    places = photos.group_places(photos.load_day(day))   # one photo is no place yet ("on the way"); seeded in case
    (day / "out" / "places-osm.json").write_text(json.dumps({f"{pl['centre'][0]:.5f},{pl['centre'][1]:.5f}":
                                                             {"candidates": [], "street": None, "area": None} for pl in places}))
    return day


def test_cli_blocks_paid_calls_by_default(tmp_path, no_network, capsys):
    day = fresh_day(tmp_path)
    assert cli.main(["run-day", str(day)]) == 2
    err = capsys.readouterr().err
    assert "Stopped before a paid call" in err and "gemini-3.8-flash" in err
    assert list((day / "out" / "describe").glob("*.json")) == []
    assert not gemini.calls_blocked()   # the guard is lifted again afterwards
    assert no_network == []


def test_cli_allow_paid_asks_first(tmp_path, no_network, capsys, monkeypatch):
    day = fresh_day(tmp_path)
    asked = []
    monkeypatch.setattr("builtins.input", lambda prompt: asked.append(prompt) or "n")
    assert cli.main(["run-day", str(day), "--allow-paid"]) == 1
    out = capsys.readouterr().out
    assert len(asked) == 1 and "$0.003" in asked[0]   # one photo to describe, $0.0025
    assert "1 call" in out and "Stopped. Nothing was spent." in out
    assert list((day / "out" / "describe").glob("*.json")) == []
    assert no_network == []
