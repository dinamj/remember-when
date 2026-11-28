"""Step 0d: the map of the day from OpenStreetMap, for the player's map level. No AI and no cost.

The player paints the ground from this file: areas (forest, parks, water, grass, built-up land, cemeteries), roads by
class, rail and suburban/subway lines, stations, and around each place sharper detail (small streets, footpaths,
buildings with heights) plus forest trees. Same format as frontend/public/berlin-map.json, the hand-made Berlin map it
replaces: metres from `origin` ([lng, lat], the area's centre), x east, z south.

Area: the bounding box of the places, the routes between them and the photos taken on the way, plus MARGIN (at least
MIN_MARGIN_M), no flatter than MIN_ASPECT, at most MAX_SIDE_M a side. Larger areas get less detail (LEVELS), so the
file stays a few MB.

Data: the Overpass API (overpass-api.de), free with fair use: one POST query for the base map (by bounding box) and
one per place for its detail (around its centre), one at a time, each with one retry. Cached in <day>/out/:
- out/map/<query key>.json.gz: the raw answer, keyed by the query text (so by the area, or by the place's centre).
  Answers the current map doesn't use are deleted after a complete build.
- out/map.json: the result, with meta.key = the area, the places (ids and centres) and VERSION. A build whose
  map.json has the current key makes no request and writes nothing; a changed VERSION rebuilds from the raw answers.
If the base query fails, the build goes on without a map (the player then shows plain ground). If a place's detail
fails, the map is written without it (meta.partial lists those places) and the next build asks again for just those.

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

VERSION = 4           # bump when the processing changes: map.json is rebuilt from the cached raw answers
ENDPOINT = "https://overpass-api.de/api/interpreter"
UA = {"User-Agent": "photo-day-pipeline/0.1 (hackathon prototype)"}
TIMEOUT_S = 180       # the query's own timeout on the server; the client gives up 60 s after it
RETRY_WAIT_S = 30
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
_last = [0.0]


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


def map_key(bbox, places):
    """What map.json is made from: the area, the places (ids and centres) and VERSION."""
    return key_of({"v": VERSION, "bbox": bbox, "places": [[pl["id"], round(pl["centre"][0], 5), round(pl["centre"][1], 5)]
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


def detail_query(lat, lng):
    """Buildings, small streets and paths around one place (one query per place: lighter, and a new place fetches only
    its own)."""
    return (f"[out:json][timeout:{TIMEOUT_S}][maxsize:536870912];\n(\n"
            f'way["building"](around:{DETAIL_BLD_M},{lat:.5f},{lng:.5f});\n'
            f'way["highway"~"^({MINOR}|{PATHS})$"]["footway"!~"^(sidewalk|crossing)$"]["area"!="yes"]'
            f"(around:{DETAIL_LINES_M},{lat:.5f},{lng:.5f});\n);\nout geom qt;")


def _post(query):
    wait = 1.05 - (time.time() - _last[0])
    if wait > 0:
        time.sleep(wait)
    _last[0] = time.time()
    req = urllib.request.Request(ENDPOINT, data=urllib.parse.urlencode({"data": query}).encode(), headers=UA)
    deadline = time.time() + TIMEOUT_S + 60   # the whole answer, not just each read: a stuck server can't hold a build
    with urllib.request.urlopen(req, timeout=TIMEOUT_S + 20) as r:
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


def _post_within(query, seconds):
    """_post with a hard time limit: a connection that hangs anywhere (handshake, headers, a trickling body) can't hold
    up the build. The stuck thread is left behind (daemon) and ends with its socket."""
    box = {}

    def work():
        try:
            box["data"] = _post(query)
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


def overpass(query, cache_dir):
    """The answer to an Overpass query: from cache_dir (keyed by the query text) or one request, with one retry.
    Returns (data, requests made)."""
    f = cache_dir / f"{key_of(query)}.json.gz"
    if f.exists():
        return json.loads(gzip.decompress(f.read_bytes())), 0
    tries = 0
    for attempt in range(2):
        tries += 1
        try:
            data = _post_within(query, TIMEOUT_S + 90)
            break
        except Exception as e:
            if attempt:
                e.requests = tries   # for the caller's count
                raise
            print(f"  overpass failed ({str(e)[:160]}), retrying in {RETRY_WAIT_S} s")
            time.sleep(RETRY_WAIT_S)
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
    key = map_key(area(pts), places)
    f = pathlib.Path(out) / "map.json"
    try:
        meta = json.loads(f.read_text())["meta"]
        return key, meta["key"] == key and not meta.get("partial")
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
    key = map_key(bbox, places)
    f = out / "map.json"
    if f.exists():
        try:
            meta = json.loads(f.read_text())["meta"]
            if meta["key"] == key and not meta.get("partial"):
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
    s, w, n, e = bbox
    side_km = round(max((e - w) * M_PER_DEG * math.cos(math.radians((s + n) / 2)), (n - s) * M_PER_DEG) / 1000, 1)
    m["meta"] = {"version": VERSION, "key": key, "bbox": list(bbox), "level": level, "side_km": side_km,
                 "osm_base": (base.get("osm3s") or {}).get("timestamp_osm_base"), "partial": missing}
    f.write_text(json.dumps(m, separators=(",", ":"), ensure_ascii=False))
    if not missing:   # raw answers for an area or places the day no longer has
        keep = {f"{key_of(q)}.json.gz" for q in used}
        for g in cache.glob("*.json.gz"):
            if g.name not in keep:
                g.unlink()
    return {**m["meta"], "requests": requests, "cached": False, "bytes": f.stat().st_size}


def summary(info):
    """One line for the build screen and the CLI."""
    size = f"{info['bytes'] / 1e6:.1f} MB"
    return (f"{info['side_km']} km across · {size}" + (" · cached" if info["cached"] else f" · {info['requests']} map requests")
            + (f" · no detail around {len(info['partial'])} places yet" if info.get("partial") else ""))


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
