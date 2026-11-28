"""Step 0c: the route between one place and the next, for the map of the day. No AI and no cost.

The photos say where the group was, not how they got around (on foot, by bike, car or train), and we don't ask.
So every gap between two places gets a plausible path along real streets from OSRM (routing.openstreetmap.de) for the
map to follow, without claiming how they travelled. Places under WALK_KM apart, and gaps with photos taken
on the way, use the foot profile (footpaths, parks, no one-way detours), the rest the car profile; the app shows both the same way. The route spans
the whole gap, from the last photo at one place to the first photo at the next, and passes through the photos taken on
the way (photo['on_the_way'], e.g. along a hike; at most MAX_VIA of them, spread evenly). If the service is down: a
straight line through the same points.

Free and fair use; results are cached in <day>/out/route.json, keyed by the two places.

    .venv/bin/python backend/cli.py route testdata/berlin-day
"""
import datetime as dt
import json
import math
import pathlib
import time
import urllib.request

UA = {"User-Agent": "photo-day-pipeline/0.1 (hackathon prototype)"}
WALK_KM = 2.5          # closer than this (as the crow flies): footpaths instead of roads
MAX_VIA = 8            # photos on the way the route passes through, at most
SIMPLIFY_M = 4         # drop route points that are this close to the simplified line
_last = [0.0]


def _get(url):
    wait = 1.05 - (time.time() - _last[0])
    if wait > 0:
        time.sleep(wait)
    _last[0] = time.time()
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=40) as r:
        return json.load(r)


def metres(a, b):
    return math.hypot((b[0] - a[0]) * 111320, (b[1] - a[1]) * 111320 * math.cos(math.radians(a[0])))


def dp_keep(xy, tol):
    """Douglas-Peucker on (x, y) points in metres: the indices to keep, in order."""
    if len(xy) < 3:
        return list(range(len(xy)))

    def dist(p, a, b):
        dx, dy = b[0] - a[0], b[1] - a[1]
        n = dx * dx + dy * dy
        t = 0 if n == 0 else max(0, min(1, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / n))
        return math.hypot(p[0] - a[0] - t * dx, p[1] - a[1] - t * dy)

    keep, stack = {0, len(xy) - 1}, [(0, len(xy) - 1)]
    while stack:
        i, j = stack.pop()
        far, fi = 0, None
        for m in range(i + 1, j):
            d = dist(xy[m], xy[i], xy[j])
            if d > far:
                far, fi = d, m
        if fi is not None and far > tol:
            keep.add(fi); stack += [(i, fi), (fi, j)]
    return sorted(keep)


def simplify(pts, tol=SIMPLIFY_M):
    """Douglas-Peucker on [lat, lng] points, tolerance in metres."""
    if len(pts) < 3:
        return pts
    k = math.cos(math.radians(pts[0][0]))
    xy = [(p[1] * 111320 * k, p[0] * 111320) for p in pts]
    return [[round(pts[m][0], 6), round(pts[m][1], 6)] for m in dp_keep(xy, tol)]


def street_route(points, profile):
    """[[lat, lng]] along the streets through points ([lat, lng], start to end), and its length in metres; None if the
    service fails. profile: "foot" or "car"."""
    try:
        coords = ";".join(f"{p[1]},{p[0]}" for p in points)
        r = _get(f"https://routing.openstreetmap.de/routed-{profile}/route/v1/driving/{coords}"
                 "?overview=full&geometries=geojson")["routes"][0]
        return simplify([[c[1], c[0]] for c in r["geometry"]["coordinates"]]), round(r["distance"])
    except Exception as e:
        print("  route failed:", str(e)[:200])
        return None


def iso(v):
    """Times come as datetimes (run_day.py) or ISO strings (day.json); the same either way."""
    return v if isinstance(v, str) else v.isoformat()


def via_points(photos, a, b):
    """GPS of the photos taken on the way from place a to place b, in time order, at most MAX_VIA spread evenly."""
    way = sorted((p for p in photos if p.get("gps") and p.get("on_the_way") == [a["id"], b["id"]]), key=lambda p: iso(p["time"]))
    if len(way) > MAX_VIA:
        way = [way[round(i * (len(way) - 1) / (MAX_VIA - 1))] for i in range(MAX_VIA)]
    return [list(p["gps"]) for p in way]


def plan_gap(a, b, via=()):
    """a, b: places from day.json; via: [lat, lng] to pass through. {from, to, how, crow_m, m, depart, arrive, pts}."""
    pa, pb = a["centre"], b["centre"]
    points = [list(pa), *via, list(pb)]
    # footpaths for short hops, and whenever photos were taken on the way (a hike: roads would zigzag between them)
    profile = "foot" if via or metres(pa, pb) < WALK_KM * 1000 else "car"
    r = street_route(points, profile)
    straight = round(sum(metres(points[k - 1], points[k]) for k in range(1, len(points))))
    pts, m, how = (r[0], r[1], "streets") if r else (points, straight, "straight")
    return {"from": a["id"], "to": b["id"], "how": how, "profile": profile, "via": len(via), "crow_m": round(metres(pa, pb)), "m": m,
            "depart": dt.datetime.fromisoformat(iso(a["to"])).strftime("%H:%M"),
            "arrive": dt.datetime.fromisoformat(iso(b["from"])).strftime("%H:%M"), "pts": pts}


def plan_day(places, cache_file, redo=False, photos=()):
    """One entry per gap between consecutive places, cached by the two places' ids, centres and times and the points
    on the way. photos: the day's photos (with gps and on_the_way), for routes through the photos taken on the way."""
    cache = json.loads(cache_file.read_text()) if cache_file.exists() and not redo else {}
    keep, out = {}, []
    for a, b in zip(places, places[1:]):
        via = via_points(photos, a, b)
        key = (f"v2:{a['id']}@{a['centre'][0]:.5f},{a['centre'][1]:.5f},{iso(a['to'])}>{b['id']}@{b['centre'][0]:.5f},{b['centre'][1]:.5f},{iso(b['from'])}"
               + ("|via:" + ";".join(f"{p[0]:.5f},{p[1]:.5f}" for p in via) if via else ""))
        if key not in cache or cache[key]["how"] == "straight":
            print(f"route {a['id']} -> {b['id']}")
            cache[key] = plan_gap(a, b, via)
        keep[key] = cache[key]
        out.append(cache[key])
    cache_file.write_text(json.dumps(keep, indent=1, ensure_ascii=False))
    return out


def run(day, redo=False):
    """The routes of a day that has out/day.json (the CLI's route command): prints each gap. Returns the gaps."""
    out = pathlib.Path(day) / "out"
    d = json.loads((out / "day.json").read_text())
    gaps = plan_day(d["places"], out / "route.json", redo, d["photos"])
    for g in gaps:
        print(f"{g['from']} -> {g['to']}: {g['how']} ({g['profile']}), {g['depart']}-{g['arrive']}, {g['m']} m, via {g.get('via', 0)} photos "
              f"({g['crow_m']} m as the crow flies), {len(g['pts'])} points")
    return gaps
