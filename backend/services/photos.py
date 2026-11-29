"""Step 0: read the photos' EXIF (time, GPS, phone) and group them into places.

A day folder holds one subfolder per uploader: <day>/photos/<person>/*.jpg.
Standard library only (shrink.py writes EXIF back with exif_segment / write_exif after shrinking an upload).
"""
import datetime as dt
import math
import pathlib
import struct

from .keys import file_key


# ------------------------------------------------------------------ EXIF
def read_exif(path):
    """Return {make, model, time (aware datetime or None), gps (lat, lon) or None} from a JPEG's EXIF."""
    return exif_of(pathlib.Path(path).read_bytes())


def exif_of(b):
    """read_exif for the bytes of a JPEG."""
    out = {"make": None, "model": None, "time": None, "gps": None}
    t = _tiff(b)
    if t is not None:
        _parse_tiff(t, out)
    return out


def _tiff(b):
    """The TIFF block of a JPEG's EXIF segment (APP1), or None."""
    if b[:2] != b"\xff\xd8":
        return None
    i = 2
    while i + 4 <= len(b) and b[i] == 0xFF:
        marker, size = b[i + 1], struct.unpack(">H", b[i + 2:i + 4])[0]
        if marker == 0xE1 and b[i + 4:i + 10] == b"Exif\0\0":
            return b[i + 10:i + 2 + size]
        if marker == 0xDA:   # start of scan: no more metadata
            return None
        i += 2 + size
    return None


def orientation_of(b):
    """The EXIF Orientation of a JPEG (1-8; 1 = upright, also when there is none)."""
    t = _tiff(b)
    if t is None or len(t) < 8 or t[:2] not in (b"II", b"MM"):
        return 1
    e = "<" if t[:2] == b"II" else ">"
    try:
        off = struct.unpack(e + "I", t[4:8])[0]
        for k in range(struct.unpack(e + "H", t[off:off + 2])[0]):
            p = off + 2 + 12 * k
            if struct.unpack(e + "H", t[p:p + 2])[0] == 0x0112:
                v = struct.unpack(e + "H", t[p + 8:p + 10])[0]
                return v if 1 <= v <= 8 else 1
    except struct.error:
        pass
    return 1


def _parse_tiff(t, out):
    e = "<" if t[:2] == b"II" else ">"
    u16 = lambda o: struct.unpack(e + "H", t[o:o + 2])[0]
    u32 = lambda o: struct.unpack(e + "I", t[o:o + 4])[0]

    def entries(off):
        res = {}
        for k in range(u16(off)):
            p = off + 2 + 12 * k
            tag, typ, cnt = u16(p), u16(p + 2), u32(p + 4)
            size = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 7: 1, 9: 4, 10: 8}.get(typ, 1) * cnt
            data = t[p + 8:p + 8 + size] if size <= 4 else t[u32(p + 8):u32(p + 8) + size]
            if typ == 2:
                res[tag] = data.rstrip(b"\0").decode(errors="replace")
            elif typ == 3:
                res[tag] = struct.unpack(e + "H", data[:2])[0]
            elif typ == 4:
                res[tag] = struct.unpack(e + "I", data[:4])[0]
            elif typ == 5:
                res[tag] = [struct.unpack(e + "II", data[j:j + 8]) for j in range(0, size, 8)]
            else:
                res[tag] = data
        return res

    ifd0 = entries(u32(4))
    out["make"], out["model"] = ifd0.get(0x010F), ifd0.get(0x0110)
    exif = entries(ifd0[0x8769]) if 0x8769 in ifd0 else {}
    stamp = exif.get(0x9003) or ifd0.get(0x0132)
    if stamp:
        t0 = dt.datetime.strptime(stamp, "%Y:%m:%d %H:%M:%S")
        off = exif.get(0x9011)
        if off:
            sign = 1 if off[0] == "+" else -1
            h, m = off[1:].split(":")
            t0 = t0.replace(tzinfo=dt.timezone(sign * dt.timedelta(hours=int(h), minutes=int(m))))
        out["time"] = t0
    if 0x8825 in ifd0:
        g = entries(ifd0[0x8825])
        if 2 in g and 4 in g:
            deg = lambda r: sum(n / d / 60 ** k for k, (n, d) in enumerate(r) if d)
            lat, lon = deg(g[2]), deg(g[4])
            out["gps"] = (lat if g.get(1, "N") == "N" else -lat, lon if g.get(3, "E") == "E" else -lon)


def _rational(x, den=1):
    return struct.pack("<II", int(round(x * den)), den)


def _dms(v):
    v = abs(v); d = int(v); m = int((v - d) * 60); s = (v - d - m / 60) * 3600
    return _rational(d) + _rational(m) + _rational(s, 1000)


def exif_segment(make, model, dt, offset, gps, orientation=None):
    """A minimal little-endian EXIF APP1 segment with what read_exif reads: Make, Model, DateTime, DateTimeOriginal,
    OffsetTimeOriginal, GPS. dt is "YYYY:MM:DD HH:MM:SS", offset "+02:00". Any of them may be None (left out); with
    nothing to write it returns b"". Orientation only when given (uploads are stored upright, without one)."""
    def ifd(entries, base):
        # entries: list of (tag, type, count, raw bytes); returns ifd bytes + data area, offsets relative to TIFF start
        entries = sorted(entries)
        n = len(entries); data_off = base + 2 + n * 12 + 4
        head, data = struct.pack("<H", n), b""
        for tag, typ, count, raw in entries:
            if len(raw) <= 4:
                head += struct.pack("<HHI", tag, typ, count) + raw.ljust(4, b"\0")
            else:
                head += struct.pack("<HHII", tag, typ, count, data_off + len(data)); data += raw
                if len(data) % 2: data += b"\0"
        return head + b"\0\0\0\0" + data
    asc = lambda s: (2, len(s) + 1, s.encode() + b"\0")
    if not (make or model or dt or gps or orientation):
        return b""
    # sizes are computed in two passes: first with placeholder pointers
    def build(exif_ptr, gps_ptr):
        e0 = [(0x010F, *asc(make))] if make else []
        if model: e0.append((0x0110, *asc(model)))
        if orientation: e0.append((0x0112, 3, 1, struct.pack("<H", orientation)))
        if dt: e0 += [(0x0132, *asc(dt)), (0x8769, 4, 1, struct.pack("<I", exif_ptr))]
        if gps: e0.append((0x8825, 4, 1, struct.pack("<I", gps_ptr)))
        return e0
    ifd0 = ifd(build(0, 0), 8)
    exif_off = 8 + len(ifd0)
    exif = ifd([(0x9003, *asc(dt))] + ([(0x9011, *asc(offset))] if offset else []), exif_off) if dt else b""
    gps_off = exif_off + len(exif)
    ifd0 = ifd(build(exif_off, gps_off), 8)
    body = ifd0 + exif
    if gps:
        lat, lon = gps
        body += ifd([(0x0000, 1, 4, bytes([2, 3, 0, 0])), (0x0001, *asc("N" if lat >= 0 else "S")), (0x0002, 5, 3, _dms(lat)),
                     (0x0003, *asc("E" if lon >= 0 else "W")), (0x0004, 5, 3, _dms(lon))], gps_off)
    tiff = b"II*\0" + struct.pack("<I", 8) + body
    payload = b"Exif\0\0" + tiff
    return b"\xff\xe1" + struct.pack(">H", len(payload) + 2) + payload


def write_exif(jpeg, seg, keep=()):
    """The JPEG with its APPn segments (JFIF, EXIF, ...) replaced by seg, then the given extra segments (raw bytes)."""
    assert jpeg[:2] == b"\xff\xd8", "not a JPEG"
    i, out = 2, b"\xff\xd8" + seg + b"".join(keep)
    while i < len(jpeg) and jpeg[i] == 0xFF and jpeg[i + 1] in range(0xE0, 0xF0):   # drop existing APPn (JFIF, EXIF)
        i += 2 + struct.unpack(">H", jpeg[i + 2:i + 4])[0]
    return out + jpeg[i:]


def icc_segments(b):
    """A JPEG's colour profile segments (APP2 "ICC_PROFILE"), as raw bytes, so a re-encoded copy keeps its colours."""
    segs, i = [], 2
    while b[:2] == b"\xff\xd8" and i + 4 <= len(b) and b[i] == 0xFF and b[i + 1] != 0xDA:
        size = struct.unpack(">H", b[i + 2:i + 4])[0]
        if b[i + 1] == 0xE2 and b[i + 4:i + 16] == b"ICC_PROFILE\0":
            segs.append(b[i:i + 2 + size])
        i += 2 + size
    return segs


def load_day(day_dir):
    """All photos of a day with uploader, EXIF and key (a hash of the file, for the caches), sorted by time."""
    day_dir = pathlib.Path(day_dir)
    photos = []
    for f in sorted((day_dir / "photos").glob("*/*")):
        if f.suffix.lower() not in (".jpg", ".jpeg"):
            continue
        ex = read_exif(f)
        photos.append({"file": f.relative_to(day_dir).as_posix(), "uploader": f.parent.name, "key": file_key(f), **ex})
    photos.sort(key=lambda p: (p["time"] is None, p["time"] or dt.datetime.max.replace(tzinfo=dt.timezone.utc)))
    return photos


# ------------------------------------------------------------------ places
def metres(a, b):
    dy = (a[0] - b[0]) * 111_320
    dx = (a[1] - b[1]) * 111_320 * math.cos(math.radians((a[0] + b[0]) / 2))
    return math.hypot(dx, dy)


# Place rules. A day should replay as a few real stops, not a station every 200 m along a hike.
RADIUS_M = 200          # a photo further than this from the current stop's centre starts a new visit
MIN_STAY_MIN = 15       # a visit counts as a place if the group stayed at least this long ...
MIN_PHOTOS = 5          # ... or took at least this many photos there; shorter visits are "on the way"
MIN_PHOTOS_LOW = 2      # on days with few photos the minimum drops: one per PHOTOS_PER_MIN photos of the day, at least this
PHOTOS_PER_MIN = 8      # (an 18-photo day in New York had 1-3 photos per stop and gave only 1 place)
MAX_PLACES = 5          # at most this many places per day; beyond that the smallest become "on the way"


def _stay_min(v):
    return (v["photos"][-1]["time"] - v["photos"][0]["time"]).total_seconds() / 60


def _merge_same_spot(visits, radius_m):
    """Consecutive visits at the same spot (once a short stop between them is gone) become one."""
    out = []
    for v in visits:
        if out and metres(out[-1]["centre"], v["centre"]) <= radius_m:
            out[-1]["photos"] += v["photos"]
            n = len(out[-1]["photos"])
            out[-1]["centre"] = tuple(sum(q["gps"][k] for q in out[-1]["photos"]) / n for k in range(2))
        else:
            out.append(v)
    return out


def min_photos_for(n_photos):
    """Photos a short visit needs to count as a place: MIN_PHOTOS, lower on days with few photos."""
    return max(MIN_PHOTOS_LOW, min(MIN_PHOTOS, n_photos // PHOTOS_PER_MIN))


def group_places(photos, radius_m=RADIUS_M, attach_window_min=90, min_stay_min=MIN_STAY_MIN, min_photos=None,
                 max_places=MAX_PLACES):
    """Group the time-sorted photos into the day's places. Deterministic, no AI.

    1. Visits: a new visit starts when a photo is more than radius_m from the current visit's centre.
    2. A visit is a place if the group stayed min_stay_min or took min_photos there. The other photos are "on the
       way": photo['place'] = None, photo['on_the_way'] = [place before, place after] (None at either end of the day).
    3. Consecutive places at the same spot merge; then, while there are more than max_places, the smallest place
       (fewest photos, then shortest stay) becomes "on the way" too.
    4. Coming back to an earlier spot later is a new place (the map shows the trip there and back), with
       place['site'] = the earlier place's id, so the app can reuse its 3D scene. Otherwise site = its own id.
    Photos without GPS join the photo nearest in time, preferring the same uploader within attach_window_min.
    Returns the places, in time order, with ids place1, place2, ..."""
    if min_photos is None:
        min_photos = min_photos_for(len(photos))
    visits = []
    for p in (q for q in photos if q["gps"] and q["time"]):
        cur = visits[-1] if visits else None
        if cur is None or metres(cur["centre"], p["gps"]) > radius_m:
            cur = {"photos": [], "centre": p["gps"]}
            visits.append(cur)
        cur["photos"].append(p)
        n = len(cur["photos"])
        cur["centre"] = tuple(sum(q["gps"][k] for q in cur["photos"]) / n for k in range(2))
    for v in visits:
        v["keep"] = _stay_min(v) >= min_stay_min or len(v["photos"]) >= min_photos
    places = _merge_same_spot([v for v in visits if v["keep"]], radius_m)
    while len(places) > max_places:
        places.remove(min(places, key=lambda v: (len(v["photos"]), _stay_min(v))))
        places = _merge_same_spot(places, radius_m)
    for i, pl in enumerate(places):
        pl["id"] = f"place{i + 1}"
        for p in pl["photos"]:
            p["place"], p["on_the_way"] = pl["id"], None
        same = next((q for q in places[:i] if metres(q["centre"], pl["centre"]) <= radius_m), None)
        pl["site"] = same["site"] if same else pl["id"]
    # everything else with GPS was taken on the way between two places
    for p in photos:
        if p["gps"] and p["time"] and not p.get("place"):
            before = [pl for pl in places if pl["photos"][0]["time"] <= p["time"]]
            after = [pl for pl in places if pl["photos"][0]["time"] > p["time"]]
            p["place"], p["on_the_way"] = None, [before[-1]["id"] if before else None, after[0]["id"] if after else None]
    with_gps = [q for q in photos if q["gps"] and q["time"]]
    for p in photos:
        if (p["gps"] and p["time"]) or not p["time"] or not with_gps:
            continue
        def gap(q):
            return abs((q["time"] - p["time"]).total_seconds())
        same = [q for q in with_gps if q["uploader"] == p["uploader"] and gap(q) <= attach_window_min * 60]
        best = min(same or with_gps, key=gap)
        p["place"], p["on_the_way"], p["place_by"] = best["place"], best["on_the_way"], "time"
        if best["place"]:
            next(pl for pl in places if pl["id"] == best["place"])["photos"].append(p)
    out = []
    for pl in places:
        ts = [q["time"] for q in pl["photos"]]
        out.append({"id": pl["id"], "site": pl["site"], "centre": pl["centre"], "from": min(ts), "to": max(ts), "count": len(ts),
                    "photos": [q["file"] for q in sorted(pl["photos"], key=lambda q: q["time"])]})
    return out
