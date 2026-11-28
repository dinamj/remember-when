"""Step 3: one cheap Gemini call per photo. Returns the story fields (who does what) and the scene fields
(shot type, how much of the place is visible, objects as catalog types, clothes) in one JSON."""
import pathlib

from catalog import CATALOG, GROUND
from faces import where
from gemini import generate_json, image_part
from venue_call import load_palette

MODEL = "gemini-3.8-flash"

SYSTEM = """You describe one photo from a group's shared day for an app that replays the day.
The names of people in the photo come from face matching and are given to you with their position in the photo.
Use those names. Never guess the name of anyone else; call other people strangers. Never identify real people.
Be concrete and short. Write in plain English. Return JSON that matches the schema."""


def schema(names):
    colors = [n for n, _, _ in load_palette()]
    person = {"type": "object", "properties": {
        "name": {"type": "string", "enum": names},
        "doing": {"type": "string", "description": "What this person does, a few words."},
        "eating": {"type": "boolean"}, "drinking": {"type": "boolean"},
        "eyes_closed_or_looking_away": {"type": "boolean"},
        "shirt": {"type": "string", "enum": colors}, "legs": {"type": "string", "enum": colors},
    }, "required": ["name", "doing", "eating", "drinking", "eyes_closed_or_looking_away"]}
    obj = {"type": "object", "properties": {
        "type": {"type": "string", "enum": list(CATALOG)},
        "count": {"type": "integer", "minimum": 1},
        "note": {"type": "string", "description": "What the real object is, colour or material, a few words."},
    }, "required": ["type", "count"]}
    return {"type": "object", "properties": {
        "caption": {"type": "string", "description": "One neutral sentence: who does what, where."},
        "people": {"type": "array", "items": person, "description": "Only the named people given to you."},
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


def describe(day_dir, photo, faces, names_by_id, catalog_hint=True):
    """photo: dict with file, time, uploader. faces: rows from FaceMatcher.match."""
    known = [r for r in faces if r.get("person")]
    if known:
        lines = "\n".join(f"- {names_by_id[r['person']]}: face at {where(r['box'])}" + (" (probable match)" if r.get("match") == "probable" else "")
                          for r in known)
        who = f"Face matching found these people of the group:\n{lines}"
    else:
        who = "Face matching found nobody of the group in this photo."
    others = len(faces) - len(known)
    if others:
        who += f"\nIt also found {others} other face(s): strangers."
    text = (f"Photo taken {photo['time'].strftime('%H:%M')} by {names_by_id[photo['uploader']]}.\n{who}\n\n"
            f"Prop catalog for 'objects':\n" + "\n".join(f"- {k}" for k in CATALOG))
    names = sorted({names_by_id[r["person"]] for r in known}) or ["(none)"]
    return generate_json(MODEL, SYSTEM, [image_part(pathlib.Path(day_dir) / photo["file"]), {"text": text}], schema(names))
