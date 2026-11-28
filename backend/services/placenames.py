"""Step 0b: name candidates for each place from OpenStreetMap, looked up at the centre of the place's photo GPS.

No AI here. The venue call (step 4) later sees the candidates next to the photos and picks the one they show, or none.

Sources (both free, OSM data, fair use: one request per second, cached per place in <day>/out/places-osm.json):
- Photon (photon.komoot.io) reverse: the nearest named features (shops, cafés, universities, offices, streets).
- Nominatim (nominatim.openstreetmap.org) reverse: the nearest point of interest (layer=poi) and the area
  (neighbourhood, district, city). Plain zoom-18 lookups return post boxes, so the poi layer is needed.
Tried and dropped: Overpass API (timeouts and 502s).
"""
import json
import math
import time
import urllib.parse
import urllib.request

UA = {"User-Agent": "photo-day-pipeline/0.1 (hackathon prototype)"}
SKIP_KEYS = {"place", "building", "highway", "boundary", "landuse"}   # houses, streets, areas: not a place's name
_last = [0.0]


def _get(url):
    wait = 1.05 - (time.time() - _last[0])
    if wait > 0:
        time.sleep(wait)
    _last[0] = time.time()
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=30) as r:
        return json.load(r)


def _dist(lat, lon, lat2, lon2):
    return round(math.hypot((lat2 - lat) * 111320, (lon2 - lon) * 111320 * math.cos(math.radians(lat))))


def lookup(lat, lon, radius_km=0.15):
    """{candidates: [{name, kind, dist_m, source}], street, area}. Candidates nearest first, without duplicates."""
    cands, street = [], None
    try:
        q = urllib.parse.urlencode({"lat": lat, "lon": lon, "limit": 12, "radius": radius_km})
        for f in _get(f"https://photon.komoot.io/reverse?{q}")["features"]:
            pr, (flon, flat) = f["properties"], f["geometry"]["coordinates"]
            if pr.get("osm_key") == "highway" and pr.get("name") and not street:
                street = pr["name"]
            if pr.get("name") and pr.get("osm_key") not in SKIP_KEYS:
                cands.append({"name": pr["name"], "kind": f"{pr['osm_key']}={pr['osm_value']}",
                              "dist_m": _dist(lat, lon, flat, flon), "source": "photon"})
    except Exception as e:
        print("photon failed:", str(e)[:200])
    area = None
    try:
        q = urllib.parse.urlencode({"format": "jsonv2", "lat": lat, "lon": lon, "zoom": 18, "layer": "poi"})
        n = _get(f"https://nominatim.openstreetmap.org/reverse?{q}")
        if n.get("name") and n.get("category") not in SKIP_KEYS and n.get("type") != "post_box":
            cands.append({"name": n["name"], "kind": f"{n['category']}={n['type']}",
                          "dist_m": _dist(lat, lon, float(n["lat"]), float(n["lon"])), "source": "nominatim"})
        q = urllib.parse.urlencode({"format": "jsonv2", "lat": lat, "lon": lon, "zoom": 14, "addressdetails": 1})
        a = _get(f"https://nominatim.openstreetmap.org/reverse?{q}").get("address", {})
        local = a.get("suburb") or a.get("city_district") or a.get("borough") or a.get("village")
        city = a.get("city") or a.get("town") or a.get("municipality")
        area = ", ".join(x for x in (local, city) if x) or None
    except Exception as e:
        print("nominatim failed:", str(e)[:200])
    seen, out = set(), []
    for c in sorted(cands, key=lambda c: c["dist_m"]):
        if c["name"].lower() not in seen:
            seen.add(c["name"].lower()); out.append(c)
    return {"candidates": out[:10], "street": street, "area": area}


def centre_key(place):
    return f"{place['centre'][0]:.5f},{place['centre'][1]:.5f}"


def cached(places, cache_file):
    """{place id: lookup result} for the places already in the cache file; no lookups (for the estimate)."""
    cache = json.loads(cache_file.read_text()) if cache_file.exists() else {}
    return {pl["id"]: cache[centre_key(pl)] for pl in places if pl.get("centre") and centre_key(pl) in cache}


def name_places(places, cache_file):
    """places: from photos.group_places (with 'centre'). Returns {place id: lookup result}, cached by centre."""
    cache = json.loads(cache_file.read_text()) if cache_file.exists() else {}
    out = {}
    for pl in places:
        if not pl.get("centre"):
            continue
        key = centre_key(pl)
        if key not in cache:
            cache[key] = lookup(*pl["centre"])
            cache_file.write_text(json.dumps(cache, indent=1, ensure_ascii=False))
        out[pl["id"]] = cache[key]
    return out
