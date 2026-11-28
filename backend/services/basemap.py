"""Step 0d: the map of the day from OpenStreetMap, for the player's map level. No AI and no cost.

The player paints the ground from this file: areas (forest, parks, water, grass, built-up land, cemeteries), roads by
class, rail and suburban/subway lines, stations, and around each place sharper detail (small streets, footpaths,
buildings with heights) plus forest trees. Same format as frontend/public/berlin-map.json, the hand-made Berlin map it
replaces: metres from `origin` ([lng, lat], the area's centre), x east, z south.

Area: the bounding box of the places, the routes between them and the photos taken on the way, plus MARGIN (at least
MIN_MARGIN_M), no flatter than MIN_ASPECT, at most MAX_SIDE_M a side. Larger areas get less detail (LEVELS), so the
file stays a few MB.

Outer ring (map.json `outer`): a larger, coarse map around the area (water, forests, parks, major roads), out to what
the player's camera sees (seen_ground: the screen's corners on the ground, for the opening view and the trip camera)
plus OUTER_MARGIN (fully drawn) and OUTER_PAD (the fade band). The player fades the area's edge into it and its own
edge into the background, so no map border shows. The area itself, its level and its detail don't change with it.
One more Overpass query (outer_query).

Data: the Overpass API, free with fair use: one POST query for the base map (by bounding box) and one per place for
its detail (around its centre), one at a time. Each query goes to the public servers with the whole planet in turn
(ENDPOINTS: overpass-api.de, VK Maps, private.coffee; the same data, so the same answer), up to TRIES tries with
growing waits (_fetch). Cached in <day>/out/:
- out/map/<query key>.json.gz: the raw answer, keyed by the query text (so by the area, or by the place's centre).
  Answers the current map doesn't use are deleted after a complete build.
- out/map.json: the result, with meta.key = the area, the outer ring's area, the places (ids and centres) and VERSION. A build whose
  map.json has the current key makes no request and writes nothing; a changed VERSION rebuilds from the raw answers.
If the base query fails, the build goes on without a map (the player then shows plain ground). If a place's detail
fails, the map is written without it (meta.partial lists those places) and the next build asks again for just those;
the same for the outer ring (meta.outer false).

    .venv/bin/python backend/cli.py map testdata/berlin-day
"""
import gzip
import json
import math
import pathlib
import random
import re
import threading
import time
import urllib.parse
import urllib.request

from .keys import key_of
from .route import dp_keep

VERSION = 6           # bump when the processing changes: map.json is rebuilt from the cached raw answers
UA = {"User-Agent": "photo-day-pipeline/0.1 (hackathon prototype)"}
TIMEOUT_S = 180       # the query's own timeout on the server; the client gives up 60 s after it
# Public Overpass servers with the whole planet, free and without a key (wiki.openstreetmap.org/wiki/Overpass_API): the
# same query gets the same answer from each, up to the last minutes' edits. All allow this use: overpass-api.de
# with fair use (a User-Agent, one query at a time, a 30 s pause after a 429), private.coffee (formerly kumi.systems)
# and VK Maps without a limit. Tried in turn (_fetch), in the order they did best in a test (5 tiny queries each:
# overpass-api.de 1 answer then refused connections, VK Maps 4 in 5-10 s, private.coffee none, every one hung 60 s).
ENDPOINTS = ("https://overpass-api.de/api/interpreter",
             "https://maps.mail.ru/osm/tools/overpass/api/interpreter",
             "https://overpass.private.coffee/api/interpreter")
ENDPOINT = ENDPOINTS[0]
TRIES = 6                 # per query, each on the next server
WAITS_S = (2, 5, 10, 20, 40)   # before the 2nd, 3rd, ... try
PER_TRY_S = 180           # one try's whole answer (a server that hangs costs this once: it goes last)
QUERY_BUDGET_S = 600      # no new try after this long on one query
BUSY_WAIT_S = 30          # a server that answered 429 (too many requests) gets no request for this long
M_PER_DEG = 111320

MARGIN = 0.15         # around the places, routes and photos on the way, of the area's size ...
MIN_MARGIN_M = 1500   # ... but at least this much
MIN_ASPECT = 0.5      # the short side is at least half the long one (the overview camera looks at it at an angle)
MAX_SIDE_M = 80_000   # larger: centred on the places' middle and cut off
CLIP_M = 500          # areas and lines are cut off this far outside the area
DETAIL_LINES_M = 1800  # small streets and paths around a place: the player's sharp patch has this radius
DETAIL_BLD_M = 1000   # buildings around a place
SAME_SITE_M = 150     # a place this close to an earlier one shares its detail (revisits, neighbours)
MAX_STATIONS = 30     # the stations nearest to the places and routes ...
STATION_LINE_M = 60   # ... on a rail or transit line the map draws (underground stops have no line on the map)
STATION_GAP_M = 300   # stations closer than this to a nearer one are left out (the same stop mapped twice)
TREES_R = 2500        # forest trees around each place ...
TREE_STEP_M = 70      # ... on a jittered grid: every point in a forest, PARK_TREES of those in a park
PARK_TREES = 0.3
MAX_TREES = 4000

# The outer ring: a larger, coarser area around the map, so the player's camera never sees past the map's edge. Its size
# comes from what the camera sees (footprint): the camera itself is the player's and doesn't change. Keep these in step
# with frontend/src/player/engine/mapScene.ts (HOME_*), PlayerEngine.ts (homeOf, FOLLOW_*, the orbit while playing)
# and rules.ts (followFarOverM). Camera vectors: (x east, y up, z south), in metres.
CAM_FOV_DEG = 38                       # vertical
CAM_U = 50                             # metres per map unit of the player
HOME_PER_SPAN, HOME_MIN_M = 1.13, 80 * CAM_U   # opening view distance: span of the places (z counts 1.6 times) x this
HOME_DIR = (0, 300, 190)               # landscape screens: from the south
HOME_TALL = (250, 600, 0)              # portrait screens: from the east and higher, per hypot(300, 190) of the distance
HOME_SOUTH_M = 4 * CAM_U               # the opening view looks at the places' middle, this far south of it
FOLLOW_NEAR, FOLLOW_FAR = (0, 14 * CAM_U, 16 * CAM_U), (0, 48 * CAM_U, 54 * CAM_U)   # the trip camera behind the group
FOLLOW_FAR_OVER_M = 4000               # routes longer than this are followed from FOLLOW_FAR
SCREENS = (3.0, 0.6)                   # the stage's width / height: a 21:9 window (2100x900: 2.95), a phone (0.61)
ORBIT_RAD = 0.15                       # while playing, the opening view turns slowly (about 3.5 s at 60 fps)
FOG_FAR_M = 1300 * CAM_U               # rays that don't reach the ground end here (all fog)
OUTER_MARGIN = 0.2                     # fully drawn ground around what the camera sees, of its longer side (at
OUTER_MIN_MARGIN_M = 1500              # least this), so the fade starts well past the screen's edges
OUTER_PAD = 0.08                       # around that, of its longer side (at least this): the player fades the outer
OUTER_MIN_PAD_M = 1000                 # edge into the background over this band
OUTER_MAX_SIDE_M = 160_000
OUTER_TOL, OUTER_MIN_AREA = 25, 100_000   # coarse: simplify tolerance (m), smallest area kept (m²)
OUTER_ROADS = "motorway|trunk|primary"
OUTER_AREAS = ("water", "wood", "park")
CORE_FADE_M = 800                      # the player fades the core map's edge into the outer ring over this band

ROADS_ALL = "motorway|trunk|primary|secondary|tertiary"
# by the area's longer side: roads drawn, simplify tolerance (m), smallest area kept (m²), built-up land and grass
LEVELS = [
    {"side": 15_000, "roads": ROADS_ALL, "tol": 3, "min_area": 800, "minor_areas": True},
    {"side": 35_000, "roads": ROADS_ALL, "tol": 6, "min_area": 4000, "minor_areas": True},
    {"side": MAX_SIDE_M, "roads": "motorway|trunk|primary", "tol": 20, "min_area": 60_000, "minor_areas": False},
]

# area classes, first match wins (a park mapped as grass is a park); tags as (key, values)
AREAS = [
    ("water", [("natural", "water"), ("waterway", "riverbank"), ("landuse", "reservoir|basin")]),
    ("wood", [("landuse", "forest"), ("natural", "wood")]),
    ("cemetery", [("landuse", "cemetery"), ("amenity", "grave_yard")]),
    ("park", [("leisure", "park|garden")]),
    ("grass", [("landuse", "grass|meadow|recreation_ground|village_green|allotments"), ("natural", "grassland|heath|scrub"),
               ("leisure", "golf_course")]),
    ("built", [("landuse", "commercial|industrial|retail")]),   # not residential: it covers whole cities, the ground colour says it
]
MINOR_AREAS = {"grass", "built"}   # left out of the largest areas
MINOR = "residential|living_street|unclassified|pedestrian"
PATHS = "footway|path|cycleway|track|steps|bridleway"
_last = [0.0]          # when the last request went out (one a second at most, from all threads)
_lock = threading.Lock()
_order = list(ENDPOINTS)   # the server that answered last first, one that failed last
_rest_until = {}       # endpoint -> time.time() before which it gets no request (after a 429)


# ------------------------------------------------------------------ the area
def area_points(places, photos=(), gaps=()):
    """[lat, lng] of everything the map has to show: place centres, route points, photos taken on the way."""
    pts = [list(pl["centre"]) for pl in places if pl.get("centre")]
    pts += [list(p) for g in gaps for p in g.get("pts", [])]
    pts += [list(p["gps"]) for p in photos if p.get("gps") and p.get("on_the_way")]
    return pts


def area(points):
    """(south, west, north, east) around [lat, lng] points: MARGIN, MIN_MARGIN_M, MIN_ASPECT and MAX_SIDE_M applied,
    rounded outward to 4 decimals (about 10 m), so tiny shifts of a route don't make a new area."""
    lats, lngs = [p[0] for p in points], [p[1] for p in points]
    mid_lat = (min(lats) + max(lats)) / 2
    kx = M_PER_DEG * math.cos(math.radians(mid_lat))
    cx, cz = (min(lngs) + max(lngs)) / 2 * kx, (min(lats) + max(lats)) / 2 * M_PER_DEG   # centre, metres
    w, h = (max(lngs) - min(lngs)) * kx, (max(lats) - min(lats)) * M_PER_DEG
    w, h = w + 2 * max(w * MARGIN, MIN_MARGIN_M), h + 2 * max(h * MARGIN, MIN_MARGIN_M)
    w, h = max(w, h * MIN_ASPECT), max(h, w * MIN_ASPECT)
    w, h = min(w, MAX_SIDE_M), min(h, MAX_SIDE_M)
    s, n = (cz - h / 2) / M_PER_DEG, (cz + h / 2) / M_PER_DEG
    west, east = (cx - w / 2) / kx, (cx + w / 2) / kx
    return (math.floor(s * 1e4) / 1e4, math.floor(west * 1e4) / 1e4, math.ceil(n * 1e4) / 1e4, math.ceil(east * 1e4) / 1e4)


def footprint(target, off, aspect, fov_deg=CAM_FOV_DEG):
    """Where the four corners of the screen meet the ground, [(x, z)] in metres, for a camera at target + off looking
    at target (on the ground). A corner ray that doesn't go down far enough ends at FOG_FAR_M."""
    tx, tz = target
    fx, fy, fz = (-c for c in off)
    n = math.sqrt(fx * fx + fy * fy + fz * fz)
    f = (fx / n, fy / n, fz / n)
    r = (-f[2], 0.0, f[0])                       # forward x up (0, 1, 0)
    rn = math.hypot(r[0], r[2])
    r = (r[0] / rn, 0.0, r[2] / rn)
    u = (r[1] * f[2] - r[2] * f[1], r[2] * f[0] - r[0] * f[2], r[0] * f[1] - r[1] * f[0])
    ty = math.tan(math.radians(fov_deg) / 2)
    out = []
    for sx in (-1, 1):
        for sy in (-1, 1):
            d = [f[i] + r[i] * sx * ty * aspect + u[i] * sy * ty for i in range(3)]
            length = math.sqrt(sum(c * c for c in d))
            t = FOG_FAR_M / length if d[1] >= 0 else min(off[1] / -d[1], FOG_FAR_M / length)
            out.append((tx + off[0] + t * d[0], tz + off[2] + t * d[2]))
    return out


def _rot_y(v, a):
    """v turned about the up axis by a radians, as three.js applyAxisAngle((0, 1, 0), a) does."""
    x, y, z = v
    return (x * math.cos(a) + z * math.sin(a), y, -x * math.sin(a) + z * math.cos(a))


def seen_ground(places_xz, legs):
    """[(x, z)] of the ground the player's camera sees: the opening view (wide and portrait screens, turned as far as
    the slow orbit gets) and the trip camera all along the routes. places_xz: [(x, z)] metres; legs: [(m, [(x, z)])]."""
    xs, zs = [p[0] for p in places_xz], [p[1] for p in places_xz]
    span = max(max(xs) - min(xs), (max(zs) - min(zs)) * 1.6)
    dist = max(HOME_MIN_M, span * HOME_PER_SPAN)
    target = ((min(xs) + max(xs)) / 2, (min(zs) + max(zs)) / 2 + HOME_SOUTH_M)
    k = dist / math.hypot(HOME_DIR[1], HOME_DIR[2])
    wide = tuple(c * k for c in HOME_DIR)
    tall = tuple(c * k for c in HOME_TALL)
    pts = []
    for a in (0, ORBIT_RAD / 2, ORBIT_RAD):
        pts += footprint(target, _rot_y(wide, a), SCREENS[0])
        pts += footprint(target, _rot_y(tall, a), SCREENS[1])
    for m, line in legs:
        off = FOLLOW_FAR if m > FOLLOW_FAR_OVER_M else FOLLOW_NEAR
        for p in line:
            for aspect in SCREENS:
                pts += footprint(p, off, aspect)
    return pts


def outer_area(bbox, places, gaps=()):
    """(south, west, north, east) of the outer ring: the core area (bbox) and what the camera sees (seen_ground) plus
    OUTER_MARGIN, plus OUTER_PAD (the fade band), at most OUTER_MAX_SIDE_M a side, rounded outward to 3 decimals
    (about 100 m)."""
    P = Proj(bbox)
    s, w, n, e = bbox
    (x0, z1), (x1, z0) = P(s, w), P(n, e)
    cps = [P(*pl["centre"]) for pl in places if pl.get("centre")]
    legs = [(g.get("m", 0), [P(*p) for p in g.get("pts", [])]) for g in gaps]
    seen = seen_ground(cps, legs) + [(x0, z0), (x1, z1)]
    ox0, ox1 = min(p[0] for p in seen), max(p[0] for p in seen)
    oz0, oz1 = min(p[1] for p in seen), max(p[1] for p in seen)
    margin = max(OUTER_MIN_MARGIN_M, OUTER_MARGIN * max(ox1 - ox0, oz1 - oz0))
    ox0, ox1, oz0, oz1 = ox0 - margin, ox1 + margin, oz0 - margin, oz1 + margin
    pad = max(OUTER_MIN_PAD_M, OUTER_PAD * max(ox1 - ox0, oz1 - oz0))
    ox0, ox1 = max(ox0 - pad, -OUTER_MAX_SIDE_M / 2), min(ox1 + pad, OUTER_MAX_SIDE_M / 2)
    oz0, oz1 = max(oz0 - pad, -OUTER_MAX_SIDE_M / 2), min(oz1 + pad, OUTER_MAX_SIDE_M / 2)
    lat = lambda z: P.lat0 - z / M_PER_DEG
    lng = lambda x: P.lng0 + x / P.kx
    return (math.floor(lat(oz1) * 1e3) / 1e3, math.floor(lng(ox0) * 1e3) / 1e3,
            math.ceil(lat(oz0) * 1e3) / 1e3, math.ceil(lng(ox1) * 1e3) / 1e3)


def outer_pad_m(outer):
    """The outer ring's fade band (metres): the pad outer_area added (not the margin inside it), from the outer area's
    own size."""
    s, w, n, e = outer
    side = max((e - w) * M_PER_DEG * math.cos(math.radians((s + n) / 2)), (n - s) * M_PER_DEG)
    return round(max(OUTER_MIN_PAD_M, side * OUTER_PAD / (1 + 2 * OUTER_PAD)))


class Proj:
    """lat/lng to the player's map metres: origin = the area's centre, x east, z south (episode.ts, toMapOf)."""

    def __init__(self, bbox):
        s, w, n, e = bbox
        self.lng0, self.lat0 = round((w + e) / 2, 5), round((s + n) / 2, 5)
        self.kx = M_PER_DEG * math.cos(math.radians(self.lat0))

    def __call__(self, lat, lng):
        return ((lng - self.lng0) * self.kx, -(lat - self.lat0) * M_PER_DEG)


def level_of(bbox):
    s, w, n, e = bbox
    side = max((e - w) * M_PER_DEG * math.cos(math.radians((s + n) / 2)), (n - s) * M_PER_DEG)
    return next((i for i, lv in enumerate(LEVELS) if side <= lv["side"] + 50), len(LEVELS) - 1)


def anchors(places):
    """The places that get their own detail: [(id, lat, lng)], skipping a place within SAME_SITE_M of an earlier one."""
    out = []
    for pl in places:
        if not pl.get("centre"):
            continue
        lat, lng = pl["centre"]
        if all(math.hypot((lat - a[1]) * M_PER_DEG, (lng - a[2]) * M_PER_DEG * math.cos(math.radians(lat))) > SAME_SITE_M for a in out):
            out.append((pl["id"], lat, lng))
    return out


def map_key(bbox, places, outer=None):
    """What map.json is made from: the area, the outer ring's area, the places (ids and centres) and VERSION."""
    return key_of({"v": VERSION, "bbox": bbox, "outer": outer, "places": [[pl["id"], round(pl["centre"][0], 5), round(pl["centre"][1], 5)]
                                                          for pl in places if pl.get("centre")]})


# ------------------------------------------------------------------ the queries
def _tag_filters(pairs, kinds=("way", "relation")):
    out = []
    for k, vals in pairs:
        for kind in kinds:
            extra = '[type=multipolygon]' if kind == "relation" else ""
            out.append(f'{kind}["{k}"~"^({vals})$"]{extra};')
    return out


def base_query(bbox, level):
    lv = LEVELS[level]
    s, w, n, e = bbox
    parts = []
    for cls, pairs in AREAS:
        if cls in MINOR_AREAS and not lv["minor_areas"]:
            continue
        parts += _tag_filters(pairs)
    parts += [f'way["highway"~"^({lv["roads"]})(_link)?$"];',
              'way["railway"="rail"][!"service"];',
              'way["railway"~"^(light_rail|subway)$"]["tunnel"!="yes"];',
              'way["natural"="coastline"];',
              'node["railway"~"^(station|halt)$"]["name"];']
    body = "\n".join(parts)
    return f"[out:json][timeout:{TIMEOUT_S}][maxsize:536870912][bbox:{s},{w},{n},{e}];\n(\n{body}\n);\nout geom qt;"


def outer_query(outer):
    """The outer ring: water, forests, parks, the coastline and major roads only."""
    s, w, n, e = outer
    parts = []
    for cls, pairs in AREAS:
        if cls in OUTER_AREAS:
            parts += _tag_filters([(k, "park" if cls == "park" else v) for k, v in pairs])   # no gardens: many, tiny
    parts += [f'way["highway"~"^({OUTER_ROADS})$"];', 'way["natural"="coastline"];']
    body = "\n".join(parts)
    return f"[out:json][timeout:{TIMEOUT_S}][maxsize:536870912][bbox:{s},{w},{n},{e}];\n(\n{body}\n);\nout geom qt;"


def detail_query(lat, lng):
    """Buildings, small streets and paths around one place (one query per place: lighter, and a new place fetches only
    its own)."""
    return (f"[out:json][timeout:{TIMEOUT_S}][maxsize:536870912];\n(\n"
            f'way["building"](around:{DETAIL_BLD_M},{lat:.5f},{lng:.5f});\n'
            f'way["highway"~"^({MINOR}|{PATHS})$"]["footway"!~"^(sidewalk|crossing)$"]["area"!="yes"]'
            f"(around:{DETAIL_LINES_M},{lat:.5f},{lng:.5f});\n);\nout geom qt;")


def _post(query, endpoint=ENDPOINT, limit=TIMEOUT_S + 60):
    """One request to one Overpass server; the whole answer within limit seconds. Raises on any failure, also on an
    answer that is cut off (a 200 with an error remark)."""
    with _lock:
        wait = 1.05 - (time.time() - _last[0])
        _last[0] = time.time() + max(wait, 0)
    if wait > 0:
        time.sleep(wait)
    req = urllib.request.Request(endpoint, data=urllib.parse.urlencode({"data": query}).encode(), headers=UA)
    deadline = time.time() + limit   # the whole answer, not just each read: a stuck server can't hold a build
    with urllib.request.urlopen(req, timeout=min(limit, TIMEOUT_S + 20)) as r:
        chunks = []
        while chunk := r.read1(1 << 16):   # read1: back after each receive, so a trickling answer meets the deadline
            chunks.append(chunk)
            if time.time() > deadline:
                raise TimeoutError("Overpass took too long")
    data = json.loads(b"".join(chunks))
    remark = data.get("remark") or ""
    if re.search(r"error|timed out|out of memory", remark, re.I):   # Overpass answers 200 with a partial result then
        raise RuntimeError(f"Overpass: {remark[:200]}")
    return data


def _post_within(query, seconds, endpoint=ENDPOINT):
    """_post with a hard time limit: a connection that hangs anywhere (handshake, headers, a trickling body) can't hold
    up the build. The stuck thread is left behind (daemon) and ends with its socket."""
    box = {}

    def work():
        try:
            box["data"] = _post(query, endpoint, seconds)
        except Exception as e:
            box["error"] = e

    t = threading.Thread(target=work, daemon=True)
    t.start()
    t.join(seconds)
    if t.is_alive():
        raise TimeoutError(f"Overpass took longer than {seconds} s")
    if "error" in box:
        raise box["error"]
    return box["data"]


def _host(endpoint):
    return urllib.parse.urlsplit(endpoint).hostname


def _pick():
    """The server for the next try: the first in _order that isn't resting after a 429, else the one that rests
    shortest (after waiting for it)."""
    with _lock:
        now = time.time()
        ep = next((e for e in _order if _rest_until.get(e, 0) <= now), None) or min(_order, key=lambda e: _rest_until.get(e, 0))
        wait = _rest_until.get(ep, 0) - now
    if wait > 0:
        time.sleep(wait)
    return ep


def _fetch(query):
    """The answer to an Overpass query from the first server that gives one: up to TRIES tries, each on the next server
    in turn (ENDPOINTS: the same OSM data, so the same answer), with growing waits between them (WAITS_S). The server
    that answered goes first for the next query, one that failed to the end. Returns (data, requests made); when every
    try fails, raises the last error with .requests set."""
    start, err, n = time.time(), None, 0
    for i in range(TRIES):
        if i:
            if time.time() + WAITS_S[i - 1] - start > QUERY_BUDGET_S:
                break
            time.sleep(WAITS_S[i - 1])
        ep = _pick()
        n += 1
        try:
            data = _post_within(query, PER_TRY_S, ep)
        except Exception as e:
            err = e
            with _lock:
                if ep in _order:
                    _order.remove(ep)
                    _order.append(ep)
                if getattr(e, "code", None) == 429:   # too many requests: that server asks for a pause
                    _rest_until[ep] = time.time() + BUSY_WAIT_S
            nxt = f", next try in {WAITS_S[i]} s" if i + 1 < TRIES else ""
            print(f"  overpass: {_host(ep)} failed ({str(e)[:160]}){nxt}")
            continue
        with _lock:
            if ep in _order:
                _order.remove(ep)
                _order.insert(0, ep)
        return data, n
    err.requests = n
    raise err


def overpass(query, cache_dir):
    """The answer to an Overpass query: from cache_dir (keyed by the query text) or from the servers (_fetch).
    Returns (data, requests made)."""
    f = cache_dir / f"{key_of(query)}.json.gz"
    if f.exists():
        return json.loads(gzip.decompress(f.read_bytes())), 0
    data, tries = _fetch(query)
    cache_dir.mkdir(parents=True, exist_ok=True)
    f.write_bytes(gzip.compress(json.dumps(data, separators=(",", ":")).encode(), 6))
    return data, tries


# ------------------------------------------------------------------ geometry
def _ll(geom):
    return [(g["lat"], g["lon"]) for g in geom if g]   # members outside a cut-off answer can carry null points


def join_rings(segments, directed=False):
    """Chains from way segments ([(lat, lng)] or [(x, z)]) that meet end to end: the closed rings of a multipolygon's
    members, or the coastline (directed: segments are never reversed, as the coastline's direction says where the water
    is). A chain that doesn't close stays open."""
    segs = [list(s) for s in segments if len(s) >= 2]
    starts, ends = {}, {}
    for i, s in enumerate(segs):
        starts.setdefault(s[0], []).append(i)
        ends.setdefault(s[-1], []).append(i)
    used, rings = set(), []

    def take(cands):
        return next((j for j in cands if j not in used), None)

    for i, s in enumerate(segs):
        if i in used:
            continue
        used.add(i)
        cur = list(s)
        while cur[0] != cur[-1]:   # forward from the end
            j = take(starts.get(cur[-1], []))
            if j is not None:
                cur += segs[j][1:]
            elif not directed and (j := take(ends.get(cur[-1], []))) is not None:
                cur += segs[j][-2::-1]
            else:
                break
            used.add(j)
        while cur[0] != cur[-1]:   # backward from the start
            j = take(ends.get(cur[0], []))
            if j is not None:
                cur = segs[j][:-1] + cur
            elif not directed and (j := take(starts.get(cur[0], []))) is not None:
                cur = segs[j][:0:-1] + cur
            else:
                break
            used.add(j)
        rings.append(cur)
    return rings


def clip_ring(ring, box):
    """Sutherland-Hodgman: a ring of (x, z) cut to box (x0, z0, x1, z1)."""
    x0, z0, x1, z1 = box
    edges = [(lambda p: p[0] >= x0, lambda a, b: (x0, a[1] + (b[1] - a[1]) * (x0 - a[0]) / (b[0] - a[0]))),
             (lambda p: p[0] <= x1, lambda a, b: (x1, a[1] + (b[1] - a[1]) * (x1 - a[0]) / (b[0] - a[0]))),
             (lambda p: p[1] >= z0, lambda a, b: (a[0] + (b[0] - a[0]) * (z0 - a[1]) / (b[1] - a[1]), z0)),
             (lambda p: p[1] <= z1, lambda a, b: (a[0] + (b[0] - a[0]) * (z1 - a[1]) / (b[1] - a[1]), z1))]
    pts = ring[:-1] if len(ring) > 1 and ring[0] == ring[-1] else ring
    for inside, cut in edges:
        if not pts:
            break
        out, prev = [], pts[-1]
        for p in pts:
            if inside(p):
                if not inside(prev):
                    out.append(cut(prev, p))
                out.append(p)
            elif inside(prev):
                out.append(cut(prev, p))
            prev = p
        pts = out
    return pts + pts[:1] if pts else []


def clip_line(line, box):
    """A polyline of (x, z) cut to box: the pieces inside (Liang-Barsky per segment)."""
    x0, z0, x1, z1 = box
    pieces, cur = [], []
    for a, b in zip(line, line[1:]):
        dx, dz = b[0] - a[0], b[1] - a[1]
        t0, t1, ok = 0.0, 1.0, True
        for p, q in ((-dx, a[0] - x0), (dx, x1 - a[0]), (-dz, a[1] - z0), (dz, z1 - a[1])):
            if p == 0:
                if q < 0:
                    ok = False
                    break
            else:
                r = q / p
                if p < 0:
                    t0 = max(t0, r)
                else:
                    t1 = min(t1, r)
        if not ok or t0 > t1:
            if len(cur) > 1:
                pieces.append(cur)
            cur = []
            continue
        pa = (a[0] + t0 * dx, a[1] + t0 * dz)
        pb = (a[0] + t1 * dx, a[1] + t1 * dz)
        if not cur:
            cur = [pa]
        cur.append(pb)
        if t1 < 1:
            pieces.append(cur)
            cur = []
    if len(cur) > 1:
        pieces.append(cur)
    return pieces


def _near_lines(p, lines, d):
    """Whether point p is within d metres of any of the flat [x, z, ...] lines."""
    x, z = p
    for l in lines:
        for k in range(0, len(l) - 2, 2):
            ax, az, bx, bz = l[k], l[k + 1], l[k + 2], l[k + 3]
            if min(ax, bx) - d > x or max(ax, bx) + d < x or min(az, bz) - d > z or max(az, bz) + d < z:
                continue
            dx, dz = bx - ax, bz - az
            n = dx * dx + dz * dz
            t = 0 if n == 0 else max(0, min(1, ((x - ax) * dx + (z - az) * dz) / n))
            if math.hypot(ax + t * dx - x, az + t * dz - z) <= d:
                return True
    return False


def ring_area(ring):
    return abs(sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(ring, ring[1:]))) / 2


def flat(pts, tol):
    """(x, z) points simplified (Douglas-Peucker, tol metres) and rounded to whole metres: [x, z, x, z, ...]."""
    out = []
    for i in dp_keep(pts, tol):
        x, z = round(pts[i][0]), round(pts[i][1])
        if len(out) < 2 or (out[-2], out[-1]) != (x, z):
            out += [x, z]
    return out


def _in_rings(x, z, rings):
    inside = False
    for r in rings:
        for k in range(0, len(r) - 2, 2):
            ax, az, bx, bz = r[k], r[k + 1], r[k + 2], r[k + 3]
            if (az > z) != (bz > z) and x < ax + (z - az) * (bx - ax) / (bz - az):
                inside = not inside
    return inside


def _bounds(rings):
    xs = [v for r in rings for v in r[0::2]]
    zs = [v for r in rings for v in r[1::2]]
    return min(xs), min(zs), max(xs), max(zs)


# ------------------------------------------------------------------ classes
def area_class(tags):
    for cls, pairs in AREAS:
        if any(re.fullmatch(vals, tags.get(k, "")) for k, vals in pairs):
            return cls
    return None


def line_class(tags):
    hw, rw = tags.get("highway", ""), tags.get("railway", "")
    if hw:
        return hw.removesuffix("_link")
    if rw == "rail":
        return "rail"
    if rw in ("light_rail", "subway"):
        return "transit"
    return None


def height(tags):
    """A building's height in metres: height, else levels, else a guess by type."""
    m = re.match(r"\s*([\d.]+)", tags.get("height", "") or "")
    if m:
        try:
            return max(3, round(float(m.group(1))))
        except ValueError:
            pass
    m = re.match(r"\s*([\d.]+)", tags.get("building:levels", "") or "")
    if m:
        try:
            return max(3, round(float(m.group(1)) * 3.2 + 1))
        except ValueError:
            pass
    return 5 if tags.get("building") in ("house", "detached", "garage", "garages", "shed", "hut", "bungalow", "cabin", "roof") else 9


# ------------------------------------------------------------------ the map
def make_map(bbox, places, base, detail, path=()):
    """map.json from the two Overpass answers. places: [{id, centre}]; path: [lat, lng] of the places and routes
    (area_points), for the stations nearest to them."""
    lv = LEVELS[level_of(bbox)]
    P = Proj(bbox)
    s, w, n, e = bbox
    (bx0, bz1), (bx1, bz0) = P(s, w), P(n, e)
    bb = [round(bx0), round(bz0), round(bx1), round(bz1)]
    clip = (bx0 - CLIP_M, bz0 - CLIP_M, bx1 + CLIP_M, bz1 + CLIP_M)
    proj = lambda pts: [P(lat, lng) for lat, lng in pts]

    areas = {cls: [] for cls, _ in AREAS}
    lines = {k: [] for k in ("motorway", "trunk", "primary", "secondary", "tertiary", "rail", "transit")}
    stations, coast = {}, []
    for el in base.get("elements", []):
        tags = el.get("tags", {})
        if el["type"] == "node":
            x, z = P(el["lat"], el["lon"])
            stations.setdefault(tags["name"], (x, z))
            continue
        if tags.get("natural") == "coastline":
            coast.append(proj(_ll(el.get("geometry", []))))
            continue
        cls = area_class(tags)
        if el["type"] == "relation":
            if not cls:
                continue
            rings = join_rings([_ll(m.get("geometry", [])) for m in el.get("members", []) if m.get("type") == "way"])
        else:
            geom = _ll(el.get("geometry", []))
            if cls and len(geom) > 3 and geom[0] == geom[-1]:
                rings = [geom]
            else:
                lc = line_class(tags)
                if lc in lines:
                    lines[lc] += [flat(p, lv["tol"]) for p in clip_line(proj(geom), clip)]
                continue
        poly = []
        for r in rings:
            c = clip_ring(proj(r), clip)
            if len(c) >= 4 and ring_area(c) >= lv["min_area"]:
                f = flat(c, lv["tol"])
                if len(f) >= 8:
                    poly.append(f)
        if poly:
            areas[cls].append(poly)
    areas["water"] += sea(coast, (bx0, bz0, bx1, bz1), lv)   # the query's own box: coastline outside it is missing
    lines = {k: [l for l in v if len(l) >= 4] for k, v in lines.items()}

    # detail around the places: buildings to the nearest place (each once), small streets and paths to every place near
    anc = anchors(places)
    apos = {pid: P(lat, lng) for pid, lat, lng in anc}
    det = {pid: {"path": [], "minor": [], "bld": []} for pid in apos}
    minor_re, path_re = re.compile(f"^({MINOR})$"), re.compile(f"^({PATHS})$")
    for el in detail.get("elements", []):
        tags = el.get("tags", {})
        pts = proj(_ll(el.get("geometry", [])))
        if len(pts) < 2:
            continue
        if "building" in tags:
            if len(pts) < 4 or ring_area(pts) < 20:
                continue
            mx, mz = sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts)
            near = min(apos, key=lambda k: math.hypot(apos[k][0] - mx, apos[k][1] - mz))
            if math.hypot(apos[near][0] - mx, apos[near][1] - mz) <= DETAIL_BLD_M:
                f = flat(pts, 1)
                if len(f) >= 8:
                    det[near]["bld"].append([height(tags)] + f)
            continue
        hw = tags.get("highway", "")
        kind = "minor" if minor_re.match(hw) else "path" if path_re.match(hw) else None
        if not kind:
            continue
        for pid, (ax, az) in apos.items():
            box = (ax - DETAIL_LINES_M, az - DETAIL_LINES_M, ax + DETAIL_LINES_M, az + DETAIL_LINES_M)
            det[pid][kind] += [f for f in (flat(p, 2) for p in clip_line(pts, box)) if len(f) >= 4]

    # stations: on a drawn line, nearest to the places and routes
    spots = [P(lat, lng) for lat, lng in path] or list(apos.values())
    tracks = [l for k in ("rail", "transit") for l in lines[k]]
    on_line = {k: v for k, v in stations.items() if _near_lines(v, tracks, STATION_LINE_M)}
    near_st = sorted(on_line.items(), key=lambda kv: min(math.hypot(kv[1][0] - a[0], kv[1][1] - a[1]) for a in spots))
    inside = []
    for k, v in near_st:   # one dot per station: a stop mapped twice (S-Bahn and regional platforms) is one
        if bx0 <= v[0] <= bx1 and bz0 <= v[1] <= bz1 and all(math.hypot(v[0] - u[0], v[1] - u[1]) > STATION_GAP_M for _, u in inside):
            inside.append((k, v))
    inside = inside[:MAX_STATIONS]

    return {
        "origin": [P.lng0, P.lat0], "bb": bb, "areas": areas, "lines": lines, "detail": det,
        "stations": {k: [round(v[0]), round(v[1])] for k, v in inside},
        "places": {pl["id"]: [round(c) for c in P(*pl["centre"])] for pl in places if pl.get("centre")},
        "route": [], "trees": trees(areas, apos.values(), key_of(bbox)),
        "attribution": "© OpenStreetMap contributors",
    }


def make_outer(bbox, outer, data):
    """map.json's outer ring from its Overpass answer: water (with the sea), forests, parks and major roads in the outer
    area, coarse (OUTER_TOL, OUTER_MIN_AREA). Shapes wholly inside the core area, away from its fading edge
    (CORE_FADE_M), are left out: the core map draws those. Same metres as the core map (its origin)."""
    P = Proj(bbox)
    s, w, n, e = bbox
    (cx0, cz1), (cx1, cz0) = P(s, w), P(n, e)
    s, w, n, e = outer
    (ox0, oz1), (ox1, oz0) = P(s, w), P(n, e)
    box = (ox0, oz0, ox1, oz1)
    inner = (cx0 + CORE_FADE_M, cz0 + CORE_FADE_M, cx1 - CORE_FADE_M, cz1 - CORE_FADE_M)
    lv = {"tol": OUTER_TOL, "min_area": OUTER_MIN_AREA}
    proj = lambda pts: [P(lat, lng) for lat, lng in pts]

    def hidden(pts):
        return all(inner[0] < x < inner[2] and inner[1] < z < inner[3] for x, z in pts)

    areas = {cls: [] for cls in OUTER_AREAS}
    lines = {k: [] for k in OUTER_ROADS.split("|")}
    coast = []
    for el in data.get("elements", []):
        tags = el.get("tags", {})
        if tags.get("natural") == "coastline":
            coast.append(proj(_ll(el.get("geometry", []))))
            continue
        cls = area_class(tags)
        if el["type"] == "relation":
            if cls not in areas:
                continue
            rings = join_rings([_ll(m.get("geometry", [])) for m in el.get("members", []) if m.get("type") == "way"])
        else:
            geom = _ll(el.get("geometry", []))
            if cls in areas and len(geom) > 3 and geom[0] == geom[-1]:
                rings = [geom]
            else:
                lc = line_class(tags)
                if lc in lines:
                    lines[lc] += [f for f in (flat(p, OUTER_TOL) for p in clip_line(proj(geom), box) if not hidden(p)) if len(f) >= 4]
                continue
        poly = []
        for r in rings:
            c = clip_ring(proj(r), box)
            if len(c) >= 4 and ring_area(c) >= OUTER_MIN_AREA and not hidden(c):
                f = flat(c, OUTER_TOL)
                if len(f) >= 8:
                    poly.append(f)
        if poly:
            areas[cls].append(poly)
    areas["water"] += sea(coast, box, lv)
    return {"bb": [round(ox0), round(oz0), round(ox1), round(oz1)], "fade": outer_pad_m(outer), "core_fade": CORE_FADE_M,
            "areas": areas, "lines": lines}


def sea(coast, box, lv):
    """The sea, from the coastline ways (OSM has no sea polygons; land is left of a coastline's direction, the water
    right). Each chain is cut to the box; following it from where it enters to where it leaves, then along the box's
    edge clockwise (on the map, north up) to the next chain's entry, goes around a piece of sea. Islands (closed
    chains) become holes. A box with no coastline in it is land. Returns [polygon] or []."""
    if not coast:
        return []
    x0, z0, x1, z1 = box
    chains = join_rings(coast, directed=True)
    opens, islands = [], []
    for ch in chains:
        if ch[0] == ch[-1]:
            c = clip_ring(ch, box)
            if len(c) >= 4:
                islands.append(c)
        else:
            opens += [p for p in clip_line(ch, box) if len(p) >= 2]

    # perimeter position of a point on the box edge, going clockwise on screen (x east, z south): top, right, bottom, left
    W, H = x1 - x0, z1 - z0

    def pos(p):
        x, z = p
        d = [abs(z - z0), abs(x - x1), abs(z - z1), abs(x - x0)]
        side = d.index(min(d))
        return [x - x0, W + z - z0, W + H + x1 - x, 2 * W + H + z1 - z][side]

    def corner_walk(a, b):
        """Box corners passed going clockwise on screen from perimeter position a to b."""
        corners = [(W, (x1, z0)), (W + H, (x1, z1)), (2 * W + H, (x0, z1)), (2 * W + 2 * H, (x0, z0))]
        total = 2 * (W + H)
        out, d = [], (b - a) % total
        for c, xy in sorted(corners, key=lambda c: (c[0] - a) % total):
            if 0 < (c - a) % total < d:
                out.append(xy)
        return out

    polys, used = [], set()
    for i in range(len(opens)):
        if i in used:
            continue
        ring, cur = [], i
        for _ in range(len(opens) + 1):
            used.add(cur)
            ring += opens[cur]
            exit_pos = pos(opens[cur][-1])
            nxt = min((j for j in range(len(opens)) if j not in used or j == i),
                      key=lambda j: (pos(opens[j][0]) - exit_pos) % (2 * (W + H)))
            ring += corner_walk(exit_pos, pos(opens[nxt][0]))
            if nxt == i:
                break
            cur = nxt
        polys.append(ring + ring[:1])
    if not opens and islands:   # the whole box is sea with islands in it (rare); a box without coast in it is land
        polys.append([(x0, z0), (x1, z0), (x1, z1), (x0, z1), (x0, z0)])
    rings = [f for f in (flat(r, lv["tol"]) for r in polys + islands) if len(f) >= 8]
    return [rings] if rings else []


def trees(areas, spots, seed):
    """Forest trees around the places: a jittered grid, every point in a forest, PARK_TREES of those in a park.
    Deterministic (seeded by the area). Flat [x, z, ...]."""
    rnd = random.Random(seed)
    polys = [(1.0, rings, _bounds(rings)) for rings in areas["wood"]] + [(PARK_TREES, rings, _bounds(rings)) for rings in areas["park"]]
    out, seen = [], set()
    for ax, az in spots:
        box = (ax - TREES_R, az - TREES_R, ax + TREES_R, az + TREES_R)
        near = [p for p in polys if p[2][0] < box[2] and p[2][2] > box[0] and p[2][1] < box[3] and p[2][3] > box[1]]
        if not near:
            continue
        for gx in range(int(box[0] // TREE_STEP_M), int(box[2] // TREE_STEP_M) + 1):
            for gz in range(int(box[1] // TREE_STEP_M), int(box[3] // TREE_STEP_M) + 1):
                if (gx, gz) in seen:
                    continue
                seen.add((gx, gz))
                x, z = (gx + rnd.random()) * TREE_STEP_M, (gz + rnd.random()) * TREE_STEP_M
                keep = rnd.random()
                for share, rings, b in near:
                    if b[0] <= x <= b[2] and b[1] <= z <= b[3] and keep < share and _in_rings(x, z, rings):
                        out += [round(x), round(z)]
                        break
    if len(out) > 2 * MAX_TREES:
        idx = sorted(rnd.sample(range(len(out) // 2), MAX_TREES))
        out = [v for i in idx for v in (out[2 * i], out[2 * i + 1])]
    return out


# ------------------------------------------------------------------ the step
def current(out, places, photos=(), gaps=()):
    """(key, map.json is up to date) without any request (the estimate)."""
    if not anchors(places):   # no place, nothing to show on a map
        return None, True
    pts = area_points(places, photos, gaps)
    bbox = area(pts)
    key = map_key(bbox, places, outer_area(bbox, places, gaps))
    f = pathlib.Path(out) / "map.json"
    try:
        meta = json.loads(f.read_text())["meta"]
        return key, meta["key"] == key and not meta.get("partial") and meta.get("outer", True)
    except (OSError, ValueError, KeyError):
        return key, False


def build_map(places, out, photos=(), gaps=()):
    """Write <out>/map.json for these places (from photos.group_places or day.json: id, centre), the routes between them
    (route.plan_day) and the day's photos (the ones taken on the way, with gps). Returns map.json's meta:
    {key, level, side_km, requests, cached, bytes}; requests = Overpass requests made now (0: all from the cache).
    None when no place has GPS."""
    out = pathlib.Path(out)
    if not anchors(places):   # no place, nothing to show on a map (the player then shows plain ground)
        return None
    pts = area_points(places, photos, gaps)
    bbox = area(pts)
    outer = outer_area(bbox, places, gaps)
    key = map_key(bbox, places, outer)
    f = out / "map.json"
    if f.exists():
        try:
            meta = json.loads(f.read_text())["meta"]
            if meta["key"] == key and not meta.get("partial") and meta.get("outer", True):
                return {**meta, "requests": 0, "cached": True, "bytes": f.stat().st_size}
        except (ValueError, KeyError):
            pass
    level = level_of(bbox)
    cache = out / "map"
    base_q = base_query(bbox, level)
    base, requests = overpass(base_q, cache)
    used, elements, seen, missing = {base_q}, [], set(), []
    for pid, lat, lng in anchors(places):   # a place whose detail fails: the map without it, tried again next build
        q = detail_query(lat, lng)
        try:
            d, n = overpass(q, cache)
        except Exception as e:
            print(f"  no detail for {pid}: {str(e)[:160]}")
            requests += getattr(e, "requests", 0)
            missing.append(pid)
            continue
        requests += n
        used.add(q)
        for el in d.get("elements", []):
            if el["id"] not in seen:
                seen.add(el["id"])
                elements.append(el)
    m = make_map(bbox, places, base, {"elements": elements}, pts)
    outer_q = outer_query(outer)   # the outer ring: without it the map just ends at the core area (asked again next build)
    try:
        od, n = overpass(outer_q, cache)
        requests += n
        used.add(outer_q)
        m["outer"] = make_outer(bbox, outer, od)
    except Exception as e:
        print(f"  no outer ring: {str(e)[:160]}")
        requests += getattr(e, "requests", 0)
    s, w, n, e = bbox
    side_km = round(max((e - w) * M_PER_DEG * math.cos(math.radians((s + n) / 2)), (n - s) * M_PER_DEG) / 1000, 1)
    os_, ow, on, oe = outer
    outer_km = round(max((oe - ow) * M_PER_DEG * math.cos(math.radians((os_ + on) / 2)), (on - os_) * M_PER_DEG) / 1000, 1)
    m["meta"] = {"version": VERSION, "key": key, "bbox": list(bbox), "level": level, "side_km": side_km,
                 "outer_bbox": list(outer), "outer_km": outer_km, "outer": "outer" in m,
                 "osm_base": (base.get("osm3s") or {}).get("timestamp_osm_base"), "partial": missing}
    f.write_text(json.dumps(m, separators=(",", ":"), ensure_ascii=False))
    if not missing and "outer" in m:   # raw answers for an area or places the day no longer has
        keep = {f"{key_of(q)}.json.gz" for q in used}
        for g in cache.glob("*.json.gz"):
            if g.name not in keep:
                g.unlink()
    return {**m["meta"], "requests": requests, "cached": False, "bytes": f.stat().st_size}


def summary(info):
    """One line for the build screen and the CLI."""
    size = f"{info['bytes'] / 1e6:.1f} MB"
    return (f"{info['side_km']} km across ({info.get('outer_km', '?')} km with the outer ring) · {size}"
            + (" · cached" if info["cached"] else f" · {info['requests']} map requests")
            + (f" · no detail around {len(info['partial'])} places yet" if info.get("partial") else "")
            + ("" if info.get("outer", True) else " · no outer ring yet"))


def run(day):
    """The map of a day that has out/day.json (and out/route.json): the CLI's map command. Returns the meta."""
    out = pathlib.Path(day) / "out"
    d = json.loads((out / "day.json").read_text())
    rf = out / "route.json"
    gaps = list(json.loads(rf.read_text()).values()) if rf.exists() else []
    info = build_map(d["places"], out, d.get("photos", []), gaps)
    if info is None:
        print("No place with GPS, so no map.")
        return None
    print(f"{out / 'map.json'}: {summary(info)} (level {info['level']})")
    return info
