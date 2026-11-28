"""Step 5a: background facts per place for the narrator, from a Tavily web search.

One advanced search per site (a revisit shares its first visit's), on the venue call's label plus the area, after the
venue call and before the script. Each answer is cached in <day>/out/tavily/<hash of the request>.json
(tavily.cached_search), so a build with every search cached makes no call and stays byte-identical.

background(out, place) turns a cached answer into the text the script call gets (script.day_text), or None:
- no cached answer (not searched yet, or no TAVILY_API_KEY): None, and the day text is what it was before Tavily
- weak results (the best score below MIN_SCORE: the web knows little about the place): None
- a sensitive place (a memorial, a cemetery, a disaster site: SENSITIVE_PLACE in the label or a result's title or URL):
  None. The script prompt also tells the narrator never to use such topics; this is the backup.
- otherwise Tavily's answer without the sentences that touch a sensitive topic, cut to MAX_CHARS at a sentence end.

Money: 2 credits a search (advanced), $0.008 a credit after the free ones. search honours gemini.paid_calls_blocked().
A failed search doesn't fail the build: that place just gets no background, and the next build tries again.
"""
import json
import pathlib
import re
from concurrent.futures import ThreadPoolExecutor

from . import tavily

DEPTH = "advanced"       # basic answers had more mistakes in a 7-place comparison
MAX_RESULTS = 5
ANSWER = "advanced"
CREDITS_PER_SEARCH = tavily.CREDITS[DEPTH]
COST_SEARCH = CREDITS_PER_SEARCH * tavily.USD_PER_CREDIT
MIN_SCORE = 0.45         # a small bakery scored 0.39-0.47, landmarks 0.6-0.8
MAX_CHARS = 900
WORKERS = 4

# A place is skipped when its label or a result's title or URL says it's one of these.
SENSITIVE_PLACE = re.compile(r"memorial|9/11|911memorial|september 11|ground zero|cemetery|graveyard|holocaust|genocide|"
                             r"massacre|concentration camp", re.I)
# A sentence of the answer is dropped when it touches one of these.
SENSITIVE_TOPIC = re.compile(r"\b(memorial\w*|9/11|september 11|terror\w*|attack\w*|kill\w*|died|dies|death\w*|dead|"
                             r"disaster\w*|traged\w*|tragic|victim\w*|massacre\w*|holocaust|genocide|wars?|bomb\w*|"
                             r"cemeter\w*|graves?|murder\w*|suicide|crash\w*|drown\w*|fatal\w*|casualt\w*|nazi\w*)\b", re.I)


def enabled():
    return tavily.api_key(required=False) is not None


def query(place):
    """The search for a place: its narrator label (else its name) and area. None when the venue call gave neither."""
    name = place.get("label") or place.get("name")
    if not name:
        return None
    return f"{name}, {place['area']}: history and interesting facts for visitors" if place.get("area") else \
        f"{name}: history and interesting facts for visitors"


def cache_file(out, place):
    q = query(place)
    return tavily.cache_file(pathlib.Path(out), q, DEPTH, MAX_RESULTS, ANSWER) if q else None


def first_visits(places):
    """Places that are a site's first visit: a revisit gets no second search or background."""
    return [pl for pl in places if pl.get("site", pl["id"]) == pl["id"]]


def todo(out, places):
    """The first visits whose search isn't cached."""
    return [pl for pl in first_visits(places) if (f := cache_file(out, pl)) is not None and not f.is_file()]


def background(out, place):
    """The background text for this place from its cached search, or None (see the module docstring)."""
    if place.get("site", place["id"]) != place["id"]:   # a revisit: its first visit has the background
        return None
    f = cache_file(out, place)
    if f is None or not f.is_file():
        return None
    resp = json.loads(f.read_text())["response"]
    results = resp.get("results") or []
    if not results or max(r.get("score", 0) for r in results) < MIN_SCORE:
        return None
    if SENSITIVE_PLACE.search(query(place)) or any(SENSITIVE_PLACE.search(f"{r.get('title', '')} {r.get('url', '')}")
                                                   for r in results):
        return None
    keep, n = [], 0
    for s in re.split(r"(?<=[.!?])\s+", " ".join((resp.get("answer") or "").split())):
        if not s or SENSITIVE_TOPIC.search(s):
            continue
        if n + len(s) > MAX_CHARS:
            break
        keep.append(s); n += len(s) + 1
    return " ".join(keep) or None


def run(day, on_step=None):
    """Search every first visit of day.json whose answer isn't cached. Returns {"calls", "credits", "failed"}."""
    out = pathlib.Path(day) / "out"

    def step(status, **info):
        if on_step:
            on_step("facts", status, info)

    places = json.loads((out / "day.json").read_text())["places"]
    if not enabled():
        step("done", detail="no TAVILY_API_KEY: no background facts", cached=True)
        return {"calls": 0, "credits": 0, "failed": []}
    need = todo(out, places)
    used = sum(background(out, pl) is not None for pl in first_visits(places))
    if not need:
        step("done", detail=f"{used} of {len(first_visits(places))} places with background · cached", cached=True)
        return {"calls": 0, "credits": 0, "failed": []}
    step("running", detail=f"{len(need)} searches")
    failed = []

    def one(pl):
        tavily.cached_search(out, query(pl), DEPTH, MAX_RESULTS, ANSWER)

    with ThreadPoolExecutor(WORKERS) as pool:
        for pl, f in [(pl, pool.submit(one, pl)) for pl in need]:
            try:
                f.result()
            except Exception as exc:
                if isinstance(exc, tavily.gemini.PaidCallBlocked):
                    raise
                failed.append(f"{pl['id']}: {exc}")
    spent = (len(need) - len(failed)) * CREDITS_PER_SEARCH
    used = sum(background(out, pl) is not None for pl in first_visits(places))
    detail = f"{len(need) - len(failed)} searches · {spent} Tavily credits · {used} of {len(first_visits(places))} places with background"
    if failed:   # not a failed build: those places get no background, and the next build searches again
        detail += f" · {len(failed)} failed"
        print("[facts] failed:", *failed, sep="\n  ", flush=True)
    step("done", detail=detail, credits=spent, cost=round(spent * tavily.USD_PER_CREDIT, 4))
    return {"calls": len(need), "credits": spent, "failed": failed}
