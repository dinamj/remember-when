"""Step 6: the award ceremony. Code computes every award in the catalog from <day>/out/day.json; one Neon call picks a
few that are eligible and writes the narration in the episode's genre.

    .venv/bin/python backend/cli.py awards testdata/berlin-day --genre all

Writes <day>/out/awards/<genre>.json and adds the ceremony to <day>/out/script/review.html. The cache is
<day>/out/awards/cache/<genre>.<key>.json, keyed by everything the call and the ranking are made from (inputs: the
award facts from day.json, the Neon script's running gags, genre, model, VERSION); <genre>.json is a readable copy.

Why code first: the winners and numbers must be right (they're about real people), so code decides who wins what and
the model only chooses which awards make the best show and writes the lines.
"""
import collections
import concurrent.futures
import datetime as dt
import json
import pathlib
import random
import re

from . import script
from .gemini import PaidCallBlocked, generate_json
from .keys import key_of
from .script import GENRES, copy_if_changed

MODEL = "gemini-4-neon"
VERSION = 1   # part of the cache key (the prompt text isn't): bump it when a prompt change should redo every ceremony
FOOD = re.compile(r"\beat|croissant|pastr|pretzel|hot dog|sausage|chips|sandwich|snack|bite", re.I)
DRINK = re.compile(r"coffee|drink|beer|wine|glass|sip", re.I)
GRILL = re.compile(r"grill|tongs|barbecue|bbq|sausages on", re.I)
STAGE = re.compile(r"stage|present|speak|microphone|pitch|lectern", re.I)


def minutes(t):
    return t.hour * 60 + t.minute


def hhmm(m):
    return f"{m // 60:02d}:{m % 60:02d}"


def facts(d):
    """Per-photo facts the awards are computed from. Faces and the per-photo call both count as 'in the photo'."""
    names = d["people"]
    by_name = {v: k for k, v in names.items()}
    rows = []
    for p in d["photos"]:
        desc = p.get("description") or {}
        acts = {by_name[q["name"]]: q for q in desc.get("people", []) if q["name"] in by_name}
        inside = set(acts) | {f["person"] for f in p["faces"] if f.get("person")}
        rows.append({"id": p["id"], "time": dt.datetime.fromisoformat(p["time"]), "place": p["place"], "by": p["uploader"],
                     "in": inside, "acts": acts, "analysed": bool(desc), "blurry": p.get("blurry"), "burst": p.get("burst"),
                     "burst_best": p.get("burst_best"), "shot": desc.get("shot_type"), "funny": desc.get("funny_score") or 0})
    return rows


def doing(r, pid):
    return (r["acts"].get(pid) or {}).get("doing", "")


def eats(r, pid):
    a = r["acts"].get(pid)
    return bool(a and (a.get("eating") or FOOD.search(a.get("doing", ""))))


def drinks(r, pid):
    a = r["acts"].get(pid)
    return bool(a and (a.get("drinking") or DRINK.search(a.get("doing", ""))))


# Each award: what it's for, how to score a person (higher wins), the minimum score, how to say the number, and which
# photos prove it. Scores use only data we have; a tie for first place makes the award ineligible.
def catalog(rows, people):
    ids = list(people)
    seen = {k: sorted((r["time"] for r in rows if k in r["in"] or r["by"] == k)) for k in ids}
    group = [r for r in rows if len(r["in"]) >= 3]
    day_start = min(r["time"] for r in rows)
    a = []

    def add(id_, name, for_, score, min_score, why, proof, bonus=False):
        a.append({"id": id_, "name": name, "for": for_, "score": score, "min": min_score, "why": why, "proof": proof, "bonus": bonus})

    in_photos = lambda k, cond=lambda r: True: [r for r in rows if k in r["in"] and cond(r)]
    add("snack", "Snack Star", "seen eating most often",
        lambda k: len([r for r in rows if eats(r, k)]), 2,
        lambda k, s: f"eating in {s} photos", lambda k: [r for r in rows if eats(r, k)])
    add("paparazzi", "Paparazzi Star", "took the most photos",
        lambda k: len([r for r in rows if r["by"] == k]), 5,
        lambda k, s: f"took {s} of {len(rows)} photos", lambda k: [r for r in rows if r["by"] == k and r["analysed"]])
    add("ghost", "Ghost Star", "the biggest gap between photos taken and photos they're in",
        lambda k: len([r for r in rows if r["by"] == k]) - len(in_photos(k)), 4,
        lambda k, s: f"took {len([r for r in rows if r['by'] == k])} photos, is in {len(in_photos(k))}",
        lambda k: [r for r in rows if r["by"] == k and r["analysed"]])
    add("blur", "Blur Star", "the most blurry shots",
        lambda k: len([r for r in rows if r["by"] == k and r["blurry"]]), 2,
        lambda k, s: f"{s} blurry photos", lambda k: [r for r in rows if r["by"] == k and r["blurry"]])
    add("retake", "Retake Star", "the most bursts of near-identical retakes",
        lambda k: len({r["burst"] for r in rows if r["by"] == k and r["burst"]}), 2,
        lambda k, s: f"{s} bursts, {len([r for r in rows if r['by'] == k and r['burst']])} near-identical shots",
        lambda k: [r for r in rows if r["by"] == k and r["burst_best"]])
    add("glue", "Glue Star", "in the most group photos (3 or more of the group)",
        lambda k: len([r for r in group if k in r["in"]]), 2,
        lambda k, s: f"in {s} group photos", lambda k: [r for r in group if k in r["in"]])
    add("late", "Late Arrival Star", "showed up last, long after the others",
        lambda k: minutes(seen[k][0]) - minutes(day_start) if seen[k] else 0, 90,
        lambda k, s: f"first in a photo at {seen[k][0]:%H:%M}, {s // 60} h {s % 60} min after the day's first photo",
        lambda k: sorted(in_photos(k), key=lambda r: r["time"])[:2])
    add("early", "Early Bird Star", "there first, well before the next person",
        lambda k: (sorted(minutes(seen[o][0]) for o in ids if o != k and seen[o])[0] - minutes(seen[k][0])) if seen[k] else 0, 3,
        lambda k, s: f"first photo at {seen[k][0]:%H:%M}, {s} min before anyone else",
        lambda k: [r for r in rows if r["by"] == k and r["analysed"]][:1])
    # photos only show when someone was seen, not when they left, so this is about the last photo, not the last to leave
    add("night", "Night Owl Star", "took or is in the day's last photo, well after everyone else's last one",
        lambda k: (minutes(seen[k][-1]) - max(minutes(seen[o][-1]) for o in ids if o != k and seen[o])) if seen[k] else 0, 30,
        lambda k, s: f"last photo at {seen[k][-1]:%H:%M}; nobody else has a photo after {hhmm(minutes(seen[k][-1]) - s)}", lambda k: [r for r in rows if (k in r["in"] or r["by"] == k) and r["analysed"]][-1:])
    add("main", "Main Character Star", "the most photos where they're the only one of the group",
        lambda k: len([r for r in rows if r["in"] == {k} and r["analysed"]]), 3,
        lambda k, s: f"alone in the frame {s} times", lambda k: [r for r in rows if r["in"] == {k} and r["analysed"]])
    add("selfie", "Selfie Star", "took the most selfies",
        lambda k: len([r for r in rows if r["by"] == k and r["shot"] in ("selfie", "group selfie")]), 2,
        lambda k, s: f"{s} selfies", lambda k: [r for r in rows if r["by"] == k and r["shot"] in ("selfie", "group selfie")])
    add("caffeine", "Caffeine Star", "seen drinking most often",
        lambda k: len([r for r in rows if drinks(r, k)]), 2,
        lambda k, s: f"drinking in {s} photos", lambda k: [r for r in rows if drinks(r, k)])
    add("smoke", "Smoke Signal Star", "spent the most time at the grill or a fire",
        lambda k: len([r for r in rows if GRILL.search(doing(r, k))]), 1,
        lambda k, s: f"at the grill in {s} photo{'s' if s > 1 else ''}", lambda k: [r for r in rows if GRILL.search(doing(r, k))])
    add("spotlight", "Spotlight Star", "on stage or presenting",
        lambda k: len([r for r in rows if STAGE.search(doing(r, k))]), 1,
        lambda k, s: f"on stage in {s} photo{'s' if s > 1 else ''}", lambda k: [r for r in rows if STAGE.search(doing(r, k))])
    add("funny", "Comedy Star", "in the funniest photos (rated by the photo analysis)",
        lambda k: sum(r["funny"] for r in rows if k in r["in"]), 4,
        lambda k, s: f"funniest photos, {s} points", lambda k: sorted(in_photos(k, lambda r: r["analysed"]), key=lambda r: -r["funny"]))
    return a


def eligible(rows, people, gags=()):
    """Every catalog award with a clear winner, plus a bonus Running Gag Star from the script's gags."""
    out = []
    for aw in catalog(rows, people):
        scores = sorted(((aw["score"](k), k) for k in people), reverse=True)
        (best, k), second = scores[0], (scores[1][0] if len(scores) > 1 else None)
        if best < aw["min"] or best <= 0 or best == second:
            continue
        proof = [r["id"] for r in sorted(aw["proof"](k), key=lambda r: (-r["funny"], r["time"]))][:4]
        out.append({"id": aw["id"], "name": aw["name"], "for": aw["for"], "winner": k, "why": aw["why"](k, best),
                    "runner_up": f"{people[scores[1][1]]}: {aw['why'](scores[1][1], second)}" if second and second > 0 else None,
                    "proof": proof})
    for g in gags:
        k = next((pid for pid, n in people.items() if n == g.get("who")), None)
        if k:
            out.append({"id": "gag", "name": "Running Gag Star", "for": "the day's running gag (bonus)", "winner": k,
                        "why": g["gag"], "runner_up": None, "proof": g.get("evidence", [])[:4], "bonus": True})
            break
    return out


def how_many(n_people):
    """Stars to give: one more than people, between 3 and 6 (4 people: 5 stars)."""
    return max(3, min(6, n_people + 1))


SYSTEM = """You host the award ceremony at the end of an episode that replayed a group's day from their photos.
It works like the bonus stars at the end of a party board game: each award goes to one person, with a short
tease, a reveal, and the photo that proves it. Then everyone is ranked by stars on a podium.

RULES
- Choose exactly {n} awards from the eligible list. Code has already decided each winner and the numbers; never change them.
- Make a good show: variety, surprises, as many different winners as possible (ideally everyone gets one),
  at most one person with two stars. Paparazzi Star and Ghost Star are near duplicates: pick at most one.
- Order: a warm-up first, the most obvious or biggest one last.
- tease: builds suspense without saying the name. why: the fact behind it, with the real numbers, short.
  line: the narrator's reaction after the reveal, a joke about the fact. photo: one of that award's proof photos.
- Never invent facts. Photos show when someone was there, not when they arrived or left: say "first seen", "last photo",
  not "arrived at" or "stayed until". Don't comment on looks, bodies, skin, age or weight. Use only the given pronouns; without them, the name.
- podium: one line per person about their day and their stars. Don't say a rank or place number; the app shows
  the podium and orders it by stars.
- Spoken lines: 6-25 words, no emoji.

GENRE
Stay in the episode's genre: {genre}"""


def schema(eligible_ids, photo_ids, names):
    return {"type": "object", "properties": {
        "intro": {"type": "string", "description": "One line that opens the ceremony."},
        "awards": {"type": "array", "items": {"type": "object", "properties": {
            "id": {"type": "string", "enum": eligible_ids},
            "tease": {"type": "string"}, "why": {"type": "string"}, "line": {"type": "string"},
            "photo": {"type": "string", "enum": photo_ids}},
            "required": ["id", "tease", "why", "line", "photo"]}},
        "podium": {"type": "array", "items": {"type": "object", "properties": {
            "name": {"type": "string", "enum": names}, "line": {"type": "string"}}, "required": ["name", "line"]},
            "description": "One line per person."},
        "outro": {"type": "string"},
    }, "required": ["intro", "awards", "podium", "outro"]}


def rank(chosen, people, rows):
    """Stars per person; ties: more photos taken ranks higher. Best first."""
    stars = collections.Counter(a["winner"] for a in chosen)
    took = collections.Counter(r["by"] for r in rows)
    return sorted(people, key=lambda k: (-stars[k], -took[k]))


def inputs(day, genre, text=None):
    """What the ceremony of one genre is made from, for the day as it is now: day.json and the running gags of the
    Neon script cached for the current day text (text: script.day_text(day)[0], if already at hand). Returns {d,
    people, rows, eligible, n, lines, proof_ids, file}; file is where the ceremony for exactly these inputs is cached."""
    day = pathlib.Path(day)
    d = json.loads((day / "out" / "day.json").read_text())
    people, pron = d["people"], d.get("pronouns", {})
    rows = facts(d)
    sf = script.cache_file(day, genre, "neon", text)
    gags = json.loads(sf.read_text())["data"]["running_gags"] if sf.exists() else []
    el = eligible(rows, people, gags)
    # shuffle with a per-day seed: the list order nudges the model, so days with similar data still get some variety
    random.Random(d["photos"][0]["time"]).shuffle(el)
    n = min(how_many(len(people)), len(el))
    lines = [f"People: " + ", ".join(f"{v} ({pron[k]})" if k in pron else v for k, v in people.items()) + ".",
             f"Give {n} awards. Eligible awards (winner decided by code):"]
    for e in el:
        lines.append(f"- {e['id']}: {e['name']}, for {e['for']}. Winner: {people[e['winner']]} ({e['why']})."
                     + (f" Runner-up: {e['runner_up']}." if e["runner_up"] else "") + f" Proof photos: {', '.join(e['proof']) or 'none'}.")
    captions = {p["id"]: (p.get("description") or {}).get("caption") for p in d["photos"]}
    proof_ids = sorted({i for e in el for i in e["proof"]})
    lines.append("Proof photos: " + " ".join(f"{i}: {captions.get(i) or '(no description)'}" for i in proof_ids))
    # the prompt (lines: facts, winners, gags, proof photos) and the photos taken per person (the podium's tie-break)
    key = key_of({"v": VERSION, "model": MODEL, "genre": genre, "n": n, "lines": lines,
                  "took": collections.Counter(r["by"] for r in rows)})
    return {"d": d, "people": people, "rows": rows, "eligible": el, "n": n, "lines": lines, "proof_ids": proof_ids,
            "file": day / "out" / "awards" / "cache" / f"{genre}.{key}.json"}


def cache_file(day, genre, text=None):
    return inputs(day, genre, text)["file"]


def ceremony(day, genre, redo=False):
    day = pathlib.Path(day)
    inp = inputs(day, genre)
    f, readable = inp["file"], day / "out" / "awards" / f"{genre}.json"
    if f.exists() and not redo:
        copy_if_changed(f, readable)
        return {**json.loads(f.read_text()), "cached": True}
    d, people, rows, el, n, lines, proof_ids = (inp[k] for k in ("d", "people", "rows", "eligible", "n", "lines", "proof_ids"))
    label, style = GENRES[genre]
    data, meta = generate_json(MODEL, SYSTEM.format(n=n, genre=f"{label}. {style}"), [{"text": "\n".join(lines)}],
                               schema([e["id"] for e in el], proof_ids, list(people.values())), thinking="low")
    by_id = {e["id"]: e for e in el}
    chosen, problems = [], []
    for a in data["awards"]:
        e = by_id.get(a["id"])
        if not e or any(c["id"] == a["id"] for c in chosen):
            problems.append(f"bad or repeated award {a['id']}"); continue
        if a["photo"] not in e["proof"]:
            problems.append(f"{a['id']}: photo {a['photo']} is not a proof photo, using {e['proof'][:1]}")
            a["photo"] = e["proof"][0] if e["proof"] else None
        chosen.append({**a, "name": e["name"], "winner": e["winner"], "facts": e["why"]})
    if len(chosen) != n:
        problems.append(f"{len(chosen)} awards instead of {n}")
    order = rank(chosen, people, rows)
    pod = {q["name"]: q["line"] for q in data["podium"]}
    missing = [people[k] for k in order if people[k] not in pod]
    if missing:
        problems.append(f"no podium line for {missing}")
    res = {"genre": genre, "model": MODEL, "n": n, "eligible": el, "data": data, "awards": chosen,
           "ranking": [{"person": k, "stars": sum(c["winner"] == k for c in chosen), "line": pod.get(people[k], "")} for k in order],
           "meta": meta, "problems": problems}
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(res, indent=1, ensure_ascii=False))
    copy_if_changed(f, readable)
    return res


def run(day, genres, redo=False):
    """The ceremonies for these genres, cached, then the review page rebuilt with them (the CLI's awards command).
    Returns {genre: result}; a genre that failed is left out (and printed), except a blocked paid call, which stops."""
    day = pathlib.Path(day)
    results = {}
    with concurrent.futures.ThreadPoolExecutor(len(genres)) as ex:
        futs = {ex.submit(ceremony, day, g, redo): g for g in genres}
        for f in concurrent.futures.as_completed(futs):
            g = futs[f]
            try:
                r = f.result()
                results[g] = r
                took = "cached, no call" if r.get("cached") else f"{r['meta']['seconds']} s, ${r['meta']['cost']:.3f}"
                print(f"{g}: {took}, eligible {len(r['eligible'])}, "
                      f"given {[(c['name'], c['winner']) for c in r['awards']]}, problems {r['problems'] or 'none'}")
            except Exception as e:
                if isinstance(e, PaidCallBlocked):   # the guard: stop, don't skip
                    raise
                print(f"{g} FAILED:", str(e)[:300])
    script.main_review(day)   # rebuild the review page with the ceremonies
    return results
