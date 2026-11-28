"""The map step (services/basemap.py): free, but Overpass is rate-limited, so a built map must never ask again, and the
area and the sea are easy to get wrong. No test here may reach the network (no_network, in conftest.py)."""
import json
import shutil
from pathlib import Path

import pytest

from services import basemap

REPO = Path(__file__).resolve().parents[2]
BERLIN_OUT = REPO / "testdata" / "berlin-day" / "out"
needs_berlin_map = pytest.mark.skipif(not (BERLIN_OUT / "map.json").is_file(), reason="testdata/berlin-day/out/map.json missing")


@needs_berlin_map
def test_a_built_map_makes_no_request(tmp_path, no_network):
    """map.json up to date: nothing happens. map.json gone (or VERSION bumped): rebuilt from the raw answers in out/map/,
    byte for byte, still without a request."""
    out = tmp_path / "out"
    out.mkdir()
    for name in ("day.json", "route.json", "map.json"):
        shutil.copy(BERLIN_OUT / name, out / name)
    shutil.copytree(BERLIN_OUT / "map", out / "map")
    d = json.loads((out / "day.json").read_text())
    gaps = list(json.loads((out / "route.json").read_text()).values())
    assert basemap.current(out, d["places"], d["photos"], gaps)[1]

    info = basemap.build_map(d["places"], out, d["photos"], gaps)
    assert info["cached"] and info["requests"] == 0
    before = (out / "map.json").read_bytes()
    (out / "map.json").unlink()
    assert not basemap.current(out, d["places"], d["photos"], gaps)[1]
    info = basemap.build_map(d["places"], out, d["photos"], gaps)
    assert not info["cached"] and info["requests"] == 0
    assert (out / "map.json").read_bytes() == before
    assert no_network == []


def test_area_has_a_margin_and_isnt_a_sliver():
    # two places 10 km apart east-west at 52.5° N: 15% margin each side, and at least half as deep as wide
    lat, k = 52.5, 111320 * 0.6088   # metres per degree of longitude there
    s, w, n, e = basemap.area([[lat, 13.0], [lat, 13.0 + 10_000 / k]])
    width, depth = (e - w) * k, (n - s) * 111320
    assert 12_900 < width < 13_100
    assert 6_400 < depth < 6_600
    # one place: at least MIN_MARGIN_M all round
    s, w, n, e = basemap.area([[lat, 13.0]])
    assert (n - s) * 111320 >= 2 * basemap.MIN_MARGIN_M and (e - w) * k >= 2 * basemap.MIN_MARGIN_M


def test_sea_lies_right_of_the_coastline():
    """OSM coastlines have the land on their left. Map metres: x east, z south, so north is -z."""
    lv = basemap.LEVELS[0]
    box = (-100, -100, 100, 100)
    [[north_sea]] = basemap.sea([[(200, 0), (-200, 0)]], box, lv)   # heading west: water to the north
    assert max(north_sea[1::2]) == 0 and min(north_sea[1::2]) == -100
    [[south_sea]] = basemap.sea([[(-200, 0), (200, 0)]], box, lv)   # heading east: water to the south
    assert min(south_sea[1::2]) == 0 and max(south_sea[1::2]) == 100
    # an island with no mainland in the box: the box is sea, the island a hole in it
    [rings] = basemap.sea([[(0, 0), (0, 50), (50, 50), (50, 0), (0, 0)]], box, lv)
    assert len(rings) == 2


def test_outer_ring_leaves_out_only_what_the_core_map_covers():
    """The outer ring keeps the file small by leaving out shapes the core map draws, but not those in the core's fading
    edge or crossing out of it (else they'd fade away there)."""
    core = (52.48, 13.37, 52.52, 13.44)        # about 4.5 km across
    outer = (52.45, 13.33, 52.55, 13.48)
    P = basemap.Proj(core)
    lat0, lng0 = P.lat0, P.lng0

    def ring(x0, z0, x1, z1):   # map metres -> a closed way's geometry
        pts = [(x0, z0), (x1, z0), (x1, z1), (x0, z1), (x0, z0)]
        return [{"lat": lat0 - z / 111320, "lon": lng0 + x / P.kx} for x, z in pts]

    lake = {"type": "way", "tags": {"natural": "water"}, "geometry": ring(-400, -400, 400, 400)}        # in the middle
    edge = {"type": "way", "tags": {"natural": "water"}, "geometry": ring(-400, -2100, 400, -1700)}    # in the fade band
    wood = {"type": "way", "tags": {"landuse": "forest"}, "geometry": ring(-500, 400, 500, 3000)}      # crosses out
    road_in = {"type": "way", "tags": {"highway": "primary"}, "geometry": ring(-300, -300, 300, 300)[:2]}
    road_out = {"type": "way", "tags": {"highway": "primary"}, "geometry": ring(-3000, -2000, 3000, 2000)[:2]}
    o = basemap.make_outer(core, outer, {"elements": [lake, edge, wood, road_in, road_out]})
    assert len(o["areas"]["water"]) == 1 and len(o["areas"]["wood"]) == 1
    assert len(o["lines"]["primary"]) == 1


def test_a_failing_server_hands_the_query_to_the_next(monkeypatch):
    """Overpass servers fail often (502/504, 429, hangs): a query goes to the next server in turn, the one that answered
    goes first next time, and a server that answered 429 gets its pause. No real request, no real waiting."""
    import urllib.error

    calls, sleeps = [], []
    a, b, c = basemap.ENDPOINTS

    def fake_post(query, seconds, endpoint):
        calls.append(endpoint)
        if endpoint == a:
            raise urllib.error.HTTPError(endpoint, 429, "Too Many Requests", {}, None)
        if endpoint == b:
            raise urllib.error.HTTPError(endpoint, 504, "Gateway Timeout", {}, None)
        return {"elements": [], "from": endpoint}

    monkeypatch.setattr(basemap, "_post_within", fake_post)
    monkeypatch.setattr(basemap.time, "sleep", sleeps.append)
    monkeypatch.setattr(basemap, "_order", list(basemap.ENDPOINTS))
    monkeypatch.setattr(basemap, "_rest_until", {})

    data, n = basemap._fetch("q")
    assert data["from"] == c and n == 3 and calls == [a, b, c]
    assert sleeps == list(basemap.WAITS_S[:2])
    assert basemap._order[0] == c and a in basemap._rest_until

    calls.clear()
    basemap._fetch("q2")
    assert calls == [c]   # the server that answered last goes first

    def all_fail(query, seconds, endpoint):
        calls.append(endpoint)
        raise TimeoutError("hangs")

    monkeypatch.setattr(basemap, "_post_within", all_fail)
    with pytest.raises(TimeoutError) as e:
        basemap._fetch("q3")
    assert e.value.requests == basemap.TRIES
