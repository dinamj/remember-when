"""Step 4: one Gemini 4 Neon call per place. Gets the place's best photos as images (at most ~10, chosen for
coverage) plus every analysed photo's description as text, and returns the venue JSON, including one composed
scene of the group at this place (scene: where each person stands or sits, based on named photos).

Cached in <day>/out/venue/<key>.json, keyed by what the call sees (cache_key). The result names photos by their ids of
the day it was made for (p05); meta.photo_keys records which photo each id was, and remap() turns them into today's ids."""
import collections
import copy

from .catalog import CATALOG, EDGE_KINDS, GROUND, load_palette, prompt_list
from .faces import where
from .gemini import generate_json, image_part
from .keys import key_of

MODEL = "gemini-4-neon"
MAX_IMAGES = 10
VERSION = 1   # part of the cache key: bump it when a prompt or schema change should rebuild every cached venue


def cache_key(photos, names, osm):
    """The venue call's input: the photos sent (by content and uploader; each with a description, which is keyed by the
    photo), the group's names and the map lookup. Not the photo ids, which shift when photos are added."""
    return key_of({"v": VERSION, "model": MODEL, "photos": sorted([p["key"], p["uploader"]] for p in photos),
                   "people": names, "osm": osm or {"candidates": []}})


def remap(data, meta, ids_now):
    """A cached venue result with today's photo ids. meta['photo_keys']: {id it was made with: photo key};
    ids_now: {today's id: photo key} of the photos sent, in photo order. Returns copies of (data, meta), meta without photo_keys. Ids whose photo isn't
    part of the day any more are dropped (can't happen while the key matches, since the key covers the photos)."""
    data, keys_then = copy.deepcopy(data), meta.get("photo_keys") or {}
    meta = {k: v for k, v in meta.items() if k != "photo_keys"}
    free = collections.defaultdict(list)   # photo key -> today's ids (a file uploaded twice has two)
    for i in ids_now:   # both in photo order
        free[ids_now[i]].append(i)
    new = {}
    for old in keys_then:
        if free.get(keys_then[old]):
            new[old] = free[keys_then[old]].pop(0)
    ids = lambda lst: [new[i] for i in lst if i in new]
    if "reference_photo" in data:
        data["reference_photo"] = new.get(data["reference_photo"])
    for q in data.get("props", []):
        q["seen_in"] = ids(q.get("seen_in", []))
    if "photos" in data:
        data["photos"] = [{**ph, "id": new[ph["id"]]} for ph in data["photos"] if ph.get("id") in new]
    for e in data.get("scene", []):
        e["based_on"] = ids(e.get("based_on", []))
    if "images" in meta:
        meta["images"] = ids(meta["images"])
    return data, meta


def pick_images(items, cap=MAX_IMAGES):
    """items: [(photo, description)] of one place, analysed photos only. Drop photos that show nothing of the
    place, then pick greedily: most visibility first, then whatever adds new object types or a new uploader."""
    cand = [(p, d) for p, d in items if not (d["shot_type"] in ("closeup", "selfie", "food") and d["venue_visibility"] <= 1)]
    cand = [(p, d) for p, d in cand if d["venue_visibility"] >= 1] or cand
    chosen, seen_types, seen_up = [], set(), set()
    while cand and len(chosen) < cap:
        def gain(pd):
            p, d = pd
            types = {o["type"] for o in d["objects"]}
            return d["venue_visibility"] * 2 + len(types - seen_types) + (1 if p["uploader"] not in seen_up else 0)
        best = max(cand, key=gain)
        cand.remove(best); chosen.append(best)
        seen_types |= {o["type"] for o in best[1]["objects"]}; seen_up.add(best[0]["uploader"])
    return chosen


def schema(photo_ids, names, osm_names=()):
    colors = [n for n, _, _ in load_palette()]
    num = {"type": "number"}
    xz = {"type": "array", "items": num, "minItems": 2, "maxItems": 2}
    color = {"type": "string", "enum": colors}
    prop = {"type": "object", "properties": {
        "type": {"type": "string", "enum": list(CATALOG)},
        "seen_in": {"type": "array", "items": {"type": "string", "enum": photo_ids}},
        "note": {"type": "string"},
        "id": {"type": "string"},
        "at": xz,
        "rot": {"type": "number", "description": "Degrees. 0 = front faces +z (south), 90 = +x (east), 180 = north. Required for seats and anything with a front."},
        "on": {"type": "string"},
        "size": {"type": "array", "items": num, "minItems": 1, "maxItems": 3},
        "height": num, "shape": {"type": "string", "enum": ["rect", "round"]},
        "color": color,
        "cols": {"type": "integer"}, "rows": {"type": "integer"},
        "pitch": {"type": "array", "items": num, "minItems": 2, "maxItems": 2},
        "seated": {"type": "string", "enum": ["all", "none"]},
        "rails": {"type": "array", "items": {"type": "string", "enum": ["front", "back", "left", "right"]}},
        "slide": {"type": "object", "properties": {"title": {"type": "string"}, "subtitle": {"type": "string"}}},
        "confidence": {"type": "number", "minimum": 0, "maximum": 1},
    }, "required": ["type", "id", "seen_in", "at", "rot"]}
    person = {"type": "object", "properties": {
        "name": {"type": "string", "enum": names},
        "doing": {"type": "string", "description": "What they do in the scene, a few words."},
        "based_on": {"type": "array", "items": {"type": "string", "enum": photo_ids}, "minItems": 1,
                     "description": "Photos that show them doing this here, or that they took from this spot."},
        "at": xz,
        "pose": {"type": "string", "enum": ["standing", "seated", "on the ground"]},
        "facing": {"type": "number", "description": "Degrees, same convention as rot: the direction the person faces."},
        "prop": {"type": "string", "description": "id of the prop they sit on, stand on or stand at (chair, bench, blanket, grill, stage, counter), or ''."},
    }, "required": ["name", "doing", "based_on", "at", "pose", "facing", "prop"]}
    return {"type": "object", "properties": {
        "observations": {"type": "string"},
        "venue": {"type": "object", "properties": {
            "kind": {"type": "string"}, "indoor": {"type": "boolean"},
            "ground": {"type": "string", "enum": GROUND}, "ground_color": color}, "required": ["kind", "indoor", "ground"]},
        "reference_photo": {"type": "string", "enum": photo_ids},
        "plinth": {"type": "object", "properties": {"size": {"type": "array", "items": {"type": "number", "minimum": 6, "maximum": 30}, "minItems": 2, "maxItems": 2}}, "required": ["size"]},
        "edges": {"type": "array", "items": {"type": "object", "properties": {
            "side": {"type": "string", "enum": ["north", "east", "south", "west"]},
            "kind": {"type": "string", "enum": EDGE_KINDS},
            "depth_m": num}, "required": ["side", "kind"]}},
        "zones": {"type": "array", "items": {"type": "object", "properties": {
            "id": {"type": "string"}, "label": {"type": "string"}, "at": xz}, "required": ["id", "label", "at"]}},
        "props": {"type": "array", "items": prop},
        "photos": {"type": "array", "items": {"type": "object", "properties": {
            "id": {"type": "string", "enum": photo_ids}, "zone": {"type": "string"},
            "camera_at": xz, "looking_at": {"type": "string"}}, "required": ["id", "zone", "camera_at"]}},
        "scene": {"type": "array", "items": person},
        "place_name": {"type": "object", "properties": {
            "pick": {"type": "string", "enum": list(osm_names) + ["none"], "description": "The map candidate these photos show, or 'none'."},
            "why": {"type": "string", "description": "What in the photos confirms or contradicts it, a few words."},
            "label": {"type": "string", "description": "How a narrator names this place, a few words."},
            "short_name": {"type": "string", "description": "1-3 words for a map label: how locals call the spot ('Wall Street', 'DUMBO')."}},
            "required": ["pick", "why", "label"]},
    }, "required": ["observations", "venue", "reference_photo", "plinth", "edges", "zones", "props", "photos", "scene", "place_name"]}


def system_prompt():
    pal = "\n".join(f"- {n} ({h}){': ' + note if note else ''}" for n, h, note in load_palette())
    return f"""You rebuild one real place from a group's day as a miniature clay diorama: a flat plinth with simple props,
seen from above by an orbiting camera. It should be recognisable to someone who was there, not exact.

INPUT
- Some photos of the place as images, each labelled with its id.
- A text description of every photo taken there, including ones you don't see. Use them for objects only seen in close-ups.

RULES
- Ground level only: no walls, no ceilings, no galleries, no hanging lights, no wall art. Keep what stands on the ground.
  Outdoors, things far away (the other shore, distant streets) become an edge of the plinth, not props.
- Use only the prop types below. If nothing fits, use the closest one or a 'block' with size and colour. Skip clutter.
- One real object is one prop, however many photos show it. List the photos in seen_in.
- Fewer, well-placed props beat many uncertain ones. Leave out anything below confidence 0.4.
- People of the group are not props. Strangers aren't either: seated audiences are seatBlock seated='all'.
- Every prop gets a short unique id ("grill", "chair_1").
- Zones: 2-5 named areas where things happened ("at the grill", "front row"). Assign every photo id to a zone.

THE GROUP IN THE SCENE
- The diorama shows the group once, as a single scene: the moment that sums up their time at this place.
  It doesn't have to be one real moment. Put each person at their most typical activity here, even if the
  photos of it were taken at different times (the one at the grill stands at the grill, the one who kept
  eating eats). The scene must make sense as a whole: people together where they spent time together.
- List in 'scene' everyone of the group who was here: in a photo, or the photographer of one. Nobody else.
- The names come from face matching and are listed with each photo, with where their face is in the frame.
- based_on: the photos this position comes from. Each must show that person here, or have been taken by them.
- Someone sitting at a table sits on one of its chairs or benches, facing the table. Someone in a camping chair
  gets prop = that chair's id and its position. Someone on a picnic blanket: pose 'on the ground', prop = the blanket.
  Someone in an audience: pose 'seated', prop = the seatBlock id, at = the seat.
- Standing people keep about 0.6 m apart. Someone speaking on a stage stands on it (prop = the stage block).
  Someone on a terrace or viewing deck stands on it (prop = the deck).

PLACE NAME
- A map lookup at the photos' GPS lists named places nearby, nearest first, plus the street and the area.
  GPS can be off by 50 m or more, so the nearest name is often a neighbour.
- place_name.pick: the candidate the photos actually show (a sign, the kind of place, what people do there). 'none' if none fits.
- place_name.label: how a narrator would name the place: the picked name made readable ("the Gorilla bakery"),
  or a plain description with the area if none fits ("a lakeside meadow in Schlachtensee").
- place_name.short_name: 1-3 words for the map label, how locals would call the spot ("Wall Street", "DUMBO",
  "Gorilla Bäckerei", "Schlachtensee"). At most 24 characters, no leading "the".

COORDINATES
- Metres. The plinth is centred on (0, 0). x points east, z points south. at = [x, z] of the prop's centre.
- First choose reference_photo: the photo that shows most of the place. Its camera looks north (towards -z).
  In it, things further away have smaller z, things on the right larger x. Place everything else consistently.
- rot in degrees: 0 = front faces +z (south), 90 = faces +x (east), 180 = faces north, -90 = faces west.
- Scale: chair seat 0.45 m high, table 0.75 m, person 1.7 m, door 2.1 m, bistro table 0.6 m across.
- plinth.size = [width, depth]: just big enough for everything plus about 1 m margin.
- 'on': a prop on a block or table gets on = that prop's id and the same at.
- camera_at: where each photo was taken from (estimate it; for text-only photos from the description).

PROP TYPES
{prompt_list()}

COLOURS (use these names only)
{pal}

Return JSON matching the schema. Write 'observations' first."""


def who(p, d, faces, names):
    """The group in one photo, for the prompt: photographer, then each named person with action and face position."""
    face_at = {r["person"]: where(r["box"]) for r in faces if r.get("person")}
    out = [f"taken by {names[p['uploader']]}"]
    for q in d.get("people", []):
        pid = next((k for k, v in names.items() if v == q["name"]), None)
        out.append(f"{q['name']} {q['doing']}" + (f" (face {face_at[pid]})" if pid in face_at else "")
                   + (" (recognised by clothes)" if q.get("by") == "clothes" else ""))
    return "; ".join(out)


def venue_call(day_dir, place, items, photo_id, faces, names, osm=None, thinking="low"):
    """items: [(photo, description)] of one place (analysed photos). photo_id: file -> short id.
    faces: short id -> FaceMatcher.match rows. names: person id -> display name.
    osm: placenames.lookup result for this place (name candidates), or None."""
    chosen = pick_images(items)
    parts = []
    for p, d in chosen:
        i = photo_id[p["file"]]
        parts += [{"text": f"Photo {i} ({p['time'].strftime('%H:%M')}, {who(p, d, faces[i], names)}):"}, image_part(day_dir / p["file"])]
    lines = []
    for p, d in items:
        i = photo_id[p["file"]]
        objs = ", ".join(f"{o['count']}x {o['type']}" + (f" ({o['note']})" if o.get("note") else "") for o in d["objects"])
        lines.append(f"{i} {p['time'].strftime('%H:%M')} [{d['shot_type']}, visibility {d['venue_visibility']}]: "
                     f"{d['caption']} People: {who(p, d, faces[i], names)}. Setting: {d['setting']} Ground: {d['ground']}. "
                     f"Objects: {objs or 'none'}.")
    parts.append({"text": "Descriptions of all photos at this place:\n" + "\n".join(lines)})
    osm = osm or {"candidates": []}
    cands = "\n".join(f"- {c['name']} ({c['kind']}, {c['dist_m']} m away)" for c in osm["candidates"]) or "- (nothing named nearby)"
    parts.append({"text": f"Map lookup at the photos' GPS:\n{cands}\nStreet: {osm.get('street') or 'unknown'}. "
                          f"Area: {osm.get('area') or 'unknown'}.\n\nBuild the venue layout."})
    ids = [photo_id[p["file"]] for p, _ in items]
    osm_names = [c["name"] for c in osm["candidates"]]
    data, meta = generate_json(MODEL, system_prompt(), parts, schema(ids, sorted(names.values()), osm_names), thinking=thinking)
    meta["images"] = [photo_id[p["file"]] for p, _ in chosen]
    return data, meta
