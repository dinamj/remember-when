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
