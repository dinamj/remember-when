"""Venue call experiment: photos of a venue -> layout JSON for the scene kit.

Sends the photos to one or more Gemini models with the same prompt and JSON schema,
then writes one layout file per model:

    python3 pipeline/venue_call.py --models gemini-4-neon,gemini-4-carbon \
        --out out/venue-call photos/*.jpg

Reads GEMINI_API_KEY from .env in the repo root. Standard library only.
"""
import argparse
import base64
import concurrent.futures
import json
import mimetypes
import pathlib
import re
import sys
import time
import urllib.error
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
API = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"

# ------------------------------------------------------------------ catalog
# The prop types the scene kit can build, with what each one means.
CATALOG = {
    "block": "A box: stage tiers, podiums, platforms, crates, counters, any solid block. "
             "size = [width, height, depth] in m. Give it an id if something stands on it.",
    "seatBlock": "Rows of identical chairs (audience seating). at = centre of the block. "
                 "cols = chairs per row, rows = number of rows, pitch = [chair spacing, row spacing] in m. "
                 "rot = the direction the seated people face. seated = 'all' if the seats are mostly "
                 "occupied in the photos, else 'none'. Needs an id.",
    "chair": "A single loose chair.",
    "personStanding": "A standing person who is not seated (filler, no name). Use pose, holding and clothes.",
    "lectern": "A speaker's desk / podium with a microphone.",
    "screen": "A big display on a floor stand. size = [display width, display height] in m. "
              "slide = {title, subtitle} with the text visible on it, if any.",
    "speakerColumn": "A tall column loudspeaker on a bass box (PA speaker).",
    "sofa": "A sofa or couch. size = [width, depth] in m. color = upholstery colour.",
    "loungeChair": "A small upholstered armchair / shell chair. color = upholstery colour.",
    "table": "A table. shape 'rect' with size = [width, depth], or 'round' with size = [radius]. height in m.",
    "sideTable": "A small round side or coffee table (about 0.5 m high).",
    "highTable": "A standing-height bar table (about 1.05 m high). size = [width, depth].",
    "laptop": "An open laptop, usually on a table (use 'on').",
    "plant": "A potted plant. size = [scale], 1 is about 1.5 m tall.",
    "signStand": "A small sign or QR code panel on a pole.",
}

# Fields per type that the converter passes on; everything else is dropped.
POSES = ["relaxed", "present", "chat"]


def load_env():
    env = {}
    for line in (ROOT / ".env").read_text().splitlines():
        m = re.match(r"\s*([A-Z0-9_]+)\s*=\s*(.*)\s*$", line)
        if m:
            env[m.group(1)] = m.group(2).strip().strip('"').strip("'")
    return env


def load_palette():
    """Master palette names, hex and typical use, read from shared/palette.js. Without violet (app UI only)."""
    src = (ROOT / "shared/palette.js").read_text()
    out = []
    for name, hexv, note in re.findall(r"^\s*(\w+):\s*0x([0-9a-fA-F]{6}),\s*(?://\s*(.*))?$", src, re.M):
        if name == "violet":
            continue
        out.append((name, "#" + hexv.lower(), (note or "").replace("(new)", "").strip()))
    return out


# ------------------------------------------------------------------ schema
def build_schema(colors, photo_ids):
    num = {"type": "number"}
    xz = {"type": "array", "items": num, "minItems": 2, "maxItems": 2}
    color = {"type": "string", "enum": colors}
    prop = {
        "type": "object",
        "properties": {
            # evidence first, so the model commits to what it saw before guessing numbers
            "type": {"type": "string", "enum": list(CATALOG)},
            "seen_in": {"type": "array", "items": {"type": "string", "enum": photo_ids}},
            "note": {"type": "string", "description": "What the real object is, in a few words."},
            "id": {"type": "string"},
            "at": xz,
            "rot": {"type": "number", "description": "Degrees. 0 = front faces +z (south), 90 = faces +x (east), 180 = faces north."},
            "on": {"type": "string", "description": "id of a block or table this stands on."},
            "size": {"type": "array", "items": num, "minItems": 1, "maxItems": 3},
            "height": num,
            "shape": {"type": "string", "enum": ["rect", "round"]},
            "color": color,
            "cols": {"type": "integer"},
            "rows": {"type": "integer"},
            "pitch": {"type": "array", "items": num, "minItems": 2, "maxItems": 2},
            "seated": {"type": "string", "enum": ["all", "none"]},
            "slide": {"type": "object", "properties": {"title": {"type": "string"}, "subtitle": {"type": "string"}}},
            "pose": {"type": "string", "enum": POSES},
            "holding": {"type": "string", "enum": ["none", "drink", "snack"]},
            "shirt": color, "legs": color,
            "skin": {"type": "string", "enum": ["skin1", "skin2", "skin3", "skin4"]},
            "hair": {"type": "string", "enum": ["short", "long", "none"]},
            "hairColor": color,
            "confidence": {"type": "number", "minimum": 0, "maximum": 1},
        },
        "required": ["type", "seen_in", "at"],
    }
    return {
        "type": "object",
        "properties": {
            "observations": {"type": "string", "description": "Short notes: the room, its layout, what each photo shows and from where."},
            "venue": {
                "type": "object",
                "properties": {
                    "kind": {"type": "string"},
                    "indoor": {"type": "boolean"},
                    "floor_color": color,
                },
                "required": ["kind", "indoor"],
            },
            "reference_photo": {"type": "string", "enum": photo_ids},
            "plinth": {
                "type": "object",
                "properties": {"size": {"type": "array", "items": {"type": "number", "minimum": 8, "maximum": 24}, "minItems": 2, "maxItems": 2}},
                "required": ["size"],
            },
            "props": {"type": "array", "items": prop},
            "photos": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "id": {"type": "string", "enum": photo_ids},
                        "camera_at": xz,
                        "looking_at": {"type": "string"},
                    },
                    "required": ["id", "camera_at"],
                },
            },
        },
        "required": ["observations", "venue", "reference_photo", "plinth", "props", "photos"],
    }


# ------------------------------------------------------------------ prompt
def build_prompt(palette):
    cat = "\n".join(f"- {k}: {v}" for k, v in CATALOG.items())
    pal = "\n".join(f"- {n} ({h}){': ' + note if note else ''}" for n, h, note in palette)
    return f"""You rebuild a real venue as a miniature clay diorama from a few photos.

The diorama is a flat square plinth with simple props on it. It is shown from above by an orbiting camera.
It does not need to be exact; it should be recognisable to someone who was there.

RULES
- Ground level only: no walls, no ceilings, no galleries, no hanging lights, no wall art, no glass rooms.
  The room ends at the edge of the plinth. Keep only what stands on the floor.
- Use only the prop types listed below. If an object has no matching type, use the closest one,
  or a 'block' with its size and colour. Skip small clutter.
- One real object is one prop, however many photos show it. List every photo it appears in, in seen_in.
- Fewer, well-placed props beat many uncertain ones. Leave out anything below confidence 0.4.
- Do not output any people except a few standing people (personStanding) where the photos show
  people standing around. Seated audiences come from seatBlock seated='all'.

COORDINATES
- Metres. The plinth is centred on (0, 0). x points east, z points south. at = [x, z] of the prop's centre.
- First choose reference_photo: the photo that shows most of the venue. Its camera looks north (towards -z).
  So in that photo, things further away have smaller z, and things on the right have larger x.
- Place the other photos' contents consistently with it. Estimate where each photo was taken from (camera_at).
- rot in degrees: 0 = the prop's front faces +z (south), 90 = faces +x (east), 180 = faces north, -90 = faces west.
  For seatBlock, rot is the direction the seated people look.
- Scale anchors: a chair seat is 0.45 m high and about 0.5 m wide, a table 0.75 m high, a person 1.7 m,
  a door 2.1 m, a stage step about 0.2-0.4 m.
- plinth.size = [width, depth]: just big enough for everything you place, plus about 1 m margin.
- 'on': a prop standing on a block or table gets on = that prop's id, and the same at as where it stands.

PROP TYPES
{cat}

COLOURS (use these names only; pick the closest)
{pal}

Return JSON that matches the schema. Write 'observations' first."""


def image_parts(paths):
    parts, ids = [], []
    for i, p in enumerate(paths, 1):
        pid = f"p{i}"
        ids.append(pid)
        mime = mimetypes.guess_type(p.name)[0] or "image/jpeg"
        if p.suffix.lower() == ".webp":
            mime = "image/webp"
        parts.append({"text": f"Photo {pid} ({p.name}):"})
        parts.append({"inline_data": {"mime_type": mime, "data": base64.b64encode(p.read_bytes()).decode()}})
    return parts, ids


# ------------------------------------------------------------------ call
def call(label, key, prompt, parts, schema, thinking):
    # label is "model" or "model@thinkingLevel"; the part after @ overrides --thinking
    model, _, level = label.partition("@")
    thinking = level or thinking
    body = {
        "system_instruction": {"parts": [{"text": prompt}]},
        "contents": [{"role": "user", "parts": parts + [{"text": "Build the venue layout from these photos."}]}],
        "generationConfig": {
            "responseMimeType": "application/json",
            "responseJsonSchema": schema,
            # thinking tokens count against this limit; Carbon hit the default with thinking on high
            "maxOutputTokens": 65536,
        },
    }
    if thinking:
        body["generationConfig"]["thinkingConfig"] = {"thinkingLevel": thinking}
    req = urllib.request.Request(
        API.format(model=model), data=json.dumps(body).encode(), method="POST",
        headers={"Content-Type": "application/json", "x-goog-api-key": key},
    )
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=1200) as r:
            resp = json.load(r)
    except urllib.error.HTTPError as e:
        return {"model": label, "error": f"HTTP {e.code}: {e.read().decode()[:800]}", "seconds": round(time.time() - t0, 1)}
    secs = round(time.time() - t0, 1)
    cand = (resp.get("candidates") or [{}])[0]
    text = "".join(p.get("text", "") for p in cand.get("content", {}).get("parts", []) if not p.get("thought"))
    try:
        data = json.loads(text)
    except json.JSONDecodeError as e:
        return {"model": label, "error": f"bad JSON: {e}", "raw": text[:2000], "seconds": secs,
                "finish": cand.get("finishReason")}
    return {"model": label, "thinking": thinking, "data": data, "seconds": secs, "usage": resp.get("usageMetadata", {}),
            "finish": cand.get("finishReason")}


# ------------------------------------------------------------------ convert to the Delta LAYOUT
def to_layout(res, photo_names):
    d = res["data"]
    ids = {p.get("id") for p in d["props"] if p.get("id")}
    props, dropped = [], []
    for p in d["props"]:
        if p.get("confidence") is not None and p["confidence"] < 0.4:
            dropped.append((p.get("type"), "low confidence")); continue
        if p.get("on") and p["on"] not in ids:
            dropped.append((p.get("type"), f"unknown on={p['on']}")); continue
        if p["type"] == "seatBlock" and not (p.get("id") and p.get("cols") and p.get("rows")):
            dropped.append(("seatBlock", "missing id/cols/rows")); continue
        if p["type"] == "block" and len(p.get("size") or []) != 3:
            dropped.append(("block", "size needs 3 numbers")); continue
        q = {k: v for k, v in p.items() if k not in ("seen_in", "note", "confidence")}
        size = q.get("size")
        # per-type size conventions of the Delta PROPS builders
        if q["type"] in ("plant",) and size:
            q["size"] = size[0]
        if q["type"] in ("sideTable",) or (q["type"] == "table" and q.get("shape") == "round"):
            if size: q["size"] = size[0]
        if q["type"] in ("table", "highTable", "sofa", "screen") and isinstance(size, list) and len(size) == 1:
            q.pop("size")
        if q.get("holding") == "none":
            q.pop("holding")
        if q["type"] in ("personStanding",):
            q.pop("name", None)
        props.append(q)
    # build() runs in order, so a prop's 'on' target has to come before it
    by_id = {q["id"]: q for q in props if q.get("id")}
    def depth(q, seen=()):
        t = q.get("on")
        if not t or t not in by_id or t in seen:
            return 0
        return 1 + depth(by_id[t], seen + (t,))
    props.sort(key=depth)
    layout = {
        "venue": d["venue"].get("kind"),
        "plinth": {"size": d["plinth"]["size"]},
        "props": props,
        "photos": [{"at": ph["camera_at"], "h": 2.2} for ph in d["photos"]],
        "_meta": {
            "model": res["model"], "thinking": res.get("thinking"), "seconds": res["seconds"], "finish": res.get("finish"),
            "usage": res.get("usage"), "reference_photo": d.get("reference_photo"),
            "photos": {f"p{i}": n for i, n in enumerate(photo_names, 1)},
            "floor_color": d["venue"].get("floor_color"),
            "observations": d.get("observations"), "dropped": dropped,
            "raw_props": d["props"], "raw_photos": d["photos"],
        },
    }
    return layout


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("photos", nargs="+")
    ap.add_argument("--models", default="gemini-4-neon", help="comma-separated; model@level sets the thinking level per run")
    ap.add_argument("--thinking", default="low", help="thinkingLevel, or '' to omit")
    ap.add_argument("--out", default=str(ROOT / "out/venue-call"))
    a = ap.parse_args()

    key = load_env().get("GEMINI_API_KEY")
    if not key:
        sys.exit("GEMINI_API_KEY missing in .env")
    paths = [pathlib.Path(p) for p in a.photos]
    palette = load_palette()
    parts, ids = image_parts(paths)
    schema = build_schema([n for n, _, _ in palette], ids)
    prompt = build_prompt(palette)
    out = pathlib.Path(a.out); out.mkdir(parents=True, exist_ok=True)
    (out / "_prompt.txt").write_text(prompt)
    (out / "_schema.json").write_text(json.dumps(schema, indent=1))

    models = [m.strip() for m in a.models.split(",") if m.strip()]
    with concurrent.futures.ThreadPoolExecutor(len(models)) as ex:
        futs = {ex.submit(call, m, key, prompt, parts, schema, a.thinking or None): m for m in models}
        for f in concurrent.futures.as_completed(futs):
            res = f.result()
            m = res["model"]
            if "error" in res:
                print(f"{m}: FAILED after {res['seconds']}s: {res['error']}")
                (out / f"{m}.error.json").write_text(json.dumps(res, indent=1))
                continue
            layout = to_layout(res, [p.name for p in paths])
            (out / f"{m}.json").write_text(json.dumps(layout, indent=1))
            u = res.get("usage", {})
            print(f"{m}: {res['seconds']}s, {len(layout['props'])} props "
                  f"({len(layout['_meta']['dropped'])} dropped), tokens in {u.get('promptTokenCount')} "
                  f"out {u.get('candidatesTokenCount')} thinking {u.get('thoughtsTokenCount')}")


if __name__ == "__main__":
    main()
