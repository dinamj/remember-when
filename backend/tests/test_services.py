"""The services and the CLI on a copy of the Berlin test day, from its cache, with paid calls blocked: a build writes
byte for byte the files that are already in out/, and the CLI refuses paid calls unless --allow-paid is given.
No test here may reach Gemini or the network (no_network, in conftest.py)."""
import json
import re
import shutil
from pathlib import Path

import pytest

import cli
from conftest import ceremony_or_stand_in
from services import build, gemini, photos, run_day, sortout
from services.keys import file_key

REPO = Path(__file__).resolve().parents[2]
BERLIN = REPO / "testdata" / "berlin-day"
needs_berlin_cache = pytest.mark.skipif(not (BERLIN / "out" / "day.json").is_file(), reason="testdata/berlin-day/out missing")

GENRE = "nature"
BUILT = ["day.json", "route.json", "map.json", "layout-place1.json", "layout-place2.json", "layout-place3.json",
         f"script/{GENRE}.neon.json", f"awards/{GENRE}.json", f"episode-{GENRE}.json"]


@pytest.fixture
def berlin(tmp_path):
    """A copy of the Berlin day (photos, selfies, people.json, out/; not raw/ or refs/)."""
    day = tmp_path / "berlin-day"
    day.mkdir()
    for name in ("photos", "selfies", "out"):
        shutil.copytree(BERLIN / name, day / name)
    shutil.copy(BERLIN / "people.json", day / "people.json")
    ceremony_or_stand_in(day, GENRE)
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
    # only the genre built for the day as it is now (the Berlin day's other genres predate its walk photos)
    episodes = [f"episode-{GENRE}.json"]
    before = snapshot(berlin, BUILT + episodes)
    assert cli.main(["estimate", str(berlin), "--genre", GENRE]) == 0
    assert "$0.00" in capsys.readouterr().out
    assert cli.main(["build", str(berlin), "--genre", GENRE]) == 0
    assert cli.main(["export", str(berlin), "--genre", GENRE]) == 0
    after = snapshot(berlin, BUILT + episodes)
    assert [f for f in before if after[f] != before[f]] == []
    assert no_network == []


def retimed_copy(src, dst, stamp):
    """src under a new name with its EXIF time stamps replaced (same length, so the file stays valid)."""
    b = src.read_bytes()
    for old in set(re.findall(rb"\d{4}:\d\d:\d\d \d\d:\d\d:\d\d", b[:65536])):
        b = b.replace(old, stamp.encode())
    dst.write_bytes(b)


@needs_berlin_cache
def test_people_order_doesnt_follow_the_folder_listing(tmp_path):
    """day.json's people order is part of the script's cache key, and the folder listing order differs between file
    systems (a Mac and Cloud Run): the order comes from the last day.json, then people.json, then the names."""
    day = tmp_path / "day"
    for k in ("ben", "mia", "lea", "jonas"):
        (day / "photos" / k).mkdir(parents=True)
    (day / "people.json").write_text(json.dumps({k: {"name": k.capitalize()} for k in ("mia", "jonas", "ben")}))
    assert list(run_day.people_of(day)[0]) == ["mia", "jonas", "ben", "lea"]
    (day / "out").mkdir()
    (day / "out" / "day.json").write_text(json.dumps({"people": {"gone": "Gone", "jonas": "Jonas", "ben": "Ben"}}))
    assert list(run_day.people_of(day)[0]) == ["jonas", "ben", "mia", "lea"]


def test_added_photos_dont_get_other_photos_results(berlin, no_network):
    """Photo ids follow time order, so two photos added before the day's first one shift every id by two. The caches are
    keyed by the photos themselves: only the new photos' descriptions are missing, the venues stay cached, the script
    and awards are due again (the day changed), and every cached result still goes with its own photo."""
    before = json.loads((berlin / "out" / "day.json").read_text())
    file_before = {p["id"]: p["file"] for p in before["photos"]}
    based_on = lambda layout, files: [(f["name"], [files[i] for i in f["based_on"]]) for f in layout["people"]]
    layouts_before = {pl["id"]: based_on(json.loads((berlin / "out" / f"layout-{pl['id']}.json").read_text()), file_before)
                      for pl in before["places"]}
    sources = {"photos/ben/early_a.jpg": "photos/jonas/PXL_20260718_082614033.jpg",   # both from place2, now at 08:00
               "photos/ben/early_b.jpg": "photos/ben/20260718_111540.jpg"}
    for (new, src), t in zip(sources.items(), ("08:00:00", "08:05:00")):
        retimed_copy(berlin / src, berlin / new, f"2026:07:18 {t}")

    calls = {s["key"]: s["calls"] for s in build.estimate(berlin, [GENRE])["steps"]}
    # describe: the 2 new photos, their possible third round (2) and the day's 11 third rounds (the outfits may change)
    assert (calls["describe"], calls["venue"], calls["script"], calls["awards"]) == (15, 0, 1, 1)

    # the same pictures: give the new files their source's description, then run steps 0-4 with paid calls blocked
    out = berlin / "out"
    for new, src in sources.items():
        shutil.copy(run_day.describe_file(out, {"key": file_key(berlin / src)}), run_day.describe_file(out, {"key": file_key(berlin / new)}))
    with gemini.paid_calls_blocked():
        run_day.run(berlin)
    after = json.loads((out / "day.json").read_text())
    file_after = {p["id"]: p["file"] for p in after["photos"]}
    assert file_after["p01"] == "photos/ben/early_a.jpg" and file_after["p03"] == file_before["p01"]
    desc_before = {p["file"]: p["description"] for p in before["photos"]}
    assert all(p["description"] == desc_before[sources.get(p["file"], p["file"])] for p in after["photos"])
    for pl in before["places"]:
        assert based_on(json.loads((out / f"layout-{pl['id']}.json").read_text()), file_after) == layouts_before[pl["id"]]
    assert no_network == []



@needs_berlin_cache
@pytest.mark.skipif(not (REPO / "backend" / "services" / "models" / "face_recognition_sface_2021dec.onnx").is_file(),
                    reason="face models missing (backend/services/README.md)")
def test_faces_stored_at_upload_match_as_on_the_photo(berlin, no_network):
    """A day whose photos came with faces found at upload (faces.json, written from the photos rows): the build
    matches those embeddings instead of looking at the photos, and must assign the same people as it does from the
    photos (the stored numbers are rounded, the boxes relative). faces.json is part of the day's inputs: with it the
    script and awards are due again, but nothing else (descriptions and venues stay cached), and the build stays free."""
    import cv2

    import dayfolder
    from services.faces import FaceMatcher

    fm = FaceMatcher()
    stored = {p["file"]: fm.find(cv2.imread(str(berlin / p["file"]))) for p in photos.load_day(berlin)}
    assert sum(map(len, stored.values())) > 50
    before = json.loads((berlin / "out" / "day.json").read_text())
    assert build.estimate(berlin, [GENRE])["total"] == 0
    dayfolder.write_faces_json(berlin, stored)
    calls = {s["key"]: s["calls"] for s in build.estimate(berlin, [GENRE])["steps"]}
    assert (calls["describe"], calls["venue"], calls["script"], calls["awards"]) == (0, 0, 1, 1)

    with gemini.paid_calls_blocked():
        run_day.run(berlin)
    after = {p["file"]: p["faces"] for p in json.loads((berlin / "out" / "day.json").read_text())["photos"]}
    for p in before["photos"]:
        was, now = p["faces"], after[p["file"]]
        assert [(f["person"], f.get("match")) for f in now] == [(f["person"], f.get("match")) for f in was], p["file"]
        for f, g in zip(now, was):
            assert f["box"] == pytest.approx(g["box"], abs=0.0015)
            assert f["sims"] == pytest.approx(g["sims"], abs=0.002)
    assert no_network == []


def test_outfits_and_rounds():
    """The second describe round's inputs: which photos go to which round, and the outfit vote. People whose outfits
    can't be told apart, or who lack a shirt or legs colour, are left out; names the second round gave (by clothes)
    never count, so its own results can't change the list it was made with."""
    person = lambda name, shirt, legs=None, **kw: {"name": name, "shirt": shirt, "legs": legs, **kw}
    descs = [{"people": [person("Mia", "honey", "sand"), person("Ben", "blue", "denim"), person("Lea", "coral")]},
             {"people": [person("Mia", "yellow", "sand"), person("Jonas", "blue", "denim")]},
             {"people": [person("Mia", "honey")]},
             {"people": [person("Mia", "red", "red", by="clothes"), person("Mia", "red", "red", by="clothes"),
                         person("Lea", "coral", "denim", by="clothes")]},
             None]
    assert run_day.day_outfits(descs, ["Mia", "Ben", "Jonas", "Lea"]) == [("Mia", "honey", "sand")]
    assert run_day.day_outfits(descs[:1], ["Mia", "Ben", "Lea"]) == [("Ben", "blue", "denim"), ("Mia", "honey", "sand")]

    pics = [{"id": "p1", "analyze": True}, {"id": "p2", "analyze": True}, {"id": "p3", "analyze": False}, {"id": "p4", "analyze": True}]
    faces = {"p1": [{"person": None}, {"person": "mia", "match": "probable"}], "p2": [{"person": None}], "p3": [{"person": "ben"}]}
    first, second = run_day.describe_rounds(pics, faces)
    assert ([p["id"] for p in first], [p["id"] for p in second]) == (["p1"], ["p2", "p4"])


def test_third_round_and_clothes_check():
    """Round 3: a photo with a face match is asked again with the outfits of the people its first call didn't name,
    only when that call saw anyone else; decided from the cached file alone (the estimate runs no face matching).
    The code check keeps the face-matched names and drops a name whose clothes are someone else's outfit, even of a
    person face matching found there, and a name given to two people."""
    from services import describe
    outfits = [("Ben", "leaf", "sand"), ("Jonas", "blue", "denim"), ("Mia", "honey", "sand")]
    names = ["Ben", "Jonas", "Mia", "Lea"]
    first = {"data": {"people": [{"name": "Ben"}], "strangers": 2}, "meta": {"cost": 0.0025}}
    assert run_day.third_round(first, outfits, names) == (outfits[1:], "call")
    asked = {"data": first["data"], "meta": {"outfits": describe.outfit_text(outfits[1:])}, "first": first}
    assert run_day.third_round(asked, outfits, names) == (outfits[1:], None)   # cached
    assert run_day.third_round(asked, outfits[:2], names) == (outfits[1:2], "call")   # Mia's outfit dropped out of the list
    assert run_day.third_round(asked, outfits[:1], names) == ([], "restore")   # nobody left to ask about: back to round 1, free
    alone = {"data": {"people": [{"name": "Ben"}], "strangers": 0}, "meta": {}}
    assert run_day.third_round(alone, outfits, names) == ([], None)   # the first call saw nobody else
    second = {"data": {"people": [{"name": "Mia", "by": "clothes"}], "strangers": 3}, "meta": {"outfits": "x"}}
    assert run_day.third_round(second, outfits, names) == ([], None)   # round 2: face matching found nobody here

    q = lambda name, shirt, legs: {"name": name, "shirt": shirt, "legs": legs}
    data = {"strangers": 1, "people": [q("Ben", "leaf", "sand"), q("Jonas", "blue", "denim"), q("Mia", "leaf", "sand")]}
    kept = describe.keep_by_clothes(data, outfits, by_face={"Ben"})["people"]
    assert [(k["name"], k.get("by")) for k in kept] == [("Ben", None), ("Jonas", "clothes")] and data["strangers"] == 2
    data = {"strangers": 0, "people": [q("Jonas", "blue", "denim"), q("Jonas", "navy", "denim")]}
    assert describe.keep_by_clothes(data, outfits)["people"] == [] and data["strangers"] == 2


@needs_berlin_cache
def test_estimate_counts_descriptions_made_with_other_outfits(berlin, no_network, monkeypatch):
    """Money: a photo without a face match is described with the day's outfits and records them; when the outfits
    change, it is due again, and the estimate must say so before the build spends it. The Berlin day's descriptions
    predate this and record nothing, so they stay cached (test_estimate_berlin_is_free, the byte-identical build)."""
    from services import describe

    out = berlin / "out"
    pics = photos.load_day(berlin)
    photos.group_places(pics)
    sortout.sort_out(pics, berlin)
    by_file = {p["file"]: p for p in pics}
    stale, current = by_file["photos/jonas/PXL_20260718_080305037.jpg"], by_file["photos/mia/IMG_4111.JPG"]   # no face match
    matched = by_file["photos/mia/IMG_4103.JPG"]   # Mia, Jonas and Ben by face
    people = run_day.people_of(berlin)[0]
    today = describe.outfit_text(run_day.cached_outfits(out, pics, people.values()))
    assert today == "Ben: leaf shirt, sand legs; Jonas: blue shirt, denim legs; Lea: coral shirt, denim legs; Mia: honey shirt, sand legs"

    def record(p, outfits):
        f = run_day.describe_file(out, p)
        c = json.loads(f.read_text())
        f.write_text(json.dumps({**c, "meta": {**c["meta"], "outfits": outfits}}))
    record(stale, "Ben: green shirt, sand legs")   # made when the day's outfits were different
    record(current, today)
    calls = lambda: {s["key"]: s["calls"] for s in build.estimate(berlin, [GENRE])["steps"]}
    assert (calls()["describe"], calls()["venue"], calls()["script"], calls()["awards"]) == (1, 0, 1, 1)

    # a photo still to describe may change the outfits: every description with a record counts then (2), the photo
    # itself (1), its possible third round (1) and every third round already made (10 of the day's 11; the moved one is the 11th)
    moved = run_day.describe_file(out, matched)
    moved.rename(moved.with_suffix(".moved"))
    assert calls()["describe"] == 14
    moved.with_suffix(".moved").rename(moved)

    # the build makes exactly that call, with the outfits; the code keeps only a clear match
    sent = []

    def fake(model, system, parts, schema):
        sent.append((system, parts[-1]["text"], schema["properties"]["people"]["items"]["properties"]["name"]["enum"]))
        data = json.loads(run_day.describe_file(out, stale).read_text())["data"]
        return {**data, "strangers": 2, "people": [
            {"name": "Ben", "doing": "walks ahead", "eating": True, "drinking": False, "eyes_closed_or_looking_away": True, "shirt": "green", "legs": "sand"},
            {"name": "Mia", "doing": "waves", "eating": False, "drinking": False, "eyes_closed_or_looking_away": False, "shirt": "blue", "legs": "denim"}]}, {"cost": 0.0025}
    monkeypatch.setattr(describe, "generate_json", fake)
    with gemini.paid_calls_blocked():   # anything but the faked describe call raises
        run_day.run(berlin)
    assert len(sent) == 1
    system, text, names = sent[0]
    assert system == describe.SYSTEM_BY_CLOTHES and "- Mia: honey shirt, sand legs" in text and names == ["Ben", "Jonas", "Lea", "Mia"]
    c = json.loads(run_day.describe_file(out, stale).read_text())
    assert c["meta"]["outfits"] == today
    assert [(q["name"], q["by"]) for q in c["data"]["people"]] == [("Ben", "clothes")] and c["data"]["strangers"] == 3   # Mia wore Jonas's outfit
    assert calls()["describe"] == 0   # no surprise reruns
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


def test_blocks_become_railings_and_decks():
    """Older venue results built railings and terraces from blocks (a solid black wall, people on a dark building).
    to_layout turns them into railing and deck in place; other blocks stay as they are (the Berlin stage too)."""
    block = lambda i, at, size, **kw: {"type": "block", "id": i, "at": at, "rot": 0, "size": size, **kw}
    props = [
        block("railing_left", [-1.8, 0.4], [2.4, 1, 0.15], color="charcoal"),
        block("side_fence", [4, 0], [0.1, 0.9, 3], rot=10),                    # runs along its depth
        block("barrier_wall", [0, 3], [3, 1, 1.2]),                             # not thin: stays a block
        block("viewing_deck", [-3, 2.5], [5, 1.2, 4], color="graphite"),        # someone's prop
        block("terrace", [5, 5], [2, 0.3, 4], rot=90, color="stone"),           # someone stands on it, turned
        block("stage_main", [0, -4], [11, 0.5, 3], color="magenta"),            # the speaker's prop, but a stage
        block("heart_sculpture", [3, 2.5], [2.2, 2.2, 0.6], color="red"),
    ]
    people = [{"at": [-3, 2.5], "prop": "viewing_deck"}, {"at": [6.8, 5.5]}, {"at": [0, -4], "prop": "stage_main"}]
    out = {q["id"]: q for q in run_day.blocks_to_types(props, people)}
    assert out["railing_left"] == {"type": "railing", "id": "railing_left", "at": [-1.8, 0.4], "rot": 0, "size": [2.4],
                                   "color": "charcoal", "height": 1}
    assert (out["side_fence"]["type"], out["side_fence"]["size"], out["side_fence"]["rot"]) == ("railing", [3], 100)
    assert out["viewing_deck"] == {**props[3], "type": "deck", "color": "wood"}
    assert out["terrace"] == {**props[4], "type": "deck"}      # x 6.8 is on it only because it's turned 90 degrees
    for i in ("barrier_wall", "stage_main", "heart_sculpture"):
        assert out[i]["type"] == "block"


def test_short_names_from_real_labels():
    """The map labels' short names (export.short_name), on the real names and labels of the NYC and Berlin days."""
    from services.export import SHORT_MAX, short_name
    cases = [((None, "the New York Stock Exchange on Wall Street"), "New York Stock Exchange"),
             ((None, "the World Trade Center plaza in Manhattan"), "World Trade Center plaza"),
             ((None, "Washington Street in Brooklyn"), "Washington Street"),
             (("Empire Stores", "Empire Stores in DUMBO"), "Empire Stores"),
             (("Gorilla", "Gorilla Bäckerei"), "Gorilla Bäckerei"),         # the label says more than the map's name
             (("The DELTA", "The DELTA Campus"), "The DELTA Campus"),       # "The" is part of the name
             (("Schlachtensee", "the shore of Schlachtensee"), "Schlachtensee"),
             ((None, "a lakeside meadow in Schlachtensee"), "A lakeside meadow"),
             ((None, None), "")]
    for args, want in cases:
        assert short_name(*args) == want
    assert short_name("Gorilla", "Gorilla Bäckerei", "Gorilla") == "Gorilla"     # the venue call's own short name wins
    long = short_name(None, "the long grassy riverside promenade of the old harbour")
    assert len(long) <= SHORT_MAX and not long.endswith((" of", " the"))
