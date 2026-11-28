"""Step 3: one cheap Gemini call per photo. Returns the story fields (who does what) and the scene fields
(shot type, how much of the place is visible, objects as catalog types, clothes) in one JSON.

Rounds (run_day.run): first the photos where face matching found someone
of the group, with the prompt as it always was. Then the photos where it found nobody (round 2), and those where the
first call saw more people than face matching found (round 3): they also get the outfits of the group members face
matching didn't find there (run_day.day_outfits), and the call may name one whose clothes clearly match exactly one of
them. Those people get "by": "clothes". Without outfits the second round's prompt is the first one's, unchanged."""
import collections
import pathlib

from .catalog import CATALOG, GROUND, load_palette
from .faces import where
from .gemini import generate_json, image_part

MODEL = "gemini-3.8-flash"

SYSTEM = """You describe one photo from a group's shared day for an app that replays the day.
The names of people in the photo come from face matching and are given to you with their position in the photo.
Use those names. Never guess the name of anyone else; call other people strangers. Never identify real people.
Be concrete and short. Write in plain English. Return JSON that matches the schema."""

# Round 2 with outfits: face matching found nobody of the group, so the call gets the clothes they wore that day instead.
SYSTEM_BY_CLOTHES = """You describe one photo from a group's shared day for an app that replays the day.
Face matching found nobody of the group in this photo, so you are given the clothes each member of the group wore that day.
Name a person in the photo as one of them only when their clothes clearly match that one listed outfit and no other listed
outfit. Everyone else is a stranger: never guess anyone else's name, never name someone from their face or looks, and never
identify real people. When in doubt, it is a stranger.
Be concrete and short. Write in plain English. Return JSON that matches the schema."""

# Round 3: face matching found some of the group; others of the group may be in the photo without a recognised face.
SYSTEM_FACES_AND_CLOTHES = """You describe one photo from a group's shared day for an app that replays the day.
Face matching recognised some people of the group in this photo; their names are given with the position of their face.
Others of the group may be in the photo too without a recognised face (seen from behind, turned away, small or far away),
so you are also given the clothes those others wore that day. Name such a person as one of them only when their clothes
clearly match that one listed outfit and no other listed outfit. Everyone else is a stranger: never guess anyone else's
name, never name someone from their face or looks, and never identify real people. When in doubt, it is a stranger.
Be concrete and short. Write in plain English. Return JSON that matches the schema."""


def outfit_text(outfits):
    """The outfit list as one line, e.g. 'Ben: leaf shirt, sand legs; Mia: honey shirt, sand legs' ('' for none).
    outfits: [(name, shirt, legs)] from run_day.day_outfits. A round-2 description records it (meta 'outfits')."""
    return "; ".join(f"{n}: {s} shirt, {l} legs" for n, s, l in outfits)


def keep_by_clothes(data, outfits, by_face=()):
    """The people a call with outfits named by their clothes, checked in code: kept only if the clothes it saw share at
    least shirt or legs with that person's outfit, aren't exactly another person's outfit, and only one person in the
    photo got that name; the others count as strangers. Each kept person gets "by": "clothes". outfits: all the day's
    outfits (also those of the people face matching found here), so a stranger dressed like them isn't named.
    by_face: the names face matching found here (round 3), kept as they are, once each."""
    worn = {n: (s, l) for n, s, l in outfits}
    times = collections.Counter(q["name"] for q in data.get("people", []))
    kept = []
    for q in data.get("people", []):
        if q["name"] in by_face:
            if not any(k["name"] == q["name"] for k in kept):
                kept.append(q)
            continue
        mine, seen = worn.get(q["name"]), (q.get("shirt"), q.get("legs"))
        if times[q["name"]] == 1 and mine and (seen[0] == mine[0] or seen[1] == mine[1]) \
                and not any(seen == o for n, o in worn.items() if n != q["name"]):
            kept.append({**q, "by": "clothes"})
    data["strangers"] = (data.get("strangers") or 0) + len(data.get("people", [])) - len(kept)
    data["people"] = kept
    return data


def schema(names, by_clothes=False):
    colors = [n for n, _, _ in load_palette()]
    person = {"type": "object", "properties": {
        "name": {"type": "string", "enum": names},
        "doing": {"type": "string", "description": "What this person does, a few words."},
        "eating": {"type": "boolean"}, "drinking": {"type": "boolean"},
        "eyes_closed_or_looking_away": {"type": "boolean"},
        "shirt": {"type": "string", "enum": colors}, "legs": {"type": "string", "enum": colors},
    }, "required": ["name", "doing", "eating", "drinking", "eyes_closed_or_looking_away"] + (["shirt", "legs"] if by_clothes else [])}
    obj = {"type": "object", "properties": {
        "type": {"type": "string", "enum": list(CATALOG)},
        "count": {"type": "integer", "minimum": 1},
        "note": {"type": "string", "description": "What the real object is, colour or material, a few words."},
    }, "required": ["type", "count"]}
    return {"type": "object", "properties": {
        "caption": {"type": "string", "description": "One neutral sentence: who does what, where."},
        "people": {"type": "array", "items": person, "description": "Only the named people given to you, and group members whose clothes clearly match one listed outfit and no other."
                   if by_clothes else "Only the named people given to you."},
        "strangers": {"type": "integer", "minimum": 0, "description": "How many other people are visible."},
        "shot_type": {"type": "string", "enum": ["wide", "medium", "closeup", "selfie", "group selfie", "food", "other"]},
        "venue_visibility": {"type": "integer", "minimum": 0, "maximum": 5,
                             "description": "How much of the place itself (layout, furniture, surroundings) is visible. 0 = none, 5 = an overview."},
        "indoor": {"type": "boolean"},
        "setting": {"type": "string", "description": "The place as seen in this photo: layout, furniture, surfaces, colours. Two or three sentences. Ignore walls and ceilings."},
        "ground": {"type": "string", "enum": GROUND},
        "objects": {"type": "array", "items": obj, "description": "Furniture and larger objects of the place, as catalog types. Skip small clutter and food."},
        "mood": {"type": "string", "enum": ["relaxed", "fun", "excited", "focused", "cosy", "silly", "calm"]},
        "funny_score": {"type": "integer", "minimum": 0, "maximum": 5},
    }, "required": ["caption", "people", "strangers", "shot_type", "venue_visibility", "indoor", "setting", "ground", "objects", "mood", "funny_score"]}


def describe(day_dir, photo, faces, names_by_id, outfits=(), check=None):
    """photo: dict with file, time, uploader. faces: rows from FaceMatcher.match. outfits: [(name, shirt, legs)] of the
    group members face matching didn't find here, for rounds 2 and 3 (run_day.day_outfits, run_day.third_round); empty:
    the prompt as it always was. check: all the day's outfits for the code check (keep_by_clothes), default outfits."""
    known = [r for r in faces if r.get("person")]
    by_clothes = bool(outfits)
    if known:
        lines = "\n".join(f"- {names_by_id[r['person']]}: face at {where(r['box'])}" + (" (probable match)" if r.get("match") == "probable" else "")
                          for r in known)
        who = f"Face matching found these people of the group:\n{lines}"
    else:
        who = "Face matching found nobody of the group in this photo."
    others = len(faces) - len(known)
    if others:
        who += f"\nIt also found {others} other face(s): " + ("not recognised." if by_clothes and known else "strangers.")
    if by_clothes:
        who += (("\n\nOthers of the group may be in the photo without a recognised face. They wore today"
                 if known else "\n\nToday the group wore")
                + " (seen in the photos where face matching recognised them):\n"
                + "\n".join(f"- {n}: {s} shirt, {l} legs" for n, s, l in outfits)
                + "\nSomeone whose clothes clearly match one of these outfits and no other may be named as that person; "
                  "say what they wear in 'shirt' and 'legs'. Everyone else is a stranger.")
    text = (f"Photo taken {photo['time'].strftime('%H:%M')} by {names_by_id[photo['uploader']]}.\n{who}\n\n"
            f"Prop catalog for 'objects':\n" + "\n".join(f"- {k}" for k in CATALOG))
    image = image_part(pathlib.Path(day_dir) / photo["file"])
    if by_clothes:
        face_names = {names_by_id[r["person"]] for r in known}
        names = sorted(face_names | {n for n, _, _ in outfits})
        data, meta = generate_json(MODEL, SYSTEM_FACES_AND_CLOTHES if known else SYSTEM_BY_CLOTHES, [image, {"text": text}],
                                   schema(names, by_clothes=True))
        return keep_by_clothes(data, check or outfits, face_names), meta
    names = sorted({names_by_id[r["person"]] for r in known}) or ["(none)"]
    return generate_json(MODEL, SYSTEM, [image, {"text": text}], schema(names))
