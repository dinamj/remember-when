"""Step 4b, the visual review: each place's built scene is rendered (render.py:
the app's scene kit in headless Chromium), and Gemini Neon compares the screenshots with the real photos of the place
and returns patches (move, rotate, resize, recolor, remove or add a prop by id). Code applies them, runs the placement
fixes again (placement.py) and renders the result for a second round. At most ROUNDS rounds; it stops when the
reviewer returns no patches.

Cached in <day>/out/review/<key>.json with every round's answer, keyed by the venue result it reviews (cache_key):
a rebuild from the cache applies the same patches without rendering or calling, so it stays byte-identical, and it
works where nothing can render (Cloud Run). Code changes to the layout (to_layout, the placement rules) keep the
cached review; bump VERSION to redo them all. The screenshots of each round are kept next to it
(out/review/<key>/r1-top.jpg ...) to look at, never read back.

Without a renderer and without a cached review the step skips: the layouts stay as the venue call and the placement
fixes made them."""
import base64
import copy
import json

from . import placement, render
from .catalog import CATALOG, load_palette, prompt_list
from .gemini import generate_json, image_part
from .keys import key_of

MODEL = "gemini-4-neon"
VERSION = 1      # part of the cache key: bump it when a prompt or schema change should redo every cached review
ROUNDS = 2       # at most, per place
MAX_PHOTOS = 6   # real photos of the place sent along (the venue call's first images, which cover it best)
MAX_PATCHES = 10
OPS = ["move", "rotate", "resize", "recolor", "remove", "add"]
SCALAR_SIZE = {"plant", "sideTable"}   # the kit takes a number for these (and for a round table)


def cache_key(venue_key, venue_data):
    """The review's input: the venue result it reviews (its own key and the stored result, so a redone venue call
    with the same input gets a new review)."""
    return key_of({"v": VERSION, "model": MODEL, "venue_key": venue_key, "venue": venue_data})


def cache_file(out, key):
    return out / "review" / f"{key}.json"


def layout_text(layout):
    """What the reviewer reads about the layout: plinth, edges, props and the group, without the build's notes."""
    keep = {k: layout[k] for k in ("venue", "plinth", "edges", "props") if k in layout}
    keep["people"] = [{k: f[k] for k in ("name", "doing", "pose", "prop", "at") if k in f} for f in layout.get("people", [])]
    return json.dumps(keep, ensure_ascii=False, separators=(",", ":"))


def schema():
    num = {"type": "number"}
    colors = [n for n, _, _ in load_palette()]
    patch = {"type": "object", "properties": {
        "op": {"type": "string", "enum": OPS},
        "id": {"type": "string", "description": "The prop's id; for add, a new unique id."},
        "reason": {"type": "string", "description": "What is wrong, as seen in the screenshots or photos, a few words."},
        "at": {"type": "array", "items": num, "minItems": 2, "maxItems": 2, "description": "move, add: the new [x, z]."},
        "rot": {"type": "number", "description": "rotate, add: degrees, as in the layout."},
        "size": {"type": "array", "items": num, "minItems": 1, "maxItems": 3, "description": "resize, add: as in PROP TYPES."},
        "color": {"type": "string", "enum": colors},
        "type": {"type": "string", "enum": list(CATALOG), "description": "add only."},
        "on": {"type": "string", "description": "add only: the id of the prop it stands on, or ''."},
    }, "required": ["op", "id", "reason"]}
    return {"type": "object", "properties": {
        "observations": {"type": "string", "description": "Compare the screenshots with the photos first: what matches, what is clearly wrong."},
        "patches": {"type": "array", "items": patch, "maxItems": MAX_PATCHES},
    }, "required": ["observations", "patches"]}


def system_prompt():
    pal = ", ".join(n for n, _, _ in load_palette())
    return f"""You check a miniature clay diorama of a real place, which code built from a layout JSON. You get screenshots
of the built scene, real photos of the place and the layout. Return patches that fix clear mistakes, or none.

WHAT TO FIX (only what someone who was there would notice)
- Props sticking through each other, half inside another prop, floating, or hanging over the plinth's edge.
- A big object from the photos that is missing, or one in the scene that isn't in the photos.
- Things clearly at the wrong place or facing the wrong way compared with the photos (a seat facing away from its
  table, a bench backwards, the layout mirrored), clearly wrong colours or sizes of big objects.
- Don't restyle a scene that is recognisable and has no clear mistakes: return no patches then. Fewer, surer patches
  beat many small ones. Nudges under 0.3 m are not worth a patch. At most {MAX_PATCHES}.

RULES OF THE DIORAMA (don't fight them)
- Ground level only: no walls, ceilings or anything hanging. Far-away things (other shore, distant streets) are plinth edges, not props.
- The trees, bushes and the strip along an edge marked 'tree line', 'street', 'building front' or 'fence or hedge' come
  from the plinth's edges, not from props: you can't move them.
- The figures are the group, placed by code: you can't patch people. A seated person sits on the seat or table chair
  of their 'prop'; moving that prop moves them along. Props with 'on' stand on that prop and move with it.
- No photo markers or name tags are drawn.

COORDINATES (as in the layout)
- Metres, plinth centred on (0, 0). x points east, z points south. at = [x, z] of the prop's centre.
- In the top view north is up, east is right, z grows downwards; the grid is 1 m, labelled every 2 m. Prop ids and
  people's names are written on it.
- rot in degrees: 0 = front faces +z (south), 90 = east, 180 = north, -90 = west.

PATCHES
- move: id, at. rotate: id, rot. resize: id, size. recolor: id, color. remove: id (not a prop someone sits or stands
  on, or one with something on it). add: a new id, type, at, rot, and size, color, on where they matter.

PROP TYPES
{prompt_list()}

COLOURS: {pal}

Write 'observations' first."""


def call(layout, views, photos, notes=()):
    """One review round. views: render.render() output; photos: [(id, path)] of real photos. Returns (data, meta)."""
    parts = []
    for v in views:
        parts += [{"text": f"Screenshot of the built scene, {v['label']}:"},
                  {"inline_data": {"mime_type": "image/jpeg", "data": base64.b64encode(v["jpeg"]).decode()}}]
    for i, path in photos:
        parts += [{"text": f"Real photo {i} of the place:"}, image_part(path)]
    text = "The layout the scene was built from:\n" + layout_text(layout)
    if notes:
        text += "\n\nAlready fixed by code before these screenshots:\n" + "\n".join(f"- {n}" for n in notes)
    parts.append({"text": text + "\n\nReview the scene."})
    return generate_json(MODEL, system_prompt(), parts, schema(), thinking="low")


def apply(layout, patches):
    """Applies the patches to the layout in place (props and the people using them), then the placement fixes.
    Patches that don't fit (unknown id or type, a new id that exists, removing a prop in use, missing values) are
    skipped. Returns the log: one line per patch, plus the placement fixes."""
    props, people = layout["props"], layout.get("people", [])
    by_id = lambda i: next((q for q in props if q.get("id") == i), None)
    colors = {n for n, _, _ in load_palette()}
    log = []

    def riders(p):
        out, todo = [], [p["id"]]
        while todo:
            i = todo.pop()
            for q in props:
                if q.get("on") == i and q not in out:
                    out.append(q); todo.append(q.get("id"))
        return out

    def size_of(t, shape, s):
        s = [float(x) for x in s if isinstance(x, (int, float)) and 0.05 <= x <= 30]
        if not s:
            return None
        return s[0] if t in SCALAR_SIZE or (t == "table" and shape == "round") else s

    def xz(v):
        return [round(float(v[0]), 2), round(float(v[1]), 2)] if isinstance(v, list) and len(v) == 2 else None

    for pt in patches[:MAX_PATCHES]:
        op, i, why = pt.get("op"), pt.get("id"), pt.get("reason", "")
        p = by_id(i)
        if op != "add" and p is None:
            log.append(f"skipped {op} {i}: no such prop"); continue
        if op == "move" and xz(pt.get("at")):
            at = xz(pt["at"]); dx, dz = at[0] - p["at"][0], at[1] - p["at"][1]
            moved = {i} | {q.get("id") for q in riders(p)}
            for q in [p] + riders(p):
                q["at"] = [round(q["at"][0] + dx, 2), round(q["at"][1] + dz, 2)]
            for f in people:
                if f.get("prop") in moved:
                    f["at"] = [round(f["at"][0] + dx, 2), round(f["at"][1] + dz, 2)]
            log.append(f"moved {i} by [{dx:.2f}, {dz:.2f}]: {why}")
        elif op == "rotate" and isinstance(pt.get("rot"), (int, float)):
            p["rot"] = round(float(pt["rot"]))
            log.append(f"turned {i} to {p['rot']} degrees: {why}")
        elif op == "resize" and isinstance(pt.get("size"), list) and size_of(p["type"], p.get("shape"), pt["size"]) is not None:
            p["size"] = size_of(p["type"], p.get("shape"), pt["size"])
            log.append(f"resized {i} to {p['size']}: {why}")
        elif op == "recolor" and pt.get("color") in colors:
            p["color"] = pt["color"]
            log.append(f"recoloured {i} {p['color']}: {why}")
        elif op == "remove":
            if riders(p) or any(f.get("prop") == i for f in people):
                log.append(f"kept {i}: something stands on it or someone uses it"); continue
            props.remove(p)
            log.append(f"removed {i}: {why}")
        elif op == "add" and pt.get("type") in CATALOG and xz(pt.get("at")) and i and by_id(i) is None:
            q = {"type": pt["type"], "id": i, "at": xz(pt["at"]), "rot": round(float(pt.get("rot") or 0))}
            if pt.get("on"):
                if by_id(pt["on"]) is None:
                    log.append(f"skipped add {i}: no prop {pt['on']} to stand on"); continue
                q["on"] = pt["on"]
            if isinstance(pt.get("size"), list) and size_of(q["type"], None, pt["size"]) is not None:
                q["size"] = size_of(q["type"], None, pt["size"])
            if pt.get("color") in colors:
                q["color"] = pt["color"]
            props.append(q)
            log.append(f"added {i} ({q['type']}) at {q['at']}: {why}")
        else:
            log.append(f"skipped {op} {i}: missing or wrong values")
    log += [f"then {m}" for m in placement.fix(props, people, layout["plinth"]["size"])]
    return log


def review(out, key, layout, photos, redo=False):
    """The review of one place: (rounds, cost, status). rounds: the patch lists of each round, for apply_rounds on
    every layout of the place (layout itself isn't changed: the rounds run on a copy, so a cached and a fresh review
    give the same layouts). status: 'cached', 'reviewed', or why it skipped ('no renderer: ...'). photos: [(id, path)]
    of real photos. Raises gemini.PaidCallBlocked while paid calls are blocked and the review isn't cached."""
    f = cache_file(out, key)
    if f.exists() and not redo:
        return [r["data"]["patches"] for r in json.loads(f.read_text())["rounds"]], 0.0, "cached"
    why = render.available()
    if why:
        return [], 0.0, f"no renderer: {why}"
    layout = copy.deepcopy(layout)
    shots = out / "review" / key
    shots.mkdir(parents=True, exist_ok=True)
    record, cost, notes = [], 0.0, list(layout.get("_meta", {}).get("placement", []))
    for n in range(1, ROUNDS + 1):
        views = render.render(layout)
        for v in views:
            (shots / f"r{n}-{v['name']}.jpg").write_bytes(v["jpeg"])
        data, meta = call(layout, views, photos[:MAX_PHOTOS], notes)
        cost += meta["cost"]
        before = key_of(json.loads(layout_text(layout)))
        notes = apply(layout, data["patches"])
        record.append({"data": data, "meta": {**meta, "layout": before, "applied": notes}})
        if not data["patches"]:
            break
    else:   # the result of the last round, to look at
        for v in render.render(layout):
            (shots / f"final-{v['name']}.jpg").write_bytes(v["jpeg"])
    f.write_text(json.dumps({"rounds": record}, indent=1, ensure_ascii=False))
    return [r["data"]["patches"] for r in record], cost, "reviewed"


def apply_rounds(layout, rounds):
    """Every round's patches on a layout of the place, in order (apply); the log goes into layout['_meta']['review']."""
    log = [line for patches in rounds for line in apply(layout, patches)]
    if log:
        layout.setdefault("_meta", {})["review"] = log
    return log
