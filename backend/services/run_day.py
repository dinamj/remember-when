"""Run the photo pipeline on one day folder and write every step's result to <day>/out/.

    .venv/bin/python backend/cli.py run-day testdata/berlin-day                 # all steps, cached
    .venv/bin/python backend/cli.py run-day testdata/berlin-day --redo venue    # rerun from a step: describe, venue

Steps: 0 places (EXIF), their name candidates (OpenStreetMap), the routes and the map, 1 sort out (blur, bursts), 2 faces, 3 describe (Gemini Flash per photo,
in rounds: the photos with a face match, then with the day's outfits the others and those where the first call saw
more people than face matching found, describe_rounds and third_round), 4 venue (Gemini Neon per place, with where each person was in each photo; then the placement fixes, placement.py),
4b review (render each place, Gemini Neon patches it, review.py).

Paid results are cached by their input, never by photo or place id (those follow time order and shift when photos are
added): out/describe/<photo key>.json (a round-2 or round-3 one also records the outfit list it was made with, outfits_of, third_round),
out/venue/<venue.cache_key>.json. out/day-inputs.json records what day.json and
the layouts were made from (inputs_key), so the estimate can tell whether the script's input would change.
"""
import collections
import concurrent.futures
import re
import datetime as dt
import json
import math
import pathlib

from . import basemap, markers, placement, review
from . import photos as P
from . import sortout as S
from .catalog import BUILT
from .describe import describe, outfit_text
from .faces import FaceMatcher
from .gemini import PaidCallBlocked
from .keys import file_key, key_of
from .placenames import name_places
from .route import plan_day
from .venue import cache_key as venue_key, remap, venue_call

FACES = "faces.json"   # the faces found at upload, by photo file (backend/dayfolder.write_faces_json)


def jdump(path, obj):
    path.write_text(json.dumps(obj, indent=1, ensure_ascii=False, default=lambda o: o.isoformat() if isinstance(o, dt.datetime) else str(o)))


def people_order(day, profiles):
    """The ids of the photo folders, in a fixed order: as in the day's last out/day.json, then as in people.json, then
    by name. Not the folder listing's order, which depends on the file system (APFS on a Mac, the in-memory one on
    Cloud Run): day.json's people order is part of the script's day text, so a cached day built on a Mac would
    otherwise miss its cached script on Linux."""
    ids = {d.name for d in (day / "photos").iterdir() if d.is_dir()}
    try:
        before = list(json.loads((day / "out" / "day.json").read_text())["people"])
    except (OSError, ValueError, KeyError, TypeError):
        before = []
    ranked = list(dict.fromkeys([*before, *profiles, *sorted(ids)]))
    return [k for k in ranked if k in ids]


def people_of(day):
    """The group: ({id: name}, {id: pronouns}, {id: people palette name}) from <day>/people.json ({id: {name, pronouns,
    color}}) if present, else the photo folder names."""
    day = pathlib.Path(day)
    pf = day / "people.json"
    profiles = json.loads(pf.read_text()) if pf.exists() else {}
    people = {k: profiles.get(k, {}).get("name") or k.capitalize() for k in people_order(day, profiles)}
    pronouns = {k: profiles[k]["pronouns"] for k in people if profiles.get(k, {}).get("pronouns")}
    colors = {k: profiles[k]["color"] for k in people if profiles.get(k, {}).get("color")}   # people palette names
    return people, pronouns, colors


def describe_file(out, photo):
    return out / "describe" / f"{photo['key']}.json"


def describe_rounds(photos, faces):
    """The photos the describe step looks at (analyze), in two rounds: (photos where face matching found someone of the
    group, sure or probable; the others). faces: {photo id: FaceMatcher rows}."""
    todo = [p for p in photos if p["analyze"]]
    seen = lambda p: any(r.get("person") for r in faces.get(p["id"], []))
    return [p for p in todo if seen(p)], [p for p in todo if not seen(p)]


def vote(descs, name, part, by_face=False):
    """The most common value of part ('shirt' or 'legs') for the person called name in the descriptions descs (data
    dicts or None), or None. by_face: leave out people the per-photo call named by their clothes."""
    votes = collections.Counter(q.get(part) for d in descs for q in (d or {}).get("people", [])
                                if q["name"] == name and q.get(part) and not (by_face and q.get("by")))
    return votes.most_common(1)[0][0] if votes else None


def day_outfits(descs, names):
    """The group's clothes that day for the describe step's second round: [(name, shirt, legs)], sorted by name, voted
    over the people face matching found (vote, by_face). Left out: anyone without both a shirt and a legs colour, and
    everyone whose outfit is the same as someone else's (they can't be told apart). descs: the description data of the
    photos the step looks at; the second round's own names never count, so its results can't change the list."""
    worn = [(n, vote(descs, n, "shirt", by_face=True), vote(descs, n, "legs", by_face=True)) for n in sorted(names)]
    worn = [w for w in worn if w[1] and w[2]]
    same = collections.Counter(w[1:] for w in worn)
    return [w for w in worn if same[w[1:]] == 1]


def load_describe(out, photo):
    """The cached describe file of a photo ({data, meta} and, after a third round, first), or None."""
    f = describe_file(out, photo)
    return json.loads(f.read_text()) if f.exists() else None


def first_round(c):
    """The first call's description in a cached describe file: the file itself, or what the third round kept of it."""
    return c.get("first") or c


def cached_outfits(out, photos, names):
    """day_outfits from the cached descriptions of the photos the describe step looks at (analyze), in photo order; for
    a photo the third round asked again, its first call's description. The run calls it after the first round, the
    estimate on the cache as it is: the same list when nothing is missing."""
    return day_outfits([first_round(c)["data"] for p in photos if p["analyze"] and (c := load_describe(out, p))], names)


def outfits_of(out, photo):
    """The outfit list (describe.outfit_text, '' for none) a cached second-round description was made with. None for
    the first and third rounds' and for those made before naming by clothes, which stay valid."""
    c = json.loads(describe_file(out, photo).read_text())
    return None if "first" in c else c["meta"].get("outfits")


def third_round(c, outfits, names):
    """The third describe round for a photo with a face match ("any time someone wasn't identified, we
    should consult the clothes"): asked again with the outfits of the group members its first call didn't name, when
    that call saw anyone else (strangers). Decided from the cached file c alone, so the estimate (no face matching) and
    the run agree. outfits: the day's (day_outfits); names: the group's names.
    Returns (the outfits for the call, what to do): "call" (no third-round call yet, or one with another list),
    "restore" (one was made, but none is due now: back to the first call's description, free) or None."""
    if "first" not in c and "outfits" in c["meta"]:
        return [], None   # a second-round description: face matching found nobody here
    d = first_round(c)["data"]
    named = {q["name"] for q in d.get("people", [])} & set(names)
    own = [o for o in outfits if o[0] not in named] if named and d.get("strangers") else []
    made = c["meta"].get("outfits") if "first" in c else None
    if own:
        return own, None if made == outfit_text(own) else "call"
    return [], "restore" if "first" in c else None


def needs_describe(out, photo, outfits=None, redo=None):
    """Whether the describe step calls Gemini for this photo in the first or second round: no cached description (or
    redo), or for the second round (outfits: today's outfit_text) one made with another outfit list. Old descriptions
    without a record stay valid. The third round is third_round."""
    if redo == "describe" or not describe_file(out, photo).exists():
        return True
    if outfits is None:
        return False
    made_with = outfits_of(out, photo)
    return made_with is not None and made_with != outfits


def venue_file(out, key):
    return out / "venue" / f"{key}.json"


def site_photos(photos, places, site, described):
    """The photos the venue call of a site gets: those of all its visits that have a description (described: photo keys)."""
    visits = {pl["id"] for pl in places if pl["site"] == site}
    return [p for p in photos if p["place"] in visits and p["key"] in described]


def inputs_key(day, photos, described, venue_keys):
    """What day.json and the layouts are made from, besides code: the photos (file and content), which have a
    description, people.json, the selfies (faces), the faces found at upload (faces.json, only when there is one, so
    the keys of days without it stay as they were) and each site's venue key (which covers the map lookup)."""
    day = pathlib.Path(day)
    pf = day / "people.json"
    selfies = {f.name: file_key(f) for f in sorted((day / "selfies").glob("*.jpg"))} if (day / "selfies").is_dir() else {}
    inputs = {"photos": [[p["file"], p["key"]] for p in photos], "described": sorted(described),
              "people": pf.read_text() if pf.exists() else None, "selfies": selfies, "venues": venue_keys}
    if (day / FACES).is_file():
        inputs["faces"] = (day / FACES).read_text()
    return key_of(inputs)


def stored_faces(day):
    """{photo file: faces found at upload} from <day>/faces.json (written by the app's build from the photos rows,
    backend/dayfolder.py), or {} when there is none (photos uploaded before faces were stored, the test days, the CLI)."""
    f = pathlib.Path(day) / FACES
    return json.loads(f.read_text()) if f.is_file() else {}


def in_photo(ctx, photo_id, pid):
    """How a person is in a photo: 'in photo' (face match or the per-photo call names them), 'photographer', or None."""
    d = ctx["desc"].get(photo_id) or {}
    if any(f.get("person") == pid for f in ctx["faces"].get(photo_id, [])) or \
       any(q["name"] == ctx["people"][pid] for q in d.get("people", [])):
        return "in photo"
    if ctx["photos"][photo_id]["uploader"] == pid:
        return "photographer"
    return None


def layout_people(v, place, ctx):
    """The group's figures for one place, from the venue call's composed scene: one position per person.
    Each position must be backed by a photo that shows the person here or that they took (based_on); photos that
    don't are dropped, and a person with none left is dropped too. Returns (people, notes)."""
    by_name = {n: k for k, n in ctx["people"].items()}
    props = {q.get("id") for q in v["props"] if q.get("id")}
    here = [i for i, p in ctx["photos"].items() if p["place"] == place]
    was_here = {pid for pid in ctx["people"] for i in here if in_photo(ctx, i, pid)}
    notes, people = [], []

    def colour(pid, part):   # what they wore here, else that day
        name = ctx["people"][pid]
        return vote([ctx["desc"].get(i) for i in here], name, part) or vote(ctx["desc"].values(), name, part)

    for e in v.get("scene", []):
        pid = by_name.get(e["name"])
        if not pid or any(pp["id"] == pid for pp in people):
            continue
        ok = [i for i in e.get("based_on", []) if i in ctx["photos"] and ctx["photos"][i]["place"] == place and in_photo(ctx, i, pid)]
        bad = sorted(set(e.get("based_on", [])) - set(ok))
        if bad:
            notes.append(f"{e['name']}: based_on photos that don't show them here: {bad}")
        if not ok:
            notes.append(f"{e['name']}: dropped, no photo shows them here")
            continue
        acts = [q for i in ok for q in (ctx["desc"].get(i) or {}).get("people", []) if q["name"] == e["name"]]
        doing = e.get("doing", "")
        eating = any(q.get("eating") for q in acts) or bool(re.search(r"\beat|croissant|pretzel|hot dog|sandwich|snack", doing, re.I))
        drinking = any(q.get("drinking") for q in acts) or bool(re.search(r"drink|coffee|beer|wine|glass", doing, re.I))
        seated = e["pose"] != "standing"
        f = {"id": pid, "name": e["name"], "shirt": colour(pid, "shirt"), "legs": colour(pid, "legs"),
             "at": [round(x, 2) for x in e["at"]], "pose": e["pose"], "rot": round(e.get("facing") or 0),
             "doing": e.get("doing", ""), "based_on": ok}
        if e.get("prop") in props:
            f["prop"] = e["prop"]
        if eating:
            f["holding"] = "snack"
        elif drinking:
            f["holding"] = "drink"
        if seated and eating:
            f["arms"] = "eat"
        elif not seated and re.search(r"speak|present|pitch|microphone", f["doing"], re.I):
            f["arms"] = "present"
        elif not seated and re.search(r"talk|chat|laugh", f["doing"], re.I):
            f["arms"] = "chat"
        people.append(f)
    missing = sorted(ctx["people"][pid] for pid in was_here - {pp["id"] for pp in people})
    if missing:
        notes.append(f"was here but not in the scene: {missing}")
    return people, notes


RAILING_WORDS = re.compile(r"rail|fence|barrier|balustrade", re.I)
NOT_A_DECK = re.compile(r"stage|podium|tier|step", re.I)
DARK_DECK = {"graphite", "charcoal"}   # a deck in one of these colours reads as a building: boards instead


def _on_footprint(at, q):
    """Whether the point at = [x, z] lies on a block's footprint (its rot turns the footprint)."""
    a = math.radians(q.get("rot") or 0)
    dx, dz = at[0] - q["at"][0], at[1] - q["at"][1]
    lx, lz = dx * math.cos(a) - dz * math.sin(a), dx * math.sin(a) + dz * math.cos(a)
    return abs(lx) <= q["size"][0] / 2 and abs(lz) <= q["size"][2] / 2


def blocks_to_types(props, people):
    """Older venue results (before the deck and railing types) built terraces and railings from the generic
    block, which reads as a dark building or a solid wall. In place, without a new venue call:
    - a thin block (one horizontal side <= 0.3 m) whose id says rail, fence, barrier or balustrade -> railing
      (size = [the long side], height = the block's, turned 90 degrees when it runs along its depth);
    - a block someone of the group stands or sits on (their prop is its id, or their spot lies on its footprint) ->
      deck with the same footprint and height; graphite or charcoal become wood. Stages, podiums and steps stay blocks."""
    out = []
    for q in props:
        size = q.get("size")
        if q["type"] != "block" or not isinstance(size, list) or len(size) != 3:
            out.append(q)
            continue
        w, h, d = size
        if RAILING_WORDS.search(q.get("id", "")) and min(w, d) <= 0.3:
            r = {**q, "type": "railing", "size": [max(w, d)], "height": h}
            if d > w:
                r["rot"] = (q.get("rot") or 0) + 90
            out.append(r)
        elif not NOT_A_DECK.search(q.get("id", "")) and any(f.get("prop") == q.get("id") or _on_footprint(f["at"], q) for f in people):
            out.append({**q, "type": "deck", **({"color": "wood"} if q.get("color") in DARK_DECK else {})})
        else:
            out.append(q)
    return out


def to_layout(v, place, ctx=None):
    """Venue JSON -> layout for the app's scene kit (frontend/src/three/sceneKit.ts; unbuildable types are skipped there)."""
    props = []
    ids = {p.get("id") for p in v["props"] if p.get("id")}
    for p in v["props"]:
        if (p.get("confidence") or 1) < 0.4 or (p.get("on") and p["on"] not in ids):
            continue
        q = {k: val for k, val in p.items() if k not in ("seen_in", "note", "confidence")}
        if q["type"] in ("plant", "sideTable") and q.get("size"):
            q["size"] = q["size"][0]
        if q["type"] == "table" and q.get("shape") == "round" and q.get("size"):
            q["size"] = q["size"][0]
        props.append(q)
    by_id = {q["id"]: q for q in props if q.get("id")}
    depth = lambda q, s=(): 0 if not q.get("on") or q["on"] in s or q["on"] not in by_id else 1 + depth(by_id[q["on"]], s + (q["on"],))
    props.sort(key=depth)
    people, notes = layout_people(v, place, ctx) if ctx else ([], [])
    props = blocks_to_types(props, people)
    moves = placement.fix(props, people, v["plinth"]["size"])   # props over the edge or clearly overlapping
    pn = v.get("place_name") or {}
    return {"name": pn.get("label"), "venue": v["venue"], "plinth": v["plinth"], "edges": v.get("edges", []), "zones": v.get("zones", []), "props": props,
            "photos": [{"at": at, "h": 2.2} for at in markers.nudge([ph["camera_at"] for ph in v["photos"] if ph.get("camera_at")],
                                                                   [f["at"] for f in people], v["plinth"]["size"])],
            "people": people,
            "_meta": {"place": place, "unbuilt_types": sorted({q["type"] for q in props} - BUILT), "people_notes": notes,
                      **({"placement": moves} if moves else {})}}


def run(day, redo=None, on_step=None):
    """All steps on one day folder (the CLI's run-day; the first part of build.build). redo: None, "describe" or "venue" (ignore cached results from
    that step on). on_step(key, status, info): optional progress callback, called with status "running" (info may carry
    live counts) and "done" for each step: places, names, route, map, sortout, faces, describe, venue. info: {"detail": str,
    "cost": float (USD spent by this step, venue and describe only), "cached": bool}. Returns the run's report."""
    def step(key, status, detail="", **info):
        if on_step:
            on_step(key, status, {"detail": detail, **info})

    def reraise_blocked(e):
        if isinstance(e, PaidCallBlocked):   # the app's guard: a call the estimate said was cached; stop, don't skip
            raise e

    day = pathlib.Path(day); out = day / "out"
    (out / "describe").mkdir(parents=True, exist_ok=True); (out / "venue").mkdir(exist_ok=True)
    report = {"cost": 0.0, "seconds": {}}

    # 0 + 1: EXIF, places, sort out (cheap, always rerun)
    step("places", "running")
    photos = P.load_day(day)
    places = P.group_places(photos)
    step("places", "done", f"{len(photos)} photos · {len(places)} places")
    step("names", "running")
    osm_file = out / "places-osm.json"
    known = json.loads(osm_file.read_text()) if osm_file.exists() else {}
    lookups = sum(1 for pl in places if pl.get("centre") and f"{pl['centre'][0]:.5f},{pl['centre'][1]:.5f}" not in known)
    osm = name_places(places, osm_file)
    for pl in places:
        c = osm.get(pl["id"], {}).get("candidates", [])
        print(f"{pl['id']}: {len(c)} name candidates from OSM: {[x['name'] for x in c[:4]]}, area {osm.get(pl['id'], {}).get('area')}")
    step("names", "done", f"{len(osm)} places" + (f" · {lookups} looked up" if lookups else " · cached"), cached=not lookups)
    step("route", "running")
    gaps = plan_day(places, out / "route.json", photos=photos)
    for g in gaps:   # 0c: free OSM and timetable lookups, cached
        print(f"{g['from']} -> {g['to']}: {g['m']} m along the streets ({g['how']})")
    step("route", "done", f"{len(gaps)} routes · {sum(g['m'] for g in gaps) / 1000:.1f} km" if gaps else "one place, no route")
    # 0d: the map of the day (free OpenStreetMap data, cached). Without it the player shows plain ground, so a failure
    # (Overpass down) doesn't stop the build; the next build tries again.
    step("map", "running")
    try:
        info = basemap.build_map(places, out, photos, gaps)
        step("map", "done", basemap.summary(info) if info else "no places, no map", cached=not info or info["cached"])
    except Exception as e:
        print("map failed:", str(e)[:300])
        step("map", "done", "no map this time (OpenStreetMap didn't answer), plain ground instead")
    step("sortout", "running")
    bursts = S.sort_out(photos, day)
    pid = {p["file"]: f"p{i + 1:02d}" for i, p in enumerate(photos)}
    for p in photos:
        p["id"] = pid[p["file"]]
    print(f"{len(photos)} photos, {len(places)} places ({sum(1 for p in photos if p.get('on_the_way'))} photos on the way), {len(bursts)} bursts, "
          f"{sum(p['blurry'] for p in photos)} blurry, {sum(p['analyze'] for p in photos)} go to the AI steps")
    step("sortout", "done", f"{len(bursts)} bursts · {sum(p['blurry'] for p in photos)} blurry · {sum(p['analyze'] for p in photos)} for the AI")

    # 2: faces
    # people: <day>/people.json ({id: {name, pronouns}}) if present, else the photo folder names
    step("faces", "running")
    people, pronouns, colors = people_of(day)
    fm = FaceMatcher()
    for k in people:
        fm.enroll(k, day / "selfies" / f"{k}.jpg")
    faces, stored = {}, stored_faces(day)
    for n, p in enumerate(photos, 1):   # faces found at upload on the original if stored, else on the photo here
        faces[p["id"]] = fm.match_stored(stored[p["file"]]) if p["file"] in stored else fm.match(day / p["file"])
        step("faces", "running", f"{n}/{len(photos)} photos")
    matched = sum(1 for rows in faces.values() for r in rows if r.get("person"))
    print("faces matched:", matched)
    step("faces", "done", f"{matched} faces matched")

    # 3: describe (Flash, cached per photo: by the photo file's content, not its id). Round 1: the photos where face
    # matching found someone of the group. Then with the outfits round 1 saw (day_outfits), in one batch: round 2, the
    # others; round 3, the round-1 photos whose call saw more people than it could name (third_round). A thread pool
    # per batch; the second waits for the first.
    first, second = describe_rounds(photos, faces)
    unmatched = {p["id"] for p in second}
    todo = [p for p in first if needs_describe(out, p, redo=redo)]
    total = len(todo) + sum(needs_describe(out, p, redo=redo) for p in second)   # at least; outfit changes come on top
    step("describe", "running", f"0/{total} photos" if total else "cached", cost=0.0)
    done, failed = 0, []

    def describe_round(batch, outfits=()):
        """batch: [(photo, the outfits its prompt lists, or None for round 1)]. outfits: the day's, for the code check."""
        nonlocal done

        def run_describe(p, own):
            if own is None:   # round 1
                data, meta = describe(day, p, faces[p["id"]], people)
                jdump(describe_file(out, p), {"data": data, "meta": meta})
                return p["id"], meta
            data, meta = describe(day, p, faces[p["id"]], people, own, check=outfits)
            meta = {**meta, "outfits": outfit_text(own)}
            if p["id"] in unmatched:
                jdump(describe_file(out, p), {"data": data, "meta": meta})
            else:   # round 3: keeps the first call's description, and uses the new one only if it named someone more
                was = first_round(load_describe(out, p))
                more = any(q.get("by") == "clothes" for q in data.get("people", []))
                jdump(describe_file(out, p), {"data": data if more else was["data"], "meta": meta, "first": was})
            return p["id"], meta
        with concurrent.futures.ThreadPoolExecutor(8) as ex:
            for f in concurrent.futures.as_completed([ex.submit(run_describe, p, own) for p, own in batch]):
                try:
                    i, meta = f.result(); report["cost"] += meta["cost"]
                except Exception as e:
                    reraise_blocked(e)
                    print("describe FAILED:", str(e)[:300])
                    failed.append(str(e)[:300])
                done += 1
                step("describe", "running", f"{done}/{total} photos", cost=report["cost"])

    describe_round([(p, None) for p in todo])
    outfits = cached_outfits(out, photos, people.values())
    todo2 = [(p, outfits) for p in second if needs_describe(out, p, outfit_text(outfits), redo)]
    for p in first:
        c = load_describe(out, p)
        own, act = third_round(c, outfits, people.values()) if c else ([], None)
        if act == "call":
            todo2.append((p, own))
        elif act == "restore":   # free: the first call's description is still in the file
            jdump(describe_file(out, p), c["first"])
    total = len(todo) + len(todo2)
    if outfits and todo2:
        print("outfits:", outfit_text(outfits), f"for {sum(p['id'] in unmatched for p, _ in todo2)} photos without a face match "
              f"and {sum(p['id'] not in unmatched for p, _ in todo2)} with more people than face matching found")
    describe_round(todo2, outfits)
    todo += [p for p, _ in todo2]
    n_analyze = len(first) + len(second)
    desc = {p["id"]: json.loads(describe_file(out, p).read_text()) for p in photos if describe_file(out, p).exists()}
    print(f"described {len(todo)} photos now, {len(desc)} in total; Flash cost this run ${report['cost']:.3f}")
    describe_cost = report["cost"]
    step("describe", "done", f"{n_analyze} photos · " + (f"{len(todo) - len(failed)} described now" if todo else "cached")
         + (f" · {len(failed)} failed" if failed else ""), cost=describe_cost, cached=not todo, failed=failed)

    # 4: venue per site (Neon, cached by venue.cache_key: the photos sent, the names, the map lookup). A place the group
    # came back to later shares its site with the first visit: one venue call with the photos of all visits, so the 3D
    # scene is reused. Each visit still gets its own layout file, with the group placed from that visit's photos only
    # (layout_people). out/venue-<site>.json is a readable copy with today's photo ids (export.py reads it).
    ctx = {"people": people, "faces": faces, "photos": {p["id"]: p for p in photos},
           "desc": {k: v["data"] for k, v in desc.items()}}
    visits = {s: [pl["id"] for pl in places if pl["site"] == s] for s in dict.fromkeys(pl["site"] for pl in places)}
    described = {p["key"] for p in photos if p["id"] in desc}
    sent = {s: site_photos(photos, places, s, described) for s in visits}
    keys = {s: venue_key(sent[s], people, osm.get(s)) for s in visits}
    venues, stored, venue_meta = {}, {}, {}
    step("venue", "running", f"0/{len(visits)} places", cost=0.0)
    def run_venue(site):
        pl = next(q for q in places if q["id"] == site)
        f = venue_file(out, keys[site])
        ids_now = {p["id"]: p["key"] for p in sent[site]}
        cached = f.exists() and redo not in ("describe", "venue")
        if cached:
            c = json.loads(f.read_text())   # cheap: no API call
            data, meta = remap(c["data"], c["meta"], ids_now)
            stored[site] = c["data"]
        else:
            data, meta = venue_call(day, pl, [(p, desc[p["id"]]["data"]) for p in sent[site]], pid, faces, people, osm.get(site))
            jdump(f, {"data": data, "meta": {**meta, "photo_keys": ids_now}})
            stored[site] = json.loads(f.read_text())["data"]   # as stored, the review's key
        jdump(out / f"venue-{site}.json", {"data": data, "meta": meta})
        venues[site] = data
        venue_meta[site] = meta
        for v in visits[site]:
            jdump(out / f"layout-{v}.json", to_layout(data, v, ctx))
        return site, meta, cached
    done, called, failed = 0, 0, []
    with concurrent.futures.ThreadPoolExecutor(max(1, len(visits))) as ex:
        for f in concurrent.futures.as_completed([ex.submit(run_venue, s) for s in visits]):
            try:
                i, meta, cached = f.result()
                if not cached:
                    report["cost"] += meta["cost"]; called += 1
                print(f"venue {i}" + (f" (also {', '.join(visits[i][1:])})" if len(visits[i]) > 1 else "")
                      + (": cached, no call" if cached else f": {meta['seconds']} s, ${meta['cost']:.3f}, images {meta.get('images')}"))
                for v in visits[i]:
                    m = json.loads((out / f"layout-{v}.json").read_text())["_meta"]
                    for n in m["people_notes"]:
                        print(f"  people {v}: {n}")
                    for n in m.get("placement", []):
                        print(f"  placement {v}: {n}")
            except Exception as e:
                reraise_blocked(e)
                print("venue FAILED:", str(e)[:300])
                failed.append(str(e)[:300])
            done += 1
            step("venue", "running", f"{done}/{len(visits)} places", cost=report["cost"] - describe_cost)

    def place_name(i):
        """The name the venue call confirmed among the OSM candidates, the narrator's label, and the lookup itself."""
        site = next(pl["site"] for pl in places if pl["id"] == i)
        pn = venues.get(site, {}).get("place_name", {})
        o = osm.get(site, {})
        return {"name": pn.get("pick") if pn.get("pick") not in (None, "none") else None,
                "label": pn.get("label"), "short_name": pn.get("short_name"), "name_check": pn.get("why"), "area": o.get("area"), "street": o.get("street"),
                "osm_candidates": o.get("candidates", [])}

    # everything the later steps (script, awards, app) need, in one file
    jdump(out / "day.json", {
        "people": people,
        "pronouns": pronouns,
        "colors": colors,
        "places": [{**pl, **place_name(pl["id"])} for pl in places],
        "photos": [{**{k: p.get(k) for k in ("id", "file", "uploader", "time", "gps", "place", "on_the_way", "place_by", "sharpness",
                                              "blurry", "burst", "burst_best", "analyze")},
                    "faces": faces[p["id"]], "description": desc.get(p["id"], {}).get("data")} for p in photos],
    })
    jdump(out / "day-inputs.json", {"key": inputs_key(day, photos, described, keys), "photos": {p["id"]: p["key"] for p in photos}})
    print("wrote", out / "day.json")
    step("venue", "done", f"{len(visits)} places · " + (f"{called} built now" if called else "cached")
         + (f" · {len(failed)} failed" if failed else ""), cost=report["cost"] - describe_cost, cached=not called and not failed, failed=failed)

    # 4b: visual review per site (review.py): render the first visit's scene, Neon compares it with the photos and
    # returns patches, at most 2 rounds; cached by the venue result in out/review/. The patches go on every visit's
    # layout. Without a renderer (no Playwright or browser) an uncached review skips; a failed one leaves the layouts as they are.
    review_cost, reviewed, notes = 0.0, 0, []
    step("review", "running", f"0/{len(stored)} places", cost=0.0)

    def run_review(site):
        lay = {v: json.loads((out / f"layout-{v}.json").read_text()) for v in visits[site]}
        shown = [(i, day / ctx["photos"][i]["file"]) for i in venue_meta[site].get("images", []) if i in ctx["photos"]]
        rounds, cost, status = review.review(out, review.cache_key(keys[site], stored[site]), lay[visits[site][0]], shown,
                                             redo=redo in ("describe", "venue", "review"))
        for v in visits[site]:
            for line in review.apply_rounds(lay[v], rounds):
                print(f"  review {v}: {line}")
            jdump(out / f"layout-{v}.json", lay[v])
        return site, rounds, cost, status
    with concurrent.futures.ThreadPoolExecutor(max(1, len(stored))) as ex:
        for n, f in enumerate(concurrent.futures.as_completed([ex.submit(run_review, s) for s in stored]), 1):
            try:
                site, rounds, cost, status = f.result()
                review_cost += cost; reviewed += status == "reviewed"
                print(f"review {site}: {status}, {len(rounds)} rounds, {sum(map(len, rounds))} patches" + (f", ${cost:.3f}" if cost else ""))
                if status.startswith("no renderer"):
                    notes.append(status)
            except Exception as e:
                reraise_blocked(e)
                print("review FAILED:", str(e)[:300])
                notes.append("failed: " + str(e)[:200])
            step("review", "running", f"{n}/{len(stored)} places", cost=review_cost)
    report["cost"] += review_cost
    step("review", "done", f"{len(stored)} places · " + (f"{reviewed} reviewed now" if reviewed else "cached")
         + (f" · {notes[0]}" if notes else ""), cost=review_cost, cached=not reviewed)
    return report
