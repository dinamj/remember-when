"""The award set code picks (awards.select): Mario Party style, almost everyone gets a star and one person gets two.
Logic that's easy to break, on a made-up day; no model call."""
import collections

from services import awards


def photo(i, by, hhmm, place="place1", inside=(), funny=0, shot="medium"):
    return {"id": f"p{i:02d}", "uploader": by, "time": f"2026-05-15T{hhmm}:00-04:00", "place": place, "on_the_way": None,
            "faces": [{"person": k} for k in inside], "blurry": False, "burst": None, "burst_best": None,
            "description": {"people": [], "shot_type": shot, "funny_score": funny}}


def day():
    """Like the New York day: Robin took most photos, the first and the last, and is in few; the others top nothing in
    the catalog. Rouven took the funniest photo; Robin photographed Michi three times; Rouven and Michi took two
    close-ups each (a tie: nobody wins the Close-up Star)."""
    people = {"rouven": "Rouven", "michi": "Michi", "robin": "Robin"}
    ps = [photo(1, "robin", "14:05"), photo(2, "robin", "14:13", inside=["michi"]), photo(3, "rouven", "14:14", inside=["robin"]),
          photo(4, "michi", "14:18", shot="closeup"), photo(5, "robin", "15:59", "place2"), photo(6, "robin", "16:04", "place2"),
          photo(7, "michi", "16:54", "place2", shot="closeup"), photo(8, "rouven", "17:17", "place2", shot="closeup"),
          photo(9, "rouven", "17:25", "place2", funny=3, shot="closeup"), photo(10, "michi", "17:59", "place3"),
          photo(11, "rouven", "19:05", "place3"), photo(12, "michi", "19:17", "place3"),
          photo(13, "robin", "19:20", "place3", inside=["michi", "robin", "rouven"]), photo(14, "robin", "19:22", "place3", inside=["michi"], funny=1),
          photo(15, "robin", "19:31", "place3")]
    places = [{"id": f"place{i}", "label": f"place {i}"} for i in (1, 2, 3)]
    return people, ps, places


def test_everyone_gets_a_star_and_one_person_two():
    people, ps, places = day()
    rows = awards.facts({"people": people, "photos": ps})
    el = awards.eligible(rows, people, [{"who": "Robin", "gag": "takes all the photos", "evidence": []}], places)
    given, star = awards.select(el, people, ps[0]["time"])

    stars = collections.Counter(e["winner"] for e in given)
    assert set(stars) == set(people)                       # nobody goes home empty-handed
    assert star == "robin" and stars["robin"] == 2         # the clear winner, the only one with two
    assert sorted(stars.values()) == [1, 1, 2]
    assert len(given) == awards.how_many(len(people)) == 4
    assert given[-1]["winner"] == star                     # the star's second award comes last
    robin = [e for e in given if e["winner"] == "robin"]
    assert not (robin[0]["same"] and robin[0]["same"] == robin[1]["same"])   # not Paparazzi and Ghost both
    assert "gag" not in [e["id"] for e in robin]          # the Running Gag Star only if nothing else is left
    assert "closeup" not in [e["id"] for e in el]          # a tie for first wins nothing
    assert {e["id"] for e in given if e["winner"] != "robin"} == {"golden", "cover"}

    # the same day, rebuilt from scratch, gives the same set (the per-day order is seeded, nothing random)
    again, star2 = awards.select(awards.eligible(awards.facts({"people": people, "photos": ps}), people,
                                                 [{"who": "Robin", "gag": "takes all the photos", "evidence": []}], places), people, ps[0]["time"])
    assert star2 == star and [(e["id"], e["winner"]) for e in again] == [(e["id"], e["winner"]) for e in given]


def test_big_group_never_two_stars_of_the_day():
    """Seven people, more than the six awards: the star still has two, nobody else more than one."""
    people = {f"k{i}": f"P{i}" for i in range(7)}
    ps = []
    for i in range(7):   # person i takes i + 1 photos, each at its own place; the first of each place is theirs
        ps += [photo(len(ps) + 1, f"k{i}", f"{9 + i:02d}:{j * 5:02d}", f"place{i}") for j in range(i + 1)]
    places = [{"id": f"place{i}", "label": f"place {i}"} for i in range(7)]
    rows = awards.facts({"people": people, "photos": ps})
    given, star = awards.select(awards.eligible(rows, people, [], places), people, ps[0]["time"])
    stars = collections.Counter(e["winner"] for e in given)
    assert len(given) == 6 and stars[star] == 2 and max(v for k, v in stars.items() if k != star) == 1


def test_host_awards_replace_the_code_pick(tmp_path):
    """out/host-awards.json is the set, in its order: a catalog id takes name, why and proof from the code, your own id needs
    name, for and why, a proof can be a file name. Without the file nothing changes (None: select picks)."""
    import json
    import pytest

    people, ps, places = day()
    for i, p in enumerate(ps, 1):
        p["file"] = f"photos/{p['uploader']}/IMG_{i:02d}.jpg"
    d = {"people": people, "photos": ps}
    rows = awards.facts(d)
    assert awards.host_awards(tmp_path, d, rows, people, places) is None

    (tmp_path / "out").mkdir()
    f = tmp_path / "out" / awards.HOST_FILE
    f.write_text(json.dumps({"awards": [
        {"id": "paparazzi", "winner": "robin"},
        {"id": "charger", "winner": "michi", "name": "Charger Hero Star", "for": "lending a charger", "why": "lent it", "proof": ["IMG_02.jpg", "p03"]}]}))
    given, star = awards.host_awards(tmp_path, d, rows, people, places)
    assert star is None and [e["id"] for e in given] == ["paparazzi", "charger"]   # the file's order, nobody crowned
    assert given[0]["name"] == "Paparazzi Star" and "took 7 of 15" in given[0]["why"] and given[0]["proof"]
    assert given[1]["name"] == "Charger Hero Star" and given[1]["proof"] == ["p02", "p03"]

    f.write_text(json.dumps({"awards": [{"id": "charger", "winner": "michi"}]}))
    with pytest.raises(ValueError):   # an id the catalog doesn't know needs its own words
        awards.host_awards(tmp_path, d, rows, people, places)
