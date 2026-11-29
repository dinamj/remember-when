"""Step 5: the narrator's script. One call per day and genre, text only, from <day>/out/day.json and the layouts.

    .venv/bin/python backend/cli.py script testdata/berlin-day --genre nature            # one genre, Neon
    .venv/bin/python backend/cli.py script testdata/berlin-day --genre all --model both  # every genre, Neon and Flash

Writes <day>/out/script/<genre>.<model>.json and <day>/out/script/review.html. The cache is
<day>/out/script/cache/<genre>.<model>.<key>.json, keyed by the day text, genre, model and VERSION (cache_key), so a
script is only reused for the day it was written for; <genre>.<model>.json is a readable copy of the latest one.
--redo reruns.
"""
import collections
import concurrent.futures
import datetime as dt
import html
import json
import pathlib
import re

from . import facts
from .gemini import PaidCallBlocked, generate_json
from .keys import key_of

MODELS = {"neon": "gemini-4-neon", "flash": "gemini-3.8-flash"}
# Part of the cache key. The prompt text (SYSTEM, GENRES, schema) is not: bump this when a prompt change should
# rewrite every cached script, so a wording tweak doesn't silently turn cached days into paid ones.
VERSION = 1

GENRES = {
    "nature": ("Nature documentary",
               "A hushed, amazed wildlife documentary. The group are a species observed in their habitat: feeding, "
               "gathering, territory, migration between places. Slow, reverent, deadpan."),
    "true-crime": ("True crime",
                   "A true-crime documentary. Timestamps are evidence, photos are exhibits, people are persons of "
                   "interest. Dramatic pauses, ominous build-ups to harmless events."),
    "reality": ("Reality TV",
                "A reality TV show. Confessional asides about what people 'really' felt, tiny dramas, alliances and "
                "rivalries, cliffhangers before the next place. Gossipy, knowing."),
    "sports": ("Sports commentary",
               "Live sports commentary. Play-by-play of everyday actions, stats (photos taken, snacks eaten), "
               "substitutions when people arrive, replays of key moments. Breathless and excited."),
    "fairy-tale": ("Fairy tale",
                   "A storybook fairy tale read aloud. Once upon a time, a fellowship, quests to each place, humble "
                   "objects as treasures, a gentle moral at the end. Warm and whimsical."),
}

SYSTEM = """You write the narration for a short episode that replays a group's day from their pooled photos.
The viewer sees a clay diorama of each place with the group's figures, then a slideshow of photos, while a narrator speaks.
The people watching are the people in it: make them laugh about their own day.

FACTS
- Use only what the data says happened. Never invent events, people, objects, food or places.
  Comic exaggeration of real facts is welcome ("his fourth snack of the morning" only if the data shows four).
- Use the people's names. Never name strangers. Don't comment on looks, bodies, skin, age or weight.
- Refer to people only with the pronouns given for them. For anyone without given pronouns, use their name
  (or they/them); never guess from a name.
- Call places by their name or label from the data. Don't invent place names.
- Some places have "Background from the web": real facts about the place, which may contain errors. Use at most one
  fact per place, only one that is clearly true and fits a line; never name people from it.
- Never use sensitive topics (deaths, disasters, attacks, wars, memorials, tragedies), even if the background mentions them.
- A photo's uploader took it; they are not in it unless the data says so.

STRUCTURE
- cold_open: one or two lines before the first place.
- One chapter per place, in order. Each chapter: a title card ("Chapter 2: ..."), an intro line spoken while the camera
  orbits the diorama, then 2-6 stops: photos shown large, one narrator line each. Use more stops only where the place
  has many photos and many story beats; a place with few photos gets few stops.
- Pick the stops that tell the story best: funny, telling, or a turning point. Prefer photos with people in them.
- running_gags: 1-3 things that repeat across the day (who keeps eating, who takes all the photos, who is never in one).
  Find them in the data and the stats. Later stops call back to them; mark those stops with the gag's id.
- closing: one or two lines that end the episode and hand over to the awards.

LINES
- Spoken aloud: short sentences, 8-25 words per line, no emoji, no stage directions, no quotation of the data.
- Every line must fit its photo or place. Vary the rhythm. Land the joke at the end of the line.

GENRE
{genre}"""


def schema(photo_ids, place_ids, names):
    line = {"type": "string"}
    stop = {"type": "object", "properties": {
        "photo": {"type": "string", "enum": photo_ids},
        "line": line,
        "gag": {"type": "string", "description": "id of the running gag this line calls back to, or ''"},
    }, "required": ["photo", "line", "gag"]}
    return {"type": "object", "properties": {
        "notes": {"type": "string", "description": "Short plan first: the story of the day and the gags you found."},
        "title": {"type": "string", "description": "Episode title, a few words."},
        "running_gags": {"type": "array", "items": {"type": "object", "properties": {
            "id": {"type": "string"}, "who": {"type": "string", "enum": names + ["group"]},
            "gag": {"type": "string", "description": "What repeats, in a few words."},
            "evidence": {"type": "array", "items": {"type": "string", "enum": photo_ids}}},
            "required": ["id", "who", "gag", "evidence"]}},
        "cold_open": line,
        "chapters": {"type": "array", "items": {"type": "object", "properties": {
            "place": {"type": "string", "enum": place_ids},
            "title": {"type": "string"},
            "intro": line,
            "stops": {"type": "array", "items": stop, "minItems": 1, "maxItems": 6}},
            "required": ["place", "title", "intro", "stops"]}},
        "closing": line,
    }, "required": ["notes", "title", "running_gags", "cold_open", "chapters", "closing"]}


NOTES_FILE = "notes.txt"


def group_notes(day):
    """Facts the group told us about their day: the lines of <day>/out/notes.txt (blank lines and lines starting with # are
    skipped), or [] when the file isn't there. Stage 1 of the planned "tell us more" feature: the host writes the file by hand
    (cli pull, edit, push); out/ is what travels between the app, Storage and the CLI, and the builds bucket takes .txt."""
    f = pathlib.Path(day) / "out" / NOTES_FILE
    if not f.is_file():
        return []
    return [x.strip() for x in f.read_text(encoding="utf-8").splitlines() if x.strip() and not x.lstrip().startswith("#")]


def day_text(day):
    """The day as compact text for the prompt: people, stats, then each place with its scene and photos."""
    day = pathlib.Path(day)
    out_dir = day / "out"
    d = json.loads((out_dir / "day.json").read_text())
    names = d["people"]
    photos = d["photos"]
    t = lambda p: p["time"][11:16]
    first = dt.datetime.fromisoformat(photos[0]["time"])
    pron = d.get("pronouns", {})
    lines = [f"Date: {first.strftime('%A %d %B %Y')}.",
             "People of the group: " + ", ".join(f"{n} ({pron[k]})" if k in pron else f"{n} (no pronouns given)" for k, n in names.items()) + "."]

    # stats the gags can build on
    took = collections.Counter(p["uploader"] for p in photos)
    seen = collections.Counter(); eating = collections.Counter(); drinking = collections.Counter()
    for p in photos:
        who = {f["person"] for f in p["faces"] if f.get("person")}
        for q in (p.get("description") or {}).get("people", []):
            pid = next((k for k, v in names.items() if v == q["name"]), None)
            who.add(pid)
            eating[pid] += bool(q.get("eating")); drinking[pid] += bool(q.get("drinking"))
        for pid in who - {None}:
            seen[pid] += 1
    if notes := group_notes(day):   # only for a day with a notes file: other days' text, and so their cached scripts, stay as they were
        lines += ["Facts from the group (the people themselves told us; they are true and beat any guess from the photos; "
                  "use them for running gags, who is who and how they know each other):", *(f"- {n}" for n in notes)]
    lines.append("Stats over all photos: " + "; ".join(
        f"{n}: took {took[k]}, is in {seen[k]}, eating in {eating[k]}, drinking in {drinking[k]}" for k, n in names.items()) + ".")
    bursts = collections.Counter(p["burst"] for p in photos if p.get("burst"))
    blurry = [p for p in photos if p.get("blurry")]
    if bursts or blurry:
        lines.append(f"Also: {len(bursts)} bursts of near-identical retakes ({', '.join(str(n) + ' shots' for n in bursts.values())}), "
                     f"{len(blurry)} blurry photos (by " + ", ".join(names[p['uploader']] for p in blurry) + ").")

    place_ids, photo_ids = [], []
    for i, pl in enumerate(d["places"], 1):
        lay = json.loads((out_dir / f"layout-{pl['id']}.json").read_text())
        place_ids.append(pl["id"])
        here = [p for p in photos if p["place"] == pl["id"]]
        arrived = {}
        for p in here:
            for k in sorted({p["uploader"]} | {f["person"] for f in p["faces"] if f.get("person")}):   # sorted: same text every run
                arrived.setdefault(k, t(p))
        named = f"{pl['label']} (name on the map: {pl['name']})" if pl.get("name") else (pl.get("label") or lay["venue"]["kind"])
        where = ", ".join(x for x in (pl.get("street"), pl.get("area")) if x)
        lines += ["", f"PLACE {i} ({pl['id']}): {named}; venue type: {lay['venue']['kind']}" + (f" at {where}" if where else "") +
                  f", {t(here[0])}-{t(here[-1])}, {len(here)} photos.",
                  *([f"Back at the same spot as PLACE {place_ids.index(pl['site']) + 1}, later in the day."] if pl.get("site", pl["id"]) != pl["id"] else []),
                  *([f"Background from the web (may contain errors): {bg}"] if (bg := facts.background(out_dir, pl)) else []),
                  "First seen here: " + ", ".join(f"{names[k]} {v}" for k, v in sorted(arrived.items(), key=lambda x: x[1])) + ".",
                  "The diorama shows: " + "; ".join(f"{q['name']} {q['doing']}" for q in lay.get("people", [])) + "."]
        for p in here:
            desc = p.get("description")
            if not desc:
                why = "a retake in a burst" if p.get("burst") else "blurry" if p.get("blurry") else "not analysed"
                lines.append(f"- {p['id']} {t(p)} by {names[p['uploader']]}: ({why})")
                continue
            photo_ids.append(p["id"])
            ppl = "; ".join(f"{q['name']}" + (" (probably: recognised by clothes)" if q.get("by") == "clothes" else "") + f" {q['doing']}"
                            + (" (eating)" if q.get("eating") else "") + (" (drinking)" if q.get("drinking") else "")
                            for q in desc["people"])
            lines.append(f"- {p['id']} {t(p)} by {names[p['uploader']]}, {desc['shot_type']}, mood {desc['mood']}, funny {desc['funny_score']}/5: "
                         f"{desc['caption']}" + (f" People: {ppl}." if ppl else "") + (f" Strangers: {desc['strangers']}." if desc["strangers"] else ""))
        # photos taken on the way to the next place: context for the narrator, not stops (the map shows them on the route)
        way = [p for p in photos if not p["place"] and (p.get("on_the_way") or [None])[0] == pl["id"]]
        if way:
            lines.append(f"On the way from here to the next place: {len(way)} photos, " + "; ".join(
                f"{t(p)} {(p.get('description') or {}).get('caption') or 'no description'}" for p in way[:8]) + ".")
    return "\n".join(lines), photo_ids, place_ids, list(names.values()), d


def check(script, d):
    """Problems a human should look at: stops at the wrong place, missing places, unknown gag ids, long lines."""
    where = {p["id"]: p["place"] for p in d["photos"]}
    gags = {g["id"] for g in script["running_gags"]}
    probs = []
    if [c["place"] for c in script["chapters"]] != [pl["id"] for pl in d["places"]]:
        probs.append("chapters don't match the places in order")
    for c in script["chapters"]:
        for s in c["stops"]:
            if where.get(s["photo"]) != c["place"]:
                probs.append(f"{s['photo']} is not at {c['place']}")
            if s["gag"] and s["gag"] not in gags:
                probs.append(f"unknown gag id {s['gag']!r}")
    for ln in [script["cold_open"], script["closing"]] + [x for c in script["chapters"] for x in [c["intro"]] + [s["line"] for s in c["stops"]]]:
        if len(ln.split()) > 32:
            probs.append(f"long line ({len(ln.split())} words): {ln[:60]}...")
    return probs


def cache_key(text, genre, model_key):
    """The script call's input: the day text (which names every photo and place id it may use), genre and model."""
    return key_of({"v": VERSION, "text": text, "genre": genre, "model": MODELS[model_key]})


def cache_file(day, genre, model_key, text=None):
    """Where the script for the day as it is now (day.json and the layouts; text: day_text(day)[0]) is cached."""
    day = pathlib.Path(day)
    text = day_text(day)[0] if text is None else text
    return day / "out" / "script" / "cache" / f"{genre}.{model_key}.{cache_key(text, genre, model_key)}.json"


def copy_if_changed(src, dst):
    """Write src's bytes to dst unless dst already has them (keeps the readable copies' timestamps when cached)."""
    b = src.read_bytes()
    if not dst.exists() or dst.read_bytes() != b:
        dst.write_bytes(b)


def write_script(day, genre, model_key, text, photo_ids, place_ids, names, d, redo=False):
    f = cache_file(day, genre, model_key, text)
    readable = day / "out" / "script" / f"{genre}.{model_key}.json"
    if f.exists() and not redo:
        copy_if_changed(f, readable)
        return {**json.loads(f.read_text()), "cached": True}
    label, style = GENRES[genre]
    system = SYSTEM.format(genre=f"{label}. {style}")
    data, meta = generate_json(MODELS[model_key], system, [{"text": text + "\n\nWrite the episode."}],
                               schema(photo_ids, place_ids, names), thinking="low")
    res = {"genre": genre, "model": MODELS[model_key], "data": data, "meta": meta, "problems": check(data, d)}
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(res, indent=1, ensure_ascii=False))
    copy_if_changed(f, readable)
    return res


def review_page(day, results, d):
    """One page with every script: genre and model tabs, each stop with its photo."""
    from . import awards   # awards imports this module
    files = {p["id"]: p["file"] for p in d["photos"]}
    e = html.escape
    tabs, panes = [], []
    for i, r in enumerate(results):
        key = f"{r['genre']}.{r['model']}"
        s = r["data"]
        tabs.append(f'<button data-k="{key}">{e(GENRES[r["genre"]][0])} <small>{e(r["model"].replace("gemini-", ""))}</small></button>')
        gags = "".join(f"<li><b>{e(g['id'])}</b> ({e(g['who'])}): {e(g['gag'])} <small>{', '.join(g['evidence'])}</small></li>" for g in s["running_gags"])
        chap = ""
        for c in s["chapters"]:
            stops = "".join(
                f'<div class="stop"><img loading="lazy" src="../../{e(files[st["photo"]])}" alt=""><div><small>{st["photo"]}'
                f'{" · gag: " + e(st["gag"]) if st["gag"] else ""}</small><p>{e(st["line"])}</p></div></div>' for st in c["stops"])
            chap += f'<h3>{e(c["title"])}</h3><p class="intro">{e(c["intro"])}</p>{stops}'
        probs = " · ".join(e(p) for p in r["problems"]) or "none"
        m = r["meta"]
        cer = ""
        af = awards.cache_file(day, r["genre"]) if r["model"] == MODELS["neon"] else None
        if af and af.exists():
            aw = json.loads(af.read_text()); ad = aw["data"]; names = d["people"]
            cards = "".join(
                f'<div class="stop">' + (f'<img loading="lazy" src="../../{e(files[x["photo"]])}" alt="">' if x.get("photo") else "") +
                f'<div><small>{e(x["name"])} · {e(names[x["winner"]])} · {e(x["facts"])}</small><p class="intro">{e(x["tease"])}</p>'
                f'<p><b>{e(names[x["winner"]])}.</b> {e(x["why"])}</p><p>{e(x["line"])}</p></div></div>' for x in aw["awards"])
            stars = ", ".join(f"{names[k]} {v}" for k, v in aw["stars"].items())
            star = names[aw["star"]] if aw.get("star") else "nobody"
            aprobs = " · ".join(e(x) for x in aw["problems"]) or "none"
            cer = (f'<h3>Award ceremony</h3><p class="meta">{aw["n"]} of {len(aw["eligible"])} eligible awards, chosen by code · '
                   f'{aw["meta"]["seconds"]} s · ${aw["meta"]["cost"]:.3f} · stars: {e(stars)} · star of the day: {e(star)} · checks: {aprobs}</p>'
                   f'<p class="intro">{e(ad["intro"])}</p>{cards}<p class="intro">{e(ad["outro"])}</p>'
                   f'<details><summary>Eligible awards</summary><ul>' +
                   "".join(f"<li>{e(x['name'])}: {e(names[x['winner']])}, {e(x['why'])}</li>" for x in aw["eligible"]) + "</ul></details>")
        panes.append(f'''<section data-k="{key}"><h2>{e(s["title"])}</h2>
<p class="meta">{e(r["model"])} · {m["seconds"]} s · ${m["cost"]:.3f} · checks: {probs}</p>
<p class="intro"><b>Cold open.</b> {e(s["cold_open"])}</p>{chap}<p class="intro"><b>Closing.</b> {e(s["closing"])}</p>{cer}
<h4>Running gags</h4><ul>{gags}</ul><details><summary>Model's plan</summary><p>{e(s["notes"])}</p></details></section>''')
    page = f'''<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Script Review</title>
<style>
:root {{ --bg:#f6f4ef; --fg:#2a2a2a; --mute:#7a7a7a; --card:#fff; --line:#e4e0d8; }}
@media (prefers-color-scheme: dark) {{ :root {{ --bg:#1c1c1c; --fg:#eee; --mute:#9a9a9a; --card:#262626; --line:#3a3a3a; }} }}
body {{ margin:0; background:var(--bg); color:var(--fg); font:15px/1.5 -apple-system, "Segoe UI", Helvetica, Arial, sans-serif; }}
main {{ max-width:860px; margin:0 auto; padding:16px; }}
nav {{ display:flex; flex-wrap:wrap; gap:6px; position:sticky; top:0; background:var(--bg); padding:10px 0; z-index:1; }}
nav button {{ font:inherit; font-size:13px; padding:5px 10px; border-radius:999px; border:1px solid var(--line); background:var(--card); color:var(--fg); cursor:pointer; }}
nav button[aria-pressed=true] {{ border-color:var(--fg); }}
section {{ display:none; }} section.on {{ display:block; }}
h2 {{ margin:8px 0 2px; }} h3 {{ margin:28px 0 4px; }}
.meta, small {{ color:var(--mute); font-size:12px; }}
.intro {{ font-style:italic; }}
.stop {{ display:flex; gap:14px; align-items:flex-start; background:var(--card); border:1px solid var(--line); border-radius:10px; padding:10px; margin:8px 0; }}
.stop img {{ width:150px; height:112px; object-fit:cover; border-radius:6px; flex:none; }}
.stop p {{ margin:2px 0 0; font-size:16px; }}
@media (max-width:560px) {{ .stop {{ flex-direction:column; }} .stop img {{ width:100%; height:auto; }} }}
</style>
<main><h1>Script review: {e(day.name)}</h1><nav>{"".join(tabs)}</nav>{"".join(panes)}</main>
<script>
const show = (k) => {{ for (const el of document.querySelectorAll('[data-k]')) el.tagName === 'SECTION' ? el.classList.toggle('on', el.dataset.k === k) : el.setAttribute('aria-pressed', el.dataset.k === k); try {{ localStorage.setItem('script-tab', k); }} catch (e) {{}} }};
document.querySelectorAll('nav button').forEach((b) => b.addEventListener('click', () => show(b.dataset.k)));
let k = null; try {{ k = localStorage.getItem('script-tab'); }} catch (e) {{}}
show(document.querySelector(`nav button[data-k="${{k}}"]`) ? k : document.querySelector('nav button').dataset.k);
</script>'''
    (day / "out" / "script" / "review.html").write_text(page)


def run(day, genres, model="neon", redo=False, on_step=None):
    """Write the scripts for these genres with these models ("neon", "flash" or "both"), cached, and rebuild the review
    page (the CLI's script command, and build.build). on_step(key, status, info): optional progress callback for the step "script", with info
    {"detail": str, "cost": float (USD spent now), "cached": bool}. Returns {(genre, model key): result}."""
    def step(status, detail="", **info):
        if on_step:
            on_step("script", status, {"detail": detail, **info})

    day = pathlib.Path(day)
    (day / "out" / "script").mkdir(parents=True, exist_ok=True)
    text, photo_ids, place_ids, names, d = day_text(day)
    (day / "out" / "script" / "input.txt").write_text(text)
    models = list(MODELS) if model == "both" else [model]
    jobs = [(g, m) for g in genres for m in models]
    called = [(g, m) for g, m in jobs if redo or not cache_file(day, g, m, text).exists()]
    step("running", f"writing {len(called)} script{'s' if len(called) != 1 else ''}" if called else "cached", cost=0.0)
    results, cost = {}, 0.0
    with concurrent.futures.ThreadPoolExecutor(len(jobs)) as ex:
        futs = {ex.submit(write_script, day, g, m, text, photo_ids, place_ids, names, d, redo): (g, m) for g, m in jobs}
        for f in concurrent.futures.as_completed(futs):
            g, m = futs[f]
            try:
                r = f.result()
                results[(g, m)] = r
                if (g, m) in called:
                    cost += r["meta"]["cost"]
                took = "cached, no call" if r.get("cached") else f"{r['meta']['seconds']} s, ${r['meta']['cost']:.3f}"
                print(f"{g}.{m}: {took}, gags {[x['gag'] for x in r['data']['running_gags']]}, problems {r['problems'] or 'none'}")
            except Exception as e:
                if isinstance(e, PaidCallBlocked):   # the app's guard: stop, don't skip
                    raise
                print(f"{g}.{m} FAILED:", str(e)[:300])
                step("error", f"{g}.{m} failed: {str(e)[:300]}")
    main_review(day, d)
    gags = sum(len(r["data"]["running_gags"]) for r in results.values())
    step("done", f"{len(results)} script{'s' if len(results) != 1 else ''} · {gags} running gag{'s' if gags != 1 else ''}"
         + ("" if called else " · cached"), cost=cost, cached=not called)
    return results


def main_review(day, d=None):
    """Rebuild the review page from every cached script (and award ceremony) of the day as it is now."""
    d = d or json.loads((day / "out" / "day.json").read_text())
    text = day_text(day)[0]
    files = [cache_file(day, g, m, text) for g in GENRES for m in MODELS]
    results = [json.loads(f.read_text()) for f in files if f.exists()]
    order = {g: i for i, g in enumerate(GENRES)}
    results.sort(key=lambda r: (order[r["genre"]], r["model"] != MODELS["neon"]))
    review_page(day, results, d)
    print("wrote", day / "out" / "script" / "review.html")
