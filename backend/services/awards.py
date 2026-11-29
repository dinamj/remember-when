"""Step 6: the award ceremony. Code computes every award in the catalog from <day>/out/day.json and picks the set to
give (select: almost everyone gets one, one person gets two and is the star of the day); one Neon call writes the
narration for exactly that set in the episode's genre.

    .venv/bin/python backend/cli.py awards testdata/berlin-day --genre nature --plan   # the set code picks, no call
    .venv/bin/python backend/cli.py awards testdata/berlin-day --genre all

Writes <day>/out/awards/<genre>.json and adds the ceremony to <day>/out/script/review.html. The cache is
<day>/out/awards/cache/<genre>.<key>.json, keyed by everything the call is made from (inputs: the chosen awards with
their facts from day.json, the Neon script's running gags, genre, model, VERSION); <genre>.json is a readable copy.

Why code first: the winners and numbers must be right (they're about real people), and the set must be fair
("like Mario Party, where almost everyone gets at least one"), so code decides who wins what and which awards
are given; the model only writes the lines.
"""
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
VERSION = 2   # part of the cache key (the prompt text isn't): bump it when a prompt change should redo every ceremony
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
                     "burst_best": p.get("burst_best"), "shot": desc.get("shot_type"), "funny": desc.get("funny_score") or 0,
                     "between": bool(p.get("on_the_way") and all(p["on_the_way"]))})   # on the way from one place to the next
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
# extra: an award from the photos a person took themselves, which anyone with photos can win. select() gives one only
# to someone who tops nothing else, so the photographer of the group can't take every star (suggestion).
# same: awards that tell the same story; one person never gets two of them.
SAME = {"paparazzi": "photos taken", "ghost": "photos taken", "early": "first photo", "opening": "first photo",
        "night": "last photo", "closing": "last photo"}


def catalog(rows, people, places=()):
    ids = list(people)
    seen = {k: sorted((r["time"] for r in rows if k in r["in"] or r["by"] == k)) for k in ids}
    group = [r for r in rows if len(r["in"]) >= 3]
    day_start = min(r["time"] for r in rows)
    a = []

    def add(id_, name, for_, score, min_score, why, proof, bonus=False, extra=False, same=None):
        a.append({"id": id_, "name": name, "for": for_, "score": score, "min": min_score, "why": why, "proof": proof, "bonus": bonus,
                  "extra": extra, "same": same or SAME.get(id_)})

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

    # extras: from the photos each person took (the uploader is always known; faces are often missed)
    took = lambda k, cond=lambda r: True: [r for r in rows if r["by"] == k and cond(r)]
    by_others = lambda k: [r for r in rows if k in r["in"] and r["by"] != k]
    add("cover", "Cover Star", "the one the others photographed most",
        lambda k: len(by_others(k)), 2,
        lambda k, s: f"in {s} photos the others took", lambda k: [r for r in by_others(k) if r["analysed"]], extra=True)
    add("golden", "Golden Shot Star", "took the day's funniest photo (rated by the photo analysis)",
        lambda k: max((r["funny"] for r in took(k)), default=0), 2,
        lambda k, s: f"took the funniest photo of the day, {s} of 5 points",
        lambda k: sorted(took(k, lambda r: r["analysed"]), key=lambda r: -r["funny"])[:1], extra=True)
    add("closeup", "Close-up Star", "took the most close-ups",
        lambda k: len(took(k, lambda r: r["shot"] == "closeup")), 2,
        lambda k, s: f"{s} close-ups", lambda k: took(k, lambda r: r["shot"] == "closeup"), extra=True)
    add("postcard", "Postcard Star", "took the most views with nobody of the group in them",
        lambda k: len(took(k, lambda r: r["analysed"] and not r["in"])), 3,
        lambda k, s: f"{s} views without the group in them", lambda k: took(k, lambda r: r["analysed"] and not r["in"]), extra=True)
    add("wanderer", "Wanderer Star", "took the most photos on the way from one place to the next",
        lambda k: len(took(k, lambda r: r["between"])), 2,
        lambda k, s: f"{s} photos on the way between places", lambda k: took(k, lambda r: r["between"] and r["analysed"]), extra=True)
    first, last = min(rows, key=lambda r: r["time"]), max(rows, key=lambda r: r["time"])
    add("opening", "Opening Shot Star", "took the day's first photo",
        lambda k: int(first["by"] == k), 1, lambda k, s: f"took the day's first photo at {first['time']:%H:%M}",
        lambda k: [first] if first["analysed"] else [], extra=True)
    add("closing", "Closing Shot Star", "took the day's last photo",
        lambda k: int(last["by"] == k), 1, lambda k, s: f"took the day's last photo at {last['time']:%H:%M}",
        lambda k: [last] if last["analysed"] else [], extra=True)
    # the first photo at each place: one award per place, scout-<place>
    for pl in places:
        at = sorted((r for r in rows if r["place"] == pl["id"]), key=lambda r: r["time"])
        if len(at) < 2:
            continue
        where = pl.get("label") or pl.get("name") or pl["id"]
        add(f"scout-{pl['id']}", "Scout Star", f"took the first photo at {where}",
            lambda k, r0=at[0]: int(r0["by"] == k), 1, lambda k, s, r0=at[0], where=where: f"first photo at {where}, {r0['time']:%H:%M}",
            lambda k, r0=at[0]: [r0] if r0["analysed"] else [], extra=True, same="first photo" if at[0] is first else None)
    return a


def eligible(rows, people, gags=(), places=()):
    """Every catalog award with a clear winner, plus a bonus Running Gag Star from the script's gags. strength: how far
    the winner is past the award's minimum (score / minimum), to choose between someone's wins."""
    out = []
    for aw in catalog(rows, people, places):
        scores = sorted(((aw["score"](k), k) for k in people), reverse=True)
        (best, k), second = scores[0], (scores[1][0] if len(scores) > 1 else None)
        if best < aw["min"] or best <= 0 or best == second:
            continue
        proof = [r["id"] for r in sorted(aw["proof"](k), key=lambda r: (-r["funny"], r["time"]))][:4]
        out.append({"id": aw["id"], "name": aw["name"], "for": aw["for"], "winner": k, "why": aw["why"](k, best),
                    "runner_up": f"{people[scores[1][1]]}: {aw['why'](scores[1][1], second)}" if second and second > 0 else None,
                    "proof": proof, "extra": aw["extra"], "same": aw["same"], "strength": round(best / max(aw["min"], 1), 2)})
    for g in gags:
        k = next((pid for pid, n in people.items() if n == g.get("who")), None)
        if k:
            out.append({"id": "gag", "name": "Running Gag Star", "for": "the day's running gag (bonus)", "winner": k,
                        "why": g["gag"], "runner_up": None, "proof": g.get("evidence", [])[:4], "bonus": True,
                        "extra": False, "same": None, "strength": 1.0})
            break
    return out


HOST_FILE = "host-awards.json"


def host_awards(day, d, rows, people, places=()):
    """The host's own set of awards, from <day>/out/host-awards.json, or None when the file isn't there (then code picks:
    select). Stage 1 of the planned "tell us more" feature, for a day whose facts the photos can't show (a borrowed charger).

        {"star": "mia",           # optional: the star of the day (two awards); without it nobody is crowned
         "awards": [{"id": "caffeine", "winner": "ben"},                    # a catalog id: name, for, why and proof come from the code
                    {"id": "charger", "winner": "lea", "name": "Charger Hero Star", "for": "...", "why": "...",
                     "proof": ["IMG_4161.jpg"]}]}                           # your own id: name, for and why are required

    Any field can override the catalog's. proof: photo ids or file names; a catalog award without proof takes its own. The set,
    its order and the winners are exactly what the file says: the code doesn't check that the winner really tops the award.
    Returns (awards in reveal order, star id or None); raises ValueError for a file that doesn't fit the day."""
    f = pathlib.Path(day) / "out" / HOST_FILE
    if not f.is_file():
        return None
    spec = json.loads(f.read_text(encoding="utf-8"))
    cat = {a["id"]: a for a in catalog(rows, people, places)}
    ids = {p["id"] for p in d["photos"]}
    by_file = {pathlib.PurePosixPath(p["file"]).name: p["id"] for p in d["photos"]}
    out = []
    for s in spec["awards"]:
        k, aw = s["winner"], cat.get(s["id"])
        if k not in people:
            raise ValueError(f"{HOST_FILE}: unknown person {k!r}")
        if aw is None and not all(s.get(x) for x in ("name", "for", "why")):
            raise ValueError(f"{HOST_FILE}: {s['id']!r} isn't in the catalog, so it needs a name, for and why")
        proof = [i if i in ids else by_file[i] for i in s.get("proof", [])]   # KeyError: a photo the day doesn't have
        if not proof and aw:
            proof = [r["id"] for r in sorted(aw["proof"](k), key=lambda r: (-r["funny"], r["time"]))][:4]
        score = aw["score"](k) if aw else 0
        out.append({"id": s["id"], "name": s.get("name") or aw["name"], "for": s.get("for") or aw["for"], "winner": k,
                    "why": s.get("why") or aw["why"](k, score), "runner_up": None, "proof": proof, "extra": False, "same": None,
                    "strength": 1.0})
    star = spec.get("star")
    if star is not None and star not in people:
        raise ValueError(f"{HOST_FILE}: unknown star {star!r}")
    return out, star


def how_many(n_people):
    """Stars to give: one more than people, between 3 and 6 (4 people: 5 stars)."""
    return max(3, min(6, n_people + 1))


def select(el, people, seed):
    """The awards to give, in the order they're revealed, and the star of the day ("like Mario Party,
    where almost everyone gets at least one. There should always be a clear winner").

    - Everyone who wins something gets one award: their best win. Catalog awards come first, then the Running Gag Star,
      then the extras (only for someone who tops nothing in the catalog); among those the strongest win, then the
      per-day order (seed), so similar days still get different awards.
    - The star of the day gets two, and is the only one with two: whoever tops the most catalog awards, then the
      strongest second win, then more extras won, then the earliest in the per-day order. Never two awards that tell
      the same story (Paparazzi and Ghost); the Running Gag Star only if nothing else is left.
    - One more award than people, 3 to 6 (how_many): with 6 or more people the weakest wins are left out. A day with
      fewer than 3 awards that way tops the star up. Someone who wins nothing (no photos, in none) gets none.
    - Reveal order: the per-day order, the star's first award in the middle and their second one last.
    Returns (awards, star id or None). Deterministic: the same eligible list and seed give the same set."""
    order = list(range(len(el)))
    random.Random(seed).shuffle(order)
    pos = {i: order.index(i) for i in range(len(el))}
    tier = lambda e: 2 if e["extra"] else 1 if e.get("bonus") else 0
    rank = lambda i: (tier(el[i]), -el[i]["strength"], pos[i])
    wins = {k: sorted((i for i, e in enumerate(el) if e["winner"] == k), key=rank) for k in people}

    def pair(k):
        """The person's two awards for the star of the day: their best, then the best other story (gag last)."""
        w = wins[k]
        if len(w) < 2:
            return None
        rest = [i for i in w[1:] if not (el[i]["same"] and el[i]["same"] == el[w[0]]["same"])]
        rest.sort(key=lambda i: (el[i].get("bonus", False), rank(i)))
        return [w[0], rest[0]] if rest else None

    def stories(k):   # catalog awards topped, a story counted once
        return len({el[i]["same"] or el[i]["id"] for i in wins[k] if tier(el[i]) < 2})

    candidates = [k for k in people if pair(k)]
    if candidates:
        star = min(candidates, key=lambda k: (-stories(k), -el[pair(k)[1]]["strength"], -len(wins[k]), min(pos[i] for i in wins[k])))
        mine = pair(star)
    else:   # nobody tops two things: the strongest single win is the star, with one award
        winners = [k for k in people if wins[k]]
        star = min(winners, key=lambda k: (rank(wins[k][0])[:2], pos[wins[k][0]])) if winners else None
        mine = wins[star][:1] if star else []
    n = how_many(len(people))
    others = sorted((k for k in people if k != star and wins[k]), key=lambda k: rank(wins[k][0]))[:max(0, n - len(mine))]
    picked = sorted((wins[k][0] for k in others), key=lambda i: pos[i])
    extra = [i for i in wins.get(star, []) if i not in mine and not any(el[i]["same"] and el[i]["same"] == el[j]["same"] for j in mine)]
    while len(mine) + len(picked) < 3 and extra:   # a tiny day: the star gets a third (it can't tie anyone)
        mine.append(extra.pop(0))
    if mine:
        picked.insert(len(picked) // 2, mine[0])
        picked += mine[1:]   # the star's second award last: it decides the day
    return [el[i] for i in picked], star


SYSTEM = """You host the award ceremony at the end of an episode that replayed a group's day from their photos.
It works like the bonus stars at the end of a party board game: each award goes to one person, with a short
tease, a reveal, and the photo that proves it. Almost everyone gets one star; the star of the day gets two.

RULES
- Code has already chosen the awards, their order, each winner and the numbers. Write lines for exactly these awards,
  in this order. Never change a winner, a number or the order, and don't add awards.
- Every award is a real win: never make one sound like a consolation prize.
- tease: builds suspense without saying the name. why: the fact behind it, with the real numbers, short.
  line: the narrator's reaction after the reveal, a joke about the fact. photo: one of that award's proof photos.
- intro: opens the ceremony. outro: crowns the star of the day (named in the input) with their two stars, and
  sends the group off warmly. There are no places, ranks or runners-up: don't mention any.
- Never invent facts. Photos show when someone was there, not when they arrived or left: say "first seen", "last photo",
  not "arrived at" or "stayed until". Don't comment on looks, bodies, skin, age or weight. Use only the given pronouns; without them, the name.
- Spoken lines: 6-25 words, no emoji.

GENRE
Stay in the episode's genre: {genre}"""


def schema(award_ids, photo_ids):
    return {"type": "object", "properties": {
        "intro": {"type": "string", "description": "One line that opens the ceremony."},
        "awards": {"type": "array", "description": "One entry per given award, in the given order.", "items": {"type": "object", "properties": {
            "id": {"type": "string", "enum": award_ids},
            "tease": {"type": "string"}, "why": {"type": "string"}, "line": {"type": "string"},
            "photo": {"type": "string", "enum": photo_ids}},
            "required": ["id", "tease", "why", "line", "photo"]}},
        "outro": {"type": "string", "description": "Crowns the star of the day."},
    }, "required": ["intro", "awards", "outro"]}


def inputs(day, genre, text=None):
    """What the ceremony of one genre is made from, for the day as it is now: day.json and the running gags of the
    Neon script cached for the current day text (text: script.day_text(day)[0], if already at hand). Code picks the
    set here (select), with no call. Returns {d, people, rows, eligible, chosen, star, n, lines, proof_ids, file}; file
    is where the ceremony for exactly these inputs is cached."""
    day = pathlib.Path(day)
    d = json.loads((day / "out" / "day.json").read_text())
    people, pron = d["people"], d.get("pronouns", {})
    rows = facts(d)
    sf = script.cache_file(day, genre, "neon", text)
    gags = json.loads(sf.read_text())["data"]["running_gags"] if sf.exists() else []
    el = eligible(rows, people, gags, d.get("places", []))
    host = host_awards(day, d, rows, people, d.get("places", []))
    chosen, star = host or select(el, people, d["photos"][0]["time"])
    n = len(chosen)
    lines = [f"People: " + ", ".join(f"{v} ({pron[k]})" if k in pron else v for k, v in people.items()) + ".",
             f"The ceremony: {n} awards, in this order (code chose them and decided each winner):"]
    for i, e in enumerate(chosen, 1):
        lines.append(f"{i}. {e['id']}: {e['name']}, for {e['for']}. Winner: {people[e['winner']]} ({e['why']})."
                     + (f" Runner-up: {e['runner_up']}." if e["runner_up"] else "") + f" Proof photos: {', '.join(e['proof']) or 'none'}.")
    if star:
        theirs = [e["name"] for e in chosen if e["winner"] == star]
        lines.append(f"Star of the day: {people[star]}, the only one with {len(theirs)} star{'s' if len(theirs) != 1 else ''} "
                     f"({', '.join(theirs)}). The last award decides it.")
    elif host:
        lines.append("There is no star of the day: the host chose these awards. The outro doesn't crown anyone; it sends the group off warmly.")
    captions = {p["id"]: (p.get("description") or {}).get("caption") for p in d["photos"]}
    proof_ids = sorted({i for e in chosen for i in e["proof"]})
    lines.append("Proof photos: " + " ".join(f"{i}: {captions.get(i) or '(no description)'}" for i in proof_ids))
    # the prompt (lines: the chosen awards with winners and facts, the star, proof photos) is everything the call sees
    key = key_of({"v": VERSION, "model": MODEL, "genre": genre, "lines": lines})
    return {"d": d, "people": people, "rows": rows, "eligible": el, "chosen": chosen, "star": star, "n": n, "lines": lines,
            "proof_ids": proof_ids, "file": day / "out" / "awards" / "cache" / f"{genre}.{key}.json"}


def cache_file(day, genre, text=None):
    return inputs(day, genre, text)["file"]


def plan(day, genre):
    """The set code picks for one genre, with no call (the CLI's awards --plan): the awards in order, who gets what, the
    star of the day, and whether the ceremony for exactly this set is already cached."""
    inp = inputs(day, genre)
    return {"genre": genre, "people": inp["people"], "eligible": inp["eligible"], "awards": inp["chosen"], "star": inp["star"],
            "cached": inp["file"].exists()}


def ceremony(day, genre, redo=False):
    day = pathlib.Path(day)
    inp = inputs(day, genre)
    f, readable = inp["file"], day / "out" / "awards" / f"{genre}.json"
    if f.exists() and not redo:
        copy_if_changed(f, readable)
        return {**json.loads(f.read_text()), "cached": True}
    people, el, chosen, star, lines, proof_ids = (inp[k] for k in ("people", "eligible", "chosen", "star", "lines", "proof_ids"))
    label, style = GENRES[genre]
    data, meta = generate_json(MODEL, SYSTEM.format(genre=f"{label}. {style}"), [{"text": "\n".join(lines)}],
                               schema([e["id"] for e in chosen], proof_ids or [""]), thinking="low")
    written, problems = {}, []
    for a in data["awards"]:
        if a["id"] in written or not any(e["id"] == a["id"] for e in chosen):
            problems.append(f"bad or repeated award {a['id']}"); continue
        written[a["id"]] = a
    given = []
    for e in chosen:   # code's order and winners, whatever order the model wrote them in
        a = written.get(e["id"])
        if not a:
            problems.append(f"no lines for {e['id']}, using the facts")
            a = {"id": e["id"], "tease": f"The {e['name']}, for {e['for']}, goes to...", "why": e["why"], "line": e["why"], "photo": None}
        if a["photo"] not in e["proof"]:
            if a["photo"]:
                problems.append(f"{e['id']}: photo {a['photo']} is not a proof photo, using {e['proof'][:1]}")
            a["photo"] = e["proof"][0] if e["proof"] else None
        given.append({**a, "name": e["name"], "winner": e["winner"], "facts": e["why"], "bonus": bool(e.get("bonus"))})
    res = {"genre": genre, "model": MODEL, "n": len(given), "eligible": el, "data": data, "awards": given, "star": star,
           "stars": {k: sum(c["winner"] == k for c in given) for k in people}, "meta": meta, "problems": problems}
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
