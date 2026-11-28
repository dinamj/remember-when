"""Step 6a: one short narrator line per trip between places, in the episode's genre. One small Neon call per genre.

    .venv/bin/python backend/cli.py trips testdata/berlin-day --genre nature

Why a call of its own, not part of the script ("trips between places could get a narrator voice"): a
change to the script prompt would rewrite every line of every cached script, and every changed line is voiced again
(about 3,300 Gradium credits a day). This call leaves the script and its clips cached; only the new trip lines are
voiced (a few hundred credits). The lines stay short (8-12 words), so the trip doesn't get longer: the player stretches a
trip only when its clip speaks longer than the trip animation.

Writes <day>/out/trips/<genre>.json (a readable copy). The cache is <day>/out/trips/cache/<genre>.<key>.json, keyed by
everything the call is made from (inputs: the trips with their places, times and photos on the way, the script's lines
around each trip, the people, genre, model, VERSION). A changed script or route makes new trip lines; nothing else does.
"""
import json
import pathlib

from . import script
from .gemini import PaidCallBlocked, generate_json
from .keys import key_of
from .route import plan_day
from .script import GENRES, copy_if_changed

MODEL = "gemini-4-neon"
VERSION = 1   # part of the cache key (the prompt text isn't): bump it when a prompt change should redo every day's lines
MAX_WORDS = 14   # longer lines are kept, but listed in "problems"
CHARS_PER_TRIP = 70   # estimate of a line's length (voice credits) before it's written: 8-12 words

SYSTEM = """You write one short narrator line for each trip between two places in a short episode that replays a
group's day from their photos. While the line is spoken, the map shows the group travelling along the route.

RULES
- One line per trip, 8-12 words. Spoken aloud: no emoji, no stage directions, no quotation marks.
- It bridges the place they leave and the place they reach. Don't repeat what the next place's intro says.
- Use only facts from the data: the places, the time it took, the distance, the photos taken on the way, the running gags.
  Never invent events, food, people or places. Nobody knows how they travelled (on foot, by bike, train or car): don't
  say or hint at it.
- Like the rest of the episode, land a small joke at the end of the line.
- Use the people's names and only the pronouns given for them; never guess pronouns from a name.
- Sound like the rest of the episode: the same narrator, the same genre.

GENRE
{genre}"""


def schema(n):
    return {"type": "object", "properties": {
        "trips": {"type": "array", "description": "One entry per trip, in the given order.", "items": {"type": "object", "properties": {
            "trip": {"type": "integer", "enum": list(range(1, n + 1))},
            "line": {"type": "string"}}, "required": ["trip", "line"]}},
    }, "required": ["trips"]}


def hhmm(t):
    return t[11:16] if len(t) > 5 else t


def inputs(day, genre, text=None):
    """What the trip lines of one genre are made from, for the day as it is now: day.json, the routes (out/route.json)
    and the Neon script cached for the current day text (text: script.day_text(day)[0], if at hand). None when there
    is no script yet or no trip. Returns {travels, lines, file}; file is where the lines for exactly these inputs are
    cached."""
    day = pathlib.Path(day)
    out = day / "out"
    sf = script.cache_file(day, genre, "neon", text)
    if not sf.exists():
        return None
    sc = json.loads(sf.read_text())["data"]
    d = json.loads((out / "day.json").read_text())
    travels = plan_day(d["places"], out / "route.json", photos=d["photos"])
    if not travels:
        return None
    names, pron = d["people"], d.get("pronouns", {})
    places = {p["id"]: p for p in d["places"]}
    chapters = {c["place"]: c for c in sc["chapters"]}
    captions = {p["id"]: (p.get("description") or {}).get("caption") for p in d["photos"]}
    lines = ["People: " + ", ".join(f"{v} ({pron[k]})" if k in pron else v for k, v in names.items()) + ".",
             "Running gags: " + "; ".join(g["gag"] for g in sc.get("running_gags", [])) + ".",
             f"The episode opens: {sc['cold_open']}", "Trips:"]
    for i, t in enumerate(travels, 1):
        a, b = places[t["from"]], places[t["to"]]
        ca, cb = chapters.get(t["from"], {}), chapters.get(t["to"], {})
        last = (ca.get("stops") or [{}])[-1].get("line", "")
        way = [captions[p["id"]] for p in d["photos"] if p.get("on_the_way") == [t["from"], t["to"]] and captions.get(p["id"])]
        lines.append(f"{i}. From {a.get('label') or a.get('name')} to {b.get('label') or b.get('name')}: leaves {hhmm(t['depart'])}, "
                     f"arrives {hhmm(t['arrive'])}, {t['m'] / 1000:.1f} km.")
        lines.append(f"   The last line before it: {last}")
        lines.append(f"   The next place's intro: {cb.get('intro', '')}")
        if way:
            lines.append("   Photos on the way: " + " | ".join(way))
    key = key_of({"v": VERSION, "model": MODEL, "genre": genre, "lines": lines})
    return {"travels": travels, "lines": lines, "file": out / "trips" / "cache" / f"{genre}.{key}.json"}


def cached(day, genre, text=None):
    """The cached trip lines for the day as it is now: [str or None] per trip, or None (not written yet, or no trips)."""
    inp = inputs(day, genre, text)
    if not inp or not inp["file"].exists():
        return None
    return json.loads(inp["file"].read_text())["lines"]


def todo(day, genre, text=None):
    """Whether this genre's trip lines would need a call: (calls, trips) for the estimate. With no script yet the
    trips aren't known: (1, None)."""
    inp = inputs(day, genre, text)
    if inp is None:
        return (1, None) if not script.cache_file(day, genre, "neon", text).exists() else (0, 0)
    return (0 if inp["file"].exists() else 1), len(inp["travels"])


def write(day, genre, redo=False):
    """The trip lines of one genre, cached. Returns {lines, cached, cost, problems} (lines: one per trip, None where
    the model wrote none), or None when there is no trip."""
    day = pathlib.Path(day)
    inp = inputs(day, genre)
    if inp is None:
        return None
    f, readable = inp["file"], day / "out" / "trips" / f"{genre}.json"
    if f.exists() and not redo:
        copy_if_changed(f, readable)
        return {**json.loads(f.read_text()), "cached": True, "cost": 0.0}
    n = len(inp["travels"])
    label, style = GENRES[genre]
    data, meta = generate_json(MODEL, SYSTEM.format(genre=f"{label}. {style}"), [{"text": "\n".join(inp["lines"])}],
                               schema(n), thinking="low")
    lines, problems = [None] * n, []
    for t in data["trips"]:
        i = t["trip"] - 1
        text = " ".join(t["line"].split())
        if not 0 <= i < n or lines[i] is not None or not text:
            problems.append(f"bad or repeated trip {t['trip']}"); continue
        if len(text.split()) > MAX_WORDS:
            problems.append(f"trip {t['trip']}: {len(text.split())} words")
        lines[i] = text
    problems += [f"no line for trip {i + 1}" for i, x in enumerate(lines) if x is None]
    res = {"genre": genre, "model": MODEL, "lines": lines, "data": data, "meta": meta, "problems": problems}
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(res, indent=1, ensure_ascii=False))
    copy_if_changed(f, readable)
    return {**res, "cached": False, "cost": meta["cost"]}


def run(day, genre, on_step=None, redo=False):
    """The build's trips step for one genre. A failed call doesn't fail the build: the trips keep the player's own text
    ("10:42. On to ..."), silent. A blocked paid call raises."""
    def step(status, **info):
        if on_step:
            on_step("trips", status, info)

    inp = inputs(day, genre)
    if inp is None:
        step("done", detail="no trips", cached=True)
        return None
    hit = inp["file"].exists() and not redo
    step("running", detail="cached" if hit else "1 call")
    try:
        res = write(day, genre, redo)
    except Exception as exc:
        if isinstance(exc, PaidCallBlocked):
            raise
        step("done", detail=f"failed: {str(exc)[:200]}", cached=False)
        print("[trips] failed:", exc, flush=True)
        return None
    detail = f"{sum(x is not None for x in res['lines'])} lines" + (" · cached" if res["cached"] else "")
    if res["problems"]:
        detail += " · " + "; ".join(res["problems"])
    step("done", detail=detail, cost=res["cost"], cached=res["cached"])
    return res
