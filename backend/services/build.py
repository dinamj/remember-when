"""Building a day: the whole sequence the app's build job runs, and what it would cost.

    build(day, genre)      run_day.run (places ... venue), script.run (Neon), awards.ceremony, export.export
    estimate(day, genres)  the paid calls a run would make, from the cache files alone (no model call, no network)

Both the app (jobs.py) and the CLI (cli.py build / estimate) call these, so they always run the same steps.
"""
import json
import pathlib

from . import awards, export, photos, run_day, script, sortout

# USD per unit, rough figures measured on the Berlin test day (CLAUDE.md, "Paid API calls"). The one place they live.
COST_DESCRIBE_PHOTO = 0.0025   # gemini-3.8-flash, one call per photo that goes on to the AI steps
COST_VENUE_PLACE = 0.11        # gemini-4-neon, one call per site (a revisit shares its first visit's site)
COST_SCRIPT = 0.045            # gemini-4-neon, one call per genre (Flash costs less; counted the same, to be safe)
COST_AWARDS = 0.04             # gemini-4-neon, one call per genre
SCRIPT_MODEL = "neon"

# The build's steps in order, with the labels the Build screen shows.
STEPS = [
    ("places", "Reading photos"),
    ("names", "Finding places"),
    ("route", "Tracing the route between them"),
    ("sortout", "Sorting out blurry photos and retakes"),
    ("faces", "Matching faces to selfies"),
    ("describe", "Understanding what happened"),
    ("venue", "Rebuilding the places in 3D"),
    ("script", "Writing the narrator script"),
    ("awards", "Picking the awards"),
    ("export", "Putting the episode together"),
]
LABELS = dict(STEPS)
PAID_STEPS = ("describe", "venue", "script", "awards")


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
    calls are all made again).

    Cache rules (read from the steps):
    - describe: out/describe/<photo id>.json per photo with analyze=True (not blurry, best of its burst). Photo ids are
      p01, p02, ... by time order, so sort out (blur, bursts) runs here too, on the photos themselves.
    - venue: out/venue-<site>.json per site (places from photos.group_places; revisits share a site).
    - script: out/script/<genre>.<model>.json. awards: out/awards/<genre>.json.
    - None of these caches check their input: a cached file is reused even if the photos changed since.
    - places, names, route, sort out, faces and export make no paid calls (names and route use free OSM lookups,
      cached in out/places-osm.json and out/route.json).
    Raises NoPhotos if the day has none. Returns {photos, places, steps: [{key, label, paid, cached, calls, cost}],
    total, paid, warnings}."""
    folder = pathlib.Path(day)
    out = folder / "out"
    steps = set(steps or LABELS)
    pics = photos.load_day(folder) if (folder / "photos").is_dir() else []
    if not pics:
        raise NoPhotos("This day has no photos yet. Add some before building.")
    places = photos.group_places(pics)
    sortout.sort_out(pics, folder)
    ids = [f"p{i + 1:02d}" for i in range(len(pics))]
    analyze = [i for i, p in zip(ids, pics) if p["analyze"]]
    describe_todo = [i for i in analyze if redo == "describe" or not (out / "describe" / f"{i}.json").exists()]
    sites = list(dict.fromkeys(pl["site"] for pl in places))
    venue_todo = [s for s in sites if redo in ("describe", "venue") or not (out / f"venue-{s}.json").exists()]
    script_todo = [(g, m) for g in genres for m in script_models
                   if redo == "script" or not (out / "script" / f"{g}.{m}.json").exists()]
    awards_todo = [g for g in genres if redo == "awards" or not (out / "awards" / f"{g}.json").exists()]
    todo = {"describe": (len(describe_todo), COST_DESCRIBE_PHOTO), "venue": (len(venue_todo), COST_VENUE_PLACE),
            "script": (len(script_todo), COST_SCRIPT), "awards": (len(awards_todo), COST_AWARDS)}

    out_steps = []
    for key, label in STEPS:
        calls, unit = todo.get(key, (0, 0.0)) if key in steps else (0, 0.0)
        out_steps.append({"key": key, "label": label, "paid": key in PAID_STEPS, "cached": calls == 0, "calls": calls,
                          "cost": round(calls * unit, 4)})
    warnings = []
    day_json = out / "day.json"
    if day_json.exists():
        try:
            before = {p["id"]: p["file"] for p in json.loads(day_json.read_text())["photos"]}
        except (ValueError, KeyError):
            before = None
        now_ids = {i: p["file"] for i, p in zip(ids, pics)}
        if before is not None and before != now_ids:
            warnings.append("The photos changed since the last build. Cached results are matched by position, not by "
                            "photo, so some may belong to other photos.")
    total = round(sum(s["cost"] for s in out_steps), 4)
    return {"photos": len(pics), "places": len(places), "steps": out_steps, "total": total, "paid": total > 0,
            "warnings": warnings}


# ------------------------------------------------------------------ build
def build(day, genre, model=SCRIPT_MODEL, on_step=None):
    """The whole build of one genre: run_day.run (places ... venue), script.run, awards.ceremony, export.export.
    Uses and fills the cache in <day>/out/; makes paid calls only for what isn't cached (run it inside
    gemini.paid_calls_blocked() to forbid them).

    on_step(key, status, info): progress per step in STEPS, status "running", "done" or "error", info {"detail": str,
    "cost": float (USD spent now, paid steps only), "cached": bool, "failed": [str] (describe and venue)}.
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

    results = script.run(day, [genre], model, on_step=step)
    if (genre, model) not in results:
        raise BuildFailed(failed.get("script", {}).get("detail") or "The narrator script failed.")

    cached = (day / "out" / "awards" / f"{genre}.json").exists()
    step("awards", "running", {"detail": "cached" if cached else "1 call"})
    aw = awards.ceremony(day, genre)
    step("awards", "done", {"detail": f"{len(aw['awards'])} awards" + (" · cached" if cached else ""),
                            "cost": 0.0 if cached else aw["meta"]["cost"], "cached": cached})

    step("export", "running", {})
    _, ep = export.export(day, genre)
    secs = ep["day"]["narration_seconds"]
    stops = sum(len(p["chapter"]["stops"]) for p in ep["places"])
    step("export", "done", {"detail": f"{len(ep['places'])} places · {stops} stops · {secs // 60} min {secs % 60} s"})
    return ep
