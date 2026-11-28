"""Building a day: the whole sequence the app's build job runs, and what it would cost.

    build(day, genre)      run_day.run (places, names, route, map ... venue), facts.run (Tavily), script.run (Neon),
                           awards.ceremony, trips.run (a line per trip), voice.run (Gradium), export.export
    estimate(day, genres)  the paid calls a run would make, from the cache files alone (no model call, no network)

Both the app (jobs.py) and the CLI (cli.py build / estimate) call these, so they always run the same steps.
"""
import json
import pathlib

from . import awards, basemap, export, facts, photos, placenames, render, review, run_day, script, sortout, trips, venue, voice
from .describe import outfit_text

# USD per unit, rough figures measured on the Berlin test day (CLAUDE.md, "Paid API calls"). The one place they live.
COST_DESCRIBE_PHOTO = 0.0025   # gemini-3.8-flash, one call per photo that goes on to the AI steps
COST_VENUE_PLACE = 0.11        # gemini-4-neon, one call per site (a revisit shares its first visit's site)
COST_REVIEW_ROUND = 0.11       # gemini-4-neon, one call per review round; at most review.ROUNDS per site
COST_SCRIPT = 0.045            # gemini-4-neon, one call per genre (Flash costs less; counted the same, to be safe)
COST_AWARDS = 0.04             # gemini-4-neon, one call per genre
COST_TRIPS = 0.03              # gemini-4-neon, one small call per genre (the trip lines; $0.022-0.033 on the Berlin day)
SCRIPT_MODEL = "neon"

# The build's steps in order, with the labels the Build screen shows.
STEPS = [
    ("places", "Reading photos"),
    ("names", "Finding places"),
    ("route", "Tracing the route between them"),
    ("map", "Drawing the map"),
    ("sortout", "Sorting out blurry photos and retakes"),
    ("faces", "Matching faces to selfies"),
    ("describe", "Understanding what happened"),
    ("venue", "Rebuilding the places in 3D"),
    ("review", "Checking the 3D places"),
    ("facts", "Looking up the places"),
    ("script", "Writing the narrator script"),
    ("awards", "Picking the awards"),
    ("trips", "Writing the trip lines"),
    ("voice", "Recording the narrator's voice"),
    ("export", "Putting the episode together"),
]
LABELS = dict(STEPS)
PAID_STEPS = ("describe", "venue", "review", "facts", "script", "awards", "trips", "voice")


class NoPhotos(ValueError):
    """The day has no photos, so there is nothing to build."""


class BuildFailed(RuntimeError):
    """A step failed (not a blocked paid call: that raises gemini.PaidCallBlocked)."""


# ------------------------------------------------------------------ estimate
def estimate(day, genres, script_models=(SCRIPT_MODEL,), steps=None, redo=None):
    """What a run would cost, from the cache files on disk. No model call, no network.

    genres: the genres whose script and awards would be written. script_models: model keys for the script ("neon",
    "flash"). steps: the step keys that would run (default: all of STEPS, as in a build); the others count 0.
    redo: None, "describe" or "venue" (run-day ignores the cache from that step on), or "script" / "awards" (those
    calls are all made again), or "trips" (the trip lines are written again).

    Cache rules (the same keys the steps use; a result counts as cached when its keyed file exists):
    - describe: out/describe/<photo key>.json per photo with analyze=True (not blurry, best of its burst); the photo key
      is a hash of the file. Sort out (blur, bursts) runs here too, on the photos themselves. A description that records
      the outfit list it was made with (the second round, run_day.needs_describe) is due again when the day's list
      (run_day.cached_outfits) differs; while any photo is still to describe, every such description counts.
      The third round (run_day.third_round, decided from the cached file alone, like the run) counts a call per photo
      it is due for; while any photo is still to describe, every photo it could be due for, and one more call per
      photo still to describe (it may need one). Never too few, sometimes too many. A restore (free) still makes day.json
      change, so the script and awards count then.
    - venue: out/venue/<venue.cache_key>.json per site (places from photos.group_places; revisits share a site), keyed
      by the photos sent, the names and the map lookup (out/places-osm.json; a place not looked up yet is uncached).
    - review: out/review/<review.cache_key>.json per site, keyed by the venue result it reviews; counts review.ROUNDS
      calls per uncached site, or none (with a warning) where nothing can render (render.available: Cloud Run).
    - script: script.cache_file, keyed by the day text from day.json and the layouts; awards: awards.cache_file, keyed
      by the award facts and the Neon script's gags. When run-day runs first and would change day.json (anything
      uncached above, or out/day-inputs.json differs from the current inputs), every script and ceremony counts as a
      call: their input changes.
    - trips: trips.inputs file, keyed by the trips (route.json), the Neon script's lines around them and the people.
      A script still to write (or rewrite) counts a trips call too: its input changes.
    - voice (Gradium, paid in credits, not dollars: 1 credit per character): out/voice/<voice.cache_key>.json per
      distinct spoken line, keyed by its text and the genre's voice and settings. With the script and ceremony cached,
      the lines are known (export.episode) and only the uncached ones count, plus trips.CHARS_PER_TRIP per trip whose
      line isn't written yet; else every genre counts voice.CHARS_PER_EPISODE. Counts 0 without GRADIUM_API_KEY (the step then skips). Each step has "credits".
    - facts (Tavily, paid in credits, shown in dollars too: facts.COST_SEARCH): out/tavily/<key>.json per site, keyed
      by the search, which is made from the venue call's label (facts.todo). With day.json as run-day would write it,
      only the uncached searches count; else every site counts. Any search to make changes the day text, so then every
      script and ceremony counts too (as above). Counts 0 without TAVILY_API_KEY (the step then skips).
    - places, names, route, map, sort out, faces and export make no paid calls (names, route and map use free OSM
      lookups, cached in out/places-osm.json, out/route.json and out/map.json). The map step counts as cached when
      out/map.json was made for the area and places as they are now (else calls = its Overpass requests, cost 0).
    Raises NoPhotos if the day has none. Returns {photos, places, steps: [{key, label, paid, cached, calls, cost,
    credits}], total (USD), credits (Gradium), tavily_credits, paid (any dollars or credits: run with calls allowed),
    warnings}."""
    folder = pathlib.Path(day)
    out = folder / "out"
    steps = set(steps or LABELS)
    pics = photos.load_day(folder) if (folder / "photos").is_dir() else []
    if not pics:
        raise NoPhotos("This day has no photos yet. Add some before building.")
    places = photos.group_places(pics)
    sortout.sort_out(pics, folder)
    for i, p in enumerate(pics):
        p["id"] = f"p{i + 1:02d}"
    people = run_day.people_of(folder)[0]
    describe_todo = [p for p in pics if p["analyze"] and run_day.needs_describe(out, p, redo=redo)]
    # the third round (run_day.third_round): a photo described now may be asked again (with two people or more)
    third_calls, restores = len(describe_todo) if len(people) > 1 else 0, 0
    if redo != "describe":
        # the second round redoes a description made with another outfit list than the day's (run_day.needs_describe).
        # Which round a photo is in needs face matching, which the estimate doesn't run: every description that records
        # an outfit list counts as second round (a photo matched since then keeps its description: never too few). With
        # a photo still to describe, the outfits may change: then all of them count.
        now = None if describe_todo else run_day.cached_outfits(out, pics, people.values())
        recorded = [p for p in pics if p["analyze"] and p not in describe_todo and run_day.outfits_of(out, p) is not None]
        describe_todo += [p for p in recorded if now is None or run_day.outfits_of(out, p) != outfit_text(now)]
        # the third round decides from the cached file alone, as the run does. With the outfits still open, as if every
        # person had one (any photo it could ask again counts), else exactly the photos it is due for.
        maybe = [(n, "?", "?") for n in people.values()]
        for p in pics:
            c = run_day.load_describe(out, p) if p["analyze"] and p not in describe_todo else None
            if c:
                _, act = run_day.third_round(c, maybe if now is None else now, people.values())
                third_calls += act == "call"
                restores += act == "restore"
    described = {p["key"] for p in pics if p["analyze"] or run_day.describe_file(out, p).exists()}   # after describe
    osm = placenames.cached(places, out / "places-osm.json")
    sites = list(dict.fromkeys(pl["site"] for pl in places))
    venue_keys = {s: venue.cache_key(run_day.site_photos(pics, places, s, described), people, osm.get(s)) for s in sites}
    venue_todo = [s for s in sites if redo in ("describe", "venue") or s not in osm
                  or not run_day.venue_file(out, venue_keys[s]).exists()]
    # the visual review: cached by the venue result it reviews (review.cache_key), so a venue still to make means a
    # review to make too. Counted as review.ROUNDS calls (the most it makes). None where nothing can render: it skips.
    review_todo, warnings = 0, []
    if "review" in steps:
        no_render = render.available()
        if no_render:
            warnings.append(f"no scene renderer here ({no_render}): the 3D places of new venues are not checked")
        for s in sites:
            vf = run_day.venue_file(out, venue_keys[s])
            done = s not in venue_todo and vf.exists() and redo != "review" and review.cache_file(
                out, review.cache_key(venue_keys[s], json.loads(vf.read_text())["data"])).exists()
            if not done and not no_render:
                review_todo += review.ROUNDS

    # script and awards read day.json: is it the one run-day would write now?
    runs_day = bool(steps & {"places", "describe", "venue"})
    day_json = out / "day.json"
    day_now = day_json.exists()
    if day_now and runs_day:
        try:
            then = json.loads((out / "day-inputs.json").read_text())["key"]
        except (OSError, ValueError, KeyError):
            then = None
        day_now = not describe_todo and not third_calls and not restores and not venue_todo and then == run_day.inputs_key(folder, pics, described, venue_keys)
    # background facts (Tavily): a search still to make changes the day text, so the script and awards count as calls
    facts_todo = 0
    if "facts" in steps:
        if not facts.enabled():
            warnings.append("no TAVILY_API_KEY in .env: the narrator gets no background facts")
        else:
            facts_todo = len(facts.todo(out, json.loads(day_json.read_text())["places"])) if day_now else len(sites)
            day_now = day_now and not facts_todo
    if day_now:
        text = script.day_text(folder)[0]
        script_todo = [(g, m) for g in genres for m in script_models
                       if redo == "script" or not script.cache_file(folder, g, m, text).exists()]
        rewrites_neon = "script" in steps and redo == "script"   # new gags, so new award inputs
        awards_todo = [g for g in genres if redo == "awards" or rewrites_neon or ("script" in steps and (g, "neon") in script_todo)
                       or not awards.cache_file(folder, g, text).exists()]
    else:
        script_todo = [(g, m) for g in genres for m in script_models]
        awards_todo = list(genres)
    # trip lines: need the Neon script; one call per genre whose lines for the current script and routes aren't cached
    trips_todo, trips_unwritten = [], {}
    if "trips" in steps:
        for g in genres:
            if day_now and (g, "neon") not in script_todo:
                calls, n = trips.todo(folder, g, text)
                if calls or (redo == "trips" and n):
                    trips_todo.append(g); trips_unwritten[g] = n or 0
            else:
                trips_todo.append(g)
    todo = {"describe": (len(describe_todo) + third_calls, COST_DESCRIBE_PHOTO), "venue": (len(venue_todo), COST_VENUE_PLACE),
            "review": (review_todo, COST_REVIEW_ROUND),
            "facts": (facts_todo, facts.COST_SEARCH),
            "script": (len(script_todo), COST_SCRIPT), "awards": (len(awards_todo), COST_AWARDS),
            "trips": (len(trips_todo), COST_TRIPS)}

    # the voice: the lines of each genre's episode, known when its Neon script and ceremony are cached and stay
    voice_calls, voice_credits = 0, 0
    if "voice" in steps:
        if not voice.enabled():
            warnings.append("no GRADIUM_API_KEY in .env: the episode gets no voice")
        else:
            for g in genres:
                if day_now and (g, "neon") not in script_todo and g not in awards_todo:
                    texts = voice.todo(out, g, export.episode(folder, g))
                    voice_calls += len(texts); voice_credits += sum(len(t) for t in texts)
                    if g in trips_unwritten:   # the trip lines this build writes are voiced too
                        voice_calls += trips_unwritten[g]; voice_credits += trips_unwritten[g] * trips.CHARS_PER_TRIP
                else:
                    voice_calls += 1; voice_credits += voice.CHARS_PER_EPISODE   # lines unknown until the script exists
        todo["voice"] = (voice_calls, 0.0)

    if "map" in steps:   # free, but say whether it makes requests; the routes as route.json has them
        try:
            gaps = list(json.loads((out / "route.json").read_text()).values())
        except (OSError, ValueError):
            gaps = []
        todo["map"] = (0 if basemap.current(out, places, pics, gaps)[1] else 2, 0.0)

    credits = {"voice": voice_credits, "facts": facts_todo * facts.CREDITS_PER_SEARCH}
    out_steps = []
    for key, label in STEPS:
        calls, unit = todo.get(key, (0, 0.0)) if key in steps else (0, 0.0)
        out_steps.append({"key": key, "label": label, "paid": key in PAID_STEPS, "cached": calls == 0, "calls": calls,
                          "cost": round(calls * unit, 4), "credits": credits.get(key, 0) if calls else 0})
    total = round(sum(s["cost"] for s in out_steps), 4)
    return {"photos": len(pics), "places": len(places), "steps": out_steps, "total": total, "credits": voice_credits,
            "tavily_credits": credits["facts"], "paid": total > 0 or voice_credits > 0, "warnings": warnings}


# ------------------------------------------------------------------ build
def build(day, genre, model=SCRIPT_MODEL, on_step=None):
    """The whole build of one genre: run_day.run (places ... venue), facts.run (background per place), script.run,
    awards.ceremony, trips.run (a line per trip), voice.run (the clips of the episode's lines), export.export.
    Uses and fills the cache in <day>/out/; makes paid calls only for what isn't cached (run it inside
    gemini.paid_calls_blocked() to forbid them).

    on_step(key, status, info): progress per step in STEPS, status "running", "done" or "error", info {"detail": str,
    "cost": float (USD spent now, paid steps only), "credits": int (Gradium credits spent, voice; Tavily credits, facts),
    "cached": bool,
    "failed": [str] (describe and venue)}. A voice clip that fails doesn't fail the build: its line keeps the estimate.
    Raises BuildFailed when a step fails, gemini.PaidCallBlocked when a needed call is blocked. Returns the episode."""
    day = pathlib.Path(day)
    failed = {}

    def step(key, status, info):
        if status == "error" or (status == "done" and info.get("failed")):
            failed.setdefault(key, info)
        if on_step:
            on_step(key, status, info)

    def stop_on_failure():
        for key, _ in STEPS:   # the first failed step, in build order
            if key in failed:
                info = failed[key]
                detail = info.get("detail", "")
                if info.get("failed"):
                    detail = f"{detail}: {info['failed'][0]}"
                raise BuildFailed(f"{LABELS[key]} failed: {detail}")

    run_day.run(day, on_step=step)
    stop_on_failure()
    facts.run(day, on_step=step)   # a failed search doesn't fail the build: that place gets no background

    results = script.run(day, [genre], model, on_step=step)
    if (genre, model) not in results:
        raise BuildFailed(failed.get("script", {}).get("detail") or "The narrator script failed.")

    cached = awards.cache_file(day, genre).exists()
    step("awards", "running", {"detail": "cached" if cached else "1 call"})
    aw = awards.ceremony(day, genre)
    step("awards", "done", {"detail": f"{len(aw['awards'])} awards" + (" · cached" if cached else ""),
                            "cost": 0.0 if cached else aw["meta"]["cost"], "cached": cached})

    trips.run(day, genre, on_step=step)   # a failed call doesn't fail the build: the trips stay silent
    voice.run(day, genre, export.episode(day, genre), on_step=step)

    step("export", "running", {})
    _, ep = export.export(day, genre)
    secs = ep["day"]["narration_seconds"]
    stops = sum(len(p["chapter"]["stops"]) for p in ep["places"])
    step("export", "done", {"detail": f"{len(ep['places'])} places · {stops} stops · {secs // 60} min {secs % 60} s"})
    return ep
