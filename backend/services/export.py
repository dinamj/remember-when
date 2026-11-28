"""Step 7: the episode file the app's player reads, one per day and genre. Only reads cached results; no model calls,
so it can be rerun and reshaped for free.

    .venv/bin/python backend/cli.py export testdata/berlin-day --genre nature
    .venv/bin/python backend/cli.py export testdata/berlin-day --genre all --app-js out/episodes.js

Writes <day>/out/episode-<genre>.json.
"""
import collections
import json
import math
import pathlib
import re

from . import REPO, awards, markers, script as S, trips, voice
from .route import plan_day
from .script import GENRES

VERSION = 1
WORDS_PER_SECOND = 2.5   # a calm narrator; replaced by the real audio length once there's a voice
PAD = 1.2                # seconds of air after each line
MIN_SECONDS = 3.0        # no photo flashes by faster than this
POLE_RADIUS = 1.5        # photos taken within this many metres share a pole in the scene
PEOPLE_PALETTE = REPO / "shared/people-palette.js"


STAR_INTRO = "And the star of the day is…"   # the ceremony's last beat, before the star of the day's name

SHORT_MAX = 24           # characters: a place's short name on the map's labels, the place card and the timeline
_CUT = re.compile(r" (?:in|on|at|near|by) |, | - ")
_TAIL = {"of", "the", "a", "an", "and", "at", "in", "on", "by", "near", "to"}


def short_name(name, label, given=None):
    """A place's short display name (about SHORT_MAX characters at most) for the map labels, the place card and the
    timeline. given: the venue call's own short_name (newer days). Otherwise from the confirmed OSM name and the
    narrator's label ("the New York Stock Exchange on Wall Street"): the label without a leading "the" and cut before
    " in ", " on ", " at ", " near ", " by ", ", " or " - ". A short OSM name wins, unless the cut label starts with it
    and says more ("Gorilla" -> "Gorilla Bäckerei"). Too long: cut at a word boundary."""
    if given and given.strip() and len(given.strip()) <= SHORT_MAX:
        return given.strip()
    lab = (label or "").strip()
    if not (name and name.startswith("The ") and lab.startswith("The ")):   # "The DELTA" is part of the name, not an article
        lab = re.sub(r"^[Tt]he ", "", lab)
    lab = _CUT.split(lab, 1)[0].strip()
    lab = lab[:1].upper() + lab[1:]
    if name and len(name) <= SHORT_MAX:
        return lab if lab.lower().startswith(name.lower()) and len(lab) <= SHORT_MAX else name
    s = lab or (name or "").strip()
    if len(s) > SHORT_MAX:
        words = s[:SHORT_MAX + 1].split(" ")
        s = " ".join(words[:-1]) if len(words) > 1 else s[:SHORT_MAX]
        while " " in s and s.rsplit(" ", 1)[1].lower() in _TAIL:
            s = s.rsplit(" ", 1)[0]
    return s


def seconds(text):
    return round(max(MIN_SECONDS, len(text.split()) / WORDS_PER_SECOND + PAD), 1)


def line(text):
    return {"text": text, "seconds": seconds(text)}


def hhmm(iso):
    return iso[11:16]


def people_palette():
    """{name: (hex, ink)} from shared/people-palette.js."""
    src = PEOPLE_PALETTE.read_text()
    return {n: ("#" + h.lower(), "#" + i.lower()) for n, h, i in re.findall(r"(\w+):\s*\{\s*hex:\s*0x(\w{6}),\s*ink:\s*0x(\w{6})", src)}


def person_colours(people, chosen):
    """The colour each person picked (people palette name); anyone without one, or with a taken one, gets the next free
    colour in palette order. Taken colours are blocked, as in the profile screen."""
    pal = people_palette()
    used, out = set(), {}
    for k in people:
        c = chosen.get(k)
        if c not in pal or c in used:
            c = next(x for x in pal if x not in used)
        used.add(c)
        out[k] = {"name": c, "hex": pal[c][0], "ink": pal[c][1]}
    return out


def poles(photo_ids, camera_at, by, layout):
    """Group the shown photos of one place by where they were taken: [{at, taken_at, photos, by}]. by: whoever took most
    of the pole's photos (the first of them on a tie); the app colours the pole's frame with their colour.
    at is nudged off the group's figures (markers.py); taken_at is where the photos were taken."""
    out = []
    for i in photo_ids:
        at = camera_at.get(i)
        if not at:
            continue
        near = next((p for p in out if math.dist(p["at"], at) <= POLE_RADIUS), None)
        if near:
            near["photos"].append(i)
        else:
            out.append({"at": [round(v, 2) for v in at], "photos": [i]})
    for p in out:
        votes = collections.Counter(by[i] for i in p["photos"])
        p["by"] = max(votes, key=lambda k: (votes[k], -p["photos"].index(next(i for i in p["photos"] if by[i] == k))))
    moved = markers.nudge([p["at"] for p in out], [f["at"] for f in layout.get("people", [])], layout["plinth"]["size"])
    for p, m in zip(out, moved):
        p["taken_at"], p["at"] = p["at"], m
    return out


def export(day, genre):
    """Writes out/episode-<genre>.json (episode()). Returns (file, episode)."""
    ep = episode(day, genre)
    f = pathlib.Path(day) / "out" / f"episode-{genre}.json"
    f.write_text(json.dumps(ep, indent=1, ensure_ascii=False))
    return f, ep


def episode(day, genre):
    """The episode from the Neon script and the ceremony cached for the day as it is now (day.json and the layouts),
    never from ones written for an earlier version of the day. Lines with a cached voice clip (voice.attach) get its
    path and real length. Reads cache files only; writes nothing."""
    day = pathlib.Path(day)
    out = day / "out"
    d = json.loads((out / "day.json").read_text())
    text = S.day_text(day)[0]
    script_f = S.cache_file(day, genre, "neon", text)
    if not script_f.exists():
        raise FileNotFoundError(f"No {genre} script for the day as it is now: run the script step first ({script_f.name} missing)")
    script = json.loads(script_f.read_text())["data"]
    awards_f = awards.cache_file(day, genre, text)
    aw = json.loads(awards_f.read_text()) if awards_f.exists() else None
    names, pron = d["people"], d.get("pronouns", {})
    photos = d["photos"]

    # per-photo: who is in it (faces or the per-photo call), and where it was taken from (venue call)
    by_name = {v: k for k, v in names.items()}
    camera_at, zone = {}, {}
    layouts = {}
    for pl in d["places"]:
        layouts[pl["id"]] = json.loads((out / f"layout-{pl['id']}.json").read_text())
        venue = json.loads((out / f"venue-{pl.get('site', pl['id'])}.json").read_text())["data"]   # a revisit shares its site's venue
        for ph in venue["photos"]:
            camera_at[ph["id"]] = ph.get("camera_at"); zone[ph["id"]] = ph.get("zone")
    ph_out = []
    for p in photos:
        desc = p.get("description") or {}
        inside = {f["person"] for f in p["faces"] if f.get("person")} | {by_name[q["name"]] for q in desc.get("people", []) if q["name"] in by_name}
        ph_out.append({"id": p["id"], "file": p["file"], "by": p["uploader"], "time": hhmm(p["time"]), "place": p["place"], "on_the_way": p.get("on_the_way"),
                       "people": sorted(inside), "caption": desc.get("caption"), "blurry": p["blurry"],
                       "burst": p.get("burst"), "burst_best": p.get("burst_best"), "camera_at": camera_at.get(p["id"]),
                       "zone": zone.get(p["id"])})
        if p.get("on_the_way") and p.get("gps"):
            ph_out[-1]["gps"] = [round(v, 6) for v in p["gps"]]   # no scene to sit in: the player shows it on the map

    # people
    colours = person_colours(names, d.get("colors", {}))
    seen = {k: sorted(x["time"] for x in ph_out if k in x["people"] or x["by"] == k) for k in names}
    people = [{"id": k, "name": n, "pronouns": pron.get(k), "color": colours[k]["hex"], "color_name": colours[k]["name"], "ink": colours[k]["ink"],
               "photos_taken": sum(x["by"] == k for x in ph_out), "in_photos": sum(k in x["people"] for x in ph_out),
               "first_seen": seen[k][0] if seen[k] else None, "last_seen": seen[k][-1] if seen[k] else None}
              for k, n in names.items()]

    # places with their chapter, stops and the poles the stops' photos hang on
    chapters = {c["place"]: c for c in script["chapters"]}
    places = []
    for pl in d["places"]:
        c = chapters.get(pl["id"], {"title": "", "intro": "", "stops": []})
        stops = [{"photo": s["photo"], "gag": s["gag"] or None, **line(s["line"])} for s in c["stops"]]
        places.append({
            "id": pl["id"], "site": pl.get("site", pl["id"]), "name": pl.get("name"), "label": pl.get("label"),
            "short_name": short_name(pl.get("name"), pl.get("label"), pl.get("short_name")), "area": pl.get("area"), "street": pl.get("street"),
            "lat": pl["centre"][0], "lng": pl["centre"][1], "from": hhmm(pl["from"]), "to": hhmm(pl["to"]), "photo_count": pl["count"],
            "chapter": {"title": c["title"], "intro": line(c["intro"]), "stops": stops},
            "poles": poles([s["photo"] for s in stops], camera_at, {x["id"]: x["by"] for x in ph_out}, layouts[pl["id"]]),
            "scene": layouts[pl["id"]],
        })

    # how they got from place to place (step 0c; free lookups, cached in out/route.json)
    travels = [{k: g[k] for k in ("from", "to", "how", "m", "depart", "arrive", "pts")} for g in plan_day(d["places"], out / "route.json", photos=d["photos"])]
    trip_lines = trips.cached(day, genre, text) or []   # the narrator's line per trip (step 6a), when written
    for t, x in zip(travels, trip_lines):
        if x:
            t["line"] = line(x)

    ep = {
        "version": VERSION,
        "day": {"title": script["title"], "date": photos[0]["time"][:10], "genre": genre, "genre_name": GENRES[genre][0],
                "from": hhmm(photos[0]["time"]), "to": hhmm(photos[-1]["time"])},
        "timing": {"source": "estimate", "words_per_second": WORDS_PER_SECOND, "pad": PAD, "min_seconds": MIN_SECONDS},
        "people": people,
        "places": places,
        "travels": travels,
        "photos": ph_out,
        "cold_open": line(script["cold_open"]),
        "closing": line(script["closing"]),
        "running_gags": script["running_gags"],
        "awards": None,
    }
    if aw:
        # in the order code chose; star: the one person with two awards (no ranks)
        ep["awards"] = {
            "intro": line(aw["data"]["intro"]),
            "items": [{"id": a["id"], "name": a["name"], "winner": a["winner"], "facts": a["facts"], "photo": a["photo"],
                       "tease": line(a["tease"]), "why": a["why"], "line": line(a["line"]), "bonus": a.get("bonus", False),
                       "reveal": line(f"{names[a['winner']]}!")}   # the winner's name, called out (voiced)
                      for a in aw["awards"]],
            "star": aw["star"],
            "outro": line(aw["data"]["outro"]),
        }
        if aw["star"]:
            ep["awards"]["star_intro"] = line(STAR_INTRO)
            ep["awards"]["star_reveal"] = line(f"{names[aw['star']]}!")
    voice.attach(ep, out, genre)
    ep["day"]["narration_seconds"] = round(sum(x["seconds"] for x in voice.spoken(ep)))
    return ep


def add_thumbs(day, ep, width=480, aspect=1.30):
    """A small landscape thumbnail (data URI) for every photo shown on a photo pole or an award card. WebGL can't use
    photos from disk when the page is opened as a file (file://), but it can use data URIs; small ones also load at once.
    Centre crop to the pole frame's shape (about 4:3)."""
    import base64
    import cv2
    shown = {i for p in ep["places"] for po in p["poles"] for i in po["photos"]}
    if ep["awards"]:
        shown |= {x["photo"] for x in ep["awards"]["items"] if x["photo"]}
    for ph in ep["photos"]:
        if ph["id"] not in shown:
            continue
        img = cv2.imread(str(day / ph["file"]))
        h, w = img.shape[:2]
        if w / h > aspect:
            cw = int(h * aspect); img = img[:, (w - cw) // 2:(w - cw) // 2 + cw]
        else:
            ch = int(w / aspect); top = max(0, int((h - ch) * 0.4)); img = img[top:top + ch]   # a bit above centre: faces
        img = cv2.resize(img, (width, int(width / aspect)), interpolation=cv2.INTER_AREA)
        ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 78])
        ph["thumb"] = "data:image/jpeg;base64," + base64.b64encode(buf.tobytes()).decode()


def write_app_js(day, eps, path):
    """All genres in one .js file: window.EPISODES = {genre: episode}, plus window.EPISODE_THUMBS = {photo id:
    data URI} once for all genres (the stops, and so the photos shown, differ by genre)."""
    thumbs = {}
    for ep in eps.values():
        add_thumbs(day, ep)
        for ph in ep["photos"]:
            if "thumb" in ph:
                thumbs[ph["id"]] = ph.pop("thumb")
    js = lambda v: json.dumps(v, ensure_ascii=False, separators=(",", ":"))
    pathlib.Path(path).write_text("// Generated by backend/services/export.py from testdata. Do not edit.\n"
                                  f"window.EPISODES = {js(eps)};\nwindow.EPISODE_THUMBS = {js(thumbs)};\n")


def run(day, genres, app_js=None):
    """The episode files for these genres (the CLI's export command). app_js: also write them as window.EPISODES to
    this .js file. Returns {genre: episode}."""
    day = pathlib.Path(day)
    eps = {}
    for g in genres:
        f, ep = export(day, g)
        eps[g] = ep
        print(f"{f}: {len(ep['places'])} places, {sum(len(p['chapter']['stops']) for p in ep['places'])} stops, "
              f"{len(ep['awards']['items']) if ep['awards'] else 0} awards, narration about {ep['day']['narration_seconds'] // 60} min "
              f"{ep['day']['narration_seconds'] % 60} s, {f.stat().st_size // 1024} KB")
    if app_js:
        write_app_js(day, eps, app_js)
        print("wrote", app_js, f"({pathlib.Path(app_js).stat().st_size // 1024} KB, genres: {', '.join(eps)})")
    return eps
