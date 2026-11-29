"""The photo pipeline from the command line, on any day folder. Run from the repo root:

    .venv/bin/python backend/cli.py run-day testdata/berlin-day                  # steps 0-4: places ... venue
    .venv/bin/python backend/cli.py facts testdata/berlin-day                     # background per place (Tavily)
    .venv/bin/python backend/cli.py script testdata/berlin-day --genre all --model both
    .venv/bin/python backend/cli.py awards testdata/berlin-day --genre all
    .venv/bin/python backend/cli.py awards testdata/berlin-day --genre nature --plan  # who gets what, no call (free)
    .venv/bin/python backend/cli.py voice testdata/berlin-day --genre sports        # the narrator's clips (Gradium)
    .venv/bin/python backend/cli.py export testdata/berlin-day --genre all --app-js out/episodes.js
    .venv/bin/python backend/cli.py route testdata/berlin-day
    .venv/bin/python backend/cli.py map testdata/berlin-day                      # the map of the day (free OSM data)
    .venv/bin/python backend/cli.py eval testdata/berlin-day                     # compare with manifest.json
    .venv/bin/python backend/cli.py build testdata/berlin-day --genre nature     # what the app's Build button runs
    .venv/bin/python backend/cli.py estimate testdata/berlin-day --genre nature  # what a build would cost
    .venv/bin/python backend/cli.py pull <day id> /tmp/day                      # a Supabase day into a local folder
    .venv/bin/python backend/cli.py push /tmp/day <day id>                      # its new or changed out/ files back
    .venv/bin/python backend/cli.py move <day id> --host-user <auth user id>    # a local day into Supabase, same id
    .venv/bin/python backend/cli.py give-day <day id> --to-user <auth user id>  # a Supabase day to another host login

Every command calls the same service functions as the app's build job (services/), with the same cache in <day>/out/.

Money: paid Gemini, Tavily and Gradium calls are blocked by default. Every command runs inside gemini.paid_calls_blocked(), so a missing
cache entry stops the command with an error instead of spending money. Commands that may call them (run-day, script,
facts, awards, voice, build) take --allow-paid: the CLI then prints the cost estimate (dollars for Gemini, credits for Gradium)
and asks for "y" before it calls anything (--yes skips the question). With nothing to pay it runs blocked anyway.

pull and push copy a day between the Supabase backend and a local folder, e.g. for a paid build from the terminal
(pull, build --allow-paid, push). move copies a day of the local backend (backend/data or $REMEMBER_WHEN_DATA_DIR) into
Supabase for good (tools/move_day.py). give-day makes another login the host of a Supabase day. They read
DATABASE_URL, SUPABASE_URL and SUPABASE_SECRET_KEY from the environment, else from the repo's .env
(store.load_env_file).
"""
import argparse
import json
import os
import pathlib
import sys

from services import build as B
from services import awards, basemap, export, facts, gemini, route, run_day, script, trips, voice
from services.script import GENRES, MODELS


def genres_of(g):
    return list(GENRES) if g == "all" else [g]


def usd(x):
    return f"${x:.2f}" if x == 0 or x >= 0.1 else f"${x:.3f}"


def print_estimate(est):
    print(f"{est['photos']} photos, {est['places']} places")
    for s in est["steps"]:
        if s["key"] == "map":   # free, but it may ask OpenStreetMap (Overpass)
            print(f"  {s['label']:<40} {'cached' if s['cached'] else str(s['calls']) + ' requests':>10}  free")
        if s["paid"]:
            price = (f"{s['credits']:,} Gradium credits" if s["key"] == "voice" else
                     f"{usd(s['cost'])} ({s['credits']} Tavily credits)" if s["key"] == "facts" and s["credits"] else usd(s["cost"]))
            print(f"  {s['label']:<40} {'cached' if s['cached'] else str(s['calls']) + ' call' + ('s' if s['calls'] != 1 else ''):>10}"
                  f"  {price}")
    for w in est["warnings"]:
        print("  warning:", w)
    print(f"  {'Total':<40} {'':>10}  {usd(est['total'])}" + (f" + {est['credits']:,} Gradium credits" if est.get("credits") else ""))


def guarded(a, estimate, work):
    """Run work() inside the paid-call guard, unless --allow-paid: then show estimate() and ask before running it."""
    if not getattr(a, "allow_paid", False):
        with gemini.paid_calls_blocked():
            return work()
    est = estimate()
    print_estimate(est)
    if not est["paid"]:
        print("Everything is cached: running with paid calls blocked anyway.")
        with gemini.paid_calls_blocked():
            return work()
    if not a.yes:
        what = " and ".join(x for x in (f"Gemini and Tavily calls for about {usd(est['total'])}" if est["total"] else "",
                                        f"Gradium calls for about {est['credits']:,} credits" if est.get("credits") else "") if x)
        answer = input(f"This makes paid {what}. Type y to go on: ")
        if answer.strip().lower() != "y":
            print("Stopped. Nothing was spent.")
            return 1
    return work()


# ------------------------------------------------------------------ commands
def cmd_run_day(a):
    def work():
        failed = []
        run_day.run(a.day, a.redo, on_step=lambda key, status, info: failed.extend(info.get("failed") or []))
        return 1 if failed else 0

    return guarded(a, lambda: B.estimate(a.day, [], steps=["describe", "venue", "review"], redo=a.redo), work)


def cmd_facts(a):
    def work():
        res = facts.run(a.day, on_step=lambda k, status, info: print(f"[facts] {status}: {info.get('detail', '')}", flush=True))
        return 1 if res["failed"] else 0

    return guarded(a, lambda: B.estimate(a.day, [], steps=["facts"]), work)


def cmd_script(a):
    models = list(MODELS) if a.model == "both" else [a.model]
    genres = genres_of(a.genre)

    def work():
        results = script.run(a.day, genres, a.model, a.redo)
        return 0 if len(results) == len(genres) * len(models) else 1

    return guarded(a, lambda: B.estimate(a.day, genres, script_models=models, steps=["script"],
                                         redo="script" if a.redo else None), work)


def print_plan(p):
    names = p["people"]
    print(f"{p['genre']}: {len(p['awards'])} awards of {len(p['eligible'])} eligible, star of the day: "
          f"{names[p['star']] if p['star'] else 'nobody'}"
          f" ({'ceremony cached' if p['cached'] else 'not cached: the awards call writes its lines, about $0.04'})")
    for i, e in enumerate(p["awards"], 1):
        print(f"  {i}. {e['name']:<20} {names[e['winner']]:<10} {e['why']}" + ("  (extra)" if e["extra"] else ""))
    given = {e["winner"] for e in p["awards"]}
    left = [n for k, n in names.items() if k not in given]
    if left:
        print("  no award:", ", ".join(left))
    given_ids = {e["id"] for e in p["awards"]}
    others = [e for e in p["eligible"] if e["id"] not in given_ids]
    if others:
        print("  not given:", "; ".join(f"{e['name']} ({names[e['winner']]})" for e in others))


def cmd_awards(a):
    genres = genres_of(a.genre)
    if a.plan:   # code only: the set and the winners, from the cache files; no model call
        with gemini.paid_calls_blocked():
            for g in genres:
                print_plan(awards.plan(a.day, g))
        return 0

    def work():
        return 0 if len(awards.run(a.day, genres, a.redo)) == len(genres) else 1

    return guarded(a, lambda: B.estimate(a.day, genres, steps=["awards"], redo="awards" if a.redo else None), work)


def cmd_trips(a):
    """The narrator's trip lines (the Neon script must be cached), printed."""
    genres = genres_of(a.genre)

    def work():
        for g in genres:
            res = trips.write(a.day, g, a.redo)
            if res is None:
                print(f"{g}: no trips (or no script yet)"); continue
            took = "cached, no call" if res["cached"] else f"{res['meta']['seconds']} s, ${res['meta']['cost']:.3f}"
            print(f"{g}: {took}, problems {res['problems'] or 'none'}")
            for i, x in enumerate(res["lines"], 1):
                print(f"  {i}. {x}")
        return 0

    return guarded(a, lambda: B.estimate(a.day, genres, steps=["trips"], redo="trips" if a.redo else None), work)


def cmd_voice(a):
    """The narrator's clips for the episode as the cache has it now (script and ceremony must be cached), then the
    episode file again with them."""
    def work():
        res = voice.run(a.day, a.genre, export.episode(a.day, a.genre),
                        on_step=lambda k, status, info: print(f"[voice] {status}: {info.get('detail', '')}", flush=True))
        f, ep = export.export(a.day, a.genre)
        print(f"{f}: timing {ep['timing']['source']}, narration {ep['day']['narration_seconds'] // 60} min "
              f"{ep['day']['narration_seconds'] % 60} s")
        return 1 if res["failed"] else 0

    return guarded(a, lambda: B.estimate(a.day, [a.genre], steps=["voice"]), work)


def cmd_export(a):
    with gemini.paid_calls_blocked():   # export only reads the cache
        export.run(a.day, genres_of(a.genre), a.app_js)
    return 0


def cmd_route(a):
    with gemini.paid_calls_blocked():   # free OSRM lookups, no Gemini
        route.run(a.day, a.redo)
    return 0


def cmd_map(a):
    with gemini.paid_calls_blocked():   # free Overpass lookups, no Gemini
        basemap.run(a.day)
    return 0


def cmd_eval(a):
    from tools import eval_day
    with gemini.paid_calls_blocked():
        eval_day.main(a.day)
    return 0


def cmd_build(a):
    def on_step(key, status, info):
        if status in ("done", "error"):
            cost = f" · ${info['cost']:.3f}" if info.get("cost") else ""
            print(f"[{key}] {status}: {info.get('detail', '')}{cost}", flush=True)

    def work():
        ep = B.build(a.day, a.genre, on_step=on_step)
        print(f"{pathlib.Path(a.day) / 'out' / f'episode-{a.genre}.json'}: \"{ep['day']['title']}\"")
        return 0

    return guarded(a, lambda: B.estimate(a.day, [a.genre]), work)


def cmd_estimate(a):
    with gemini.paid_calls_blocked():   # reads cache files only
        print_estimate(B.estimate(a.day, genres_of(a.genre)))
    return 0


# ------------------------------------------------------------------ Supabase days
def supabase_env():
    """Point store.py at the Supabase backend, with the settings from the environment (else .env). Says which."""
    os.environ["REMEMBER_WHEN_BACKEND"] = "supabase"
    import store
    import store_pg

    store_pg.check_config()
    print(f"Backend: {store.describe()}", file=sys.stderr)


def cmd_pull(a):
    """A Supabase day into a new folder in the pipeline's layout (dayfolder.pull)."""
    import dayfolder
    import store

    supabase_env()
    with store.repo() as r:
        day = r.day(a.day_id)
    if day is None:
        print(f"No day with id {a.day_id!r}.", file=sys.stderr)
        return 1
    try:
        pulled = dayfolder.pull(a.day_id, a.folder)
    except (ValueError, FileNotFoundError) as exc:
        print(exc, file=sys.stderr)
        return 1
    (a.folder / dayfolder.PULLED).write_text(json.dumps({"day": a.day_id, "out": pulled}, indent=1) + "\n")
    n = sum(1 for _ in (a.folder / "photos").glob("*/*"))
    print(f"{a.folder}: {day['name']!r} ({a.day_id}), genre {day['genre']}: {n} photos, {len(pulled)} out/ files")
    print(f"Next: cli.py estimate {a.folder} --genre {day['genre']}, then build, then cli.py push {a.folder} {a.day_id}")
    return 0


def cmd_push(a):
    """The folder's new or changed out/ files to a Supabase day, and the photos it doesn't have yet."""
    import dayfolder
    import days
    import files
    import jobs
    import store

    supabase_env()
    mark_file = a.folder / dayfolder.PULLED
    mark = json.loads(mark_file.read_text()) if mark_file.is_file() else None
    if mark and mark.get("day") != a.day_id:
        print(f"{a.folder} was pulled from day {mark.get('day')!r}, not {a.day_id!r}. Nothing was pushed.", file=sys.stderr)
        return 1
    jobs.recover(a.day_id)
    with store.repo() as r:
        day = r.day(a.day_id)
        if day is None:
            print(f"No day with id {a.day_id!r}.", file=sys.stderr)
            return 1
        last = r.latest_job(a.day_id)
        if last is not None and last["status"] in ("queued", "running"):
            print("The app is building this day right now. Push when it's done.", file=sys.stderr)
            return 1
        people = {p["id"] for p in r.people(a.day_id)}
        known = {p["file"] for p in r.photos(a.day_id)}
    fs = files.SupabaseFiles()

    # photos the day doesn't have yet (as stored in the folder), with their rows and 640 px copies
    added, skipped = [], []
    for path in sorted((a.folder / "photos").glob("*/*")):
        rel = path.relative_to(a.folder).as_posix()
        pid = path.parent.name
        if path.suffix.lower() not in (".jpg", ".jpeg") or rel in known:
            continue
        if pid not in people:
            skipped.append(f"{rel} (no person {pid!r} in the day)")
            continue
        data = path.read_bytes()
        with days._lock, store.repo() as r:
            if days.free_supabase_name(r, a.day_id, pid, path.name, data, data) != path.name:
                skipped.append(f"{rel} (already in the day, or its name is taken)")
                continue
            fs.put(a.day_id, rel, data)
            thumb = days.small_copy(data, files.THUMB_W)
            if thumb:
                fs.put(a.day_id, files.thumb_rel(rel), thumb)
            with r.tx():
                days.insert_photo(r, a.day_id, pid, path.name, data)
        added.append(rel)

    # out/: compared with what Storage has now (its MD5s); deleted remotely only what was pulled and is gone here
    remote = {rel: dayfolder.etag_md5(meta) for rel, meta in fs.list(a.day_id, "out").items()}
    deletable = {rel: h for rel, h in (mark or {}).get("out", {}).items() if remote.get(rel) == h}
    res = dayfolder.push_out(a.day_id, a.folder, remote, deletable)
    # a pushed episode is the one people watch: the newest episode file's genre (days.episode_genre; the folder may hold
    # other genres' older files from comparisons)
    if any(rel.startswith("out/episode-") for rel in res["uploaded"]):
        newest = max((a.folder / "out").glob("episode-*.json"), key=lambda f: f.stat().st_mtime)
        genre = newest.stem.removeprefix("episode-")
        if genre in days.GENRES:
            with store.repo() as r, r.tx():
                r.update_day(a.day_id, episode_genre=genre)
            print(f"{a.day_id}: the episode to watch is {genre}")
    if mark is not None:   # what Storage has now, for the next push's deletions
        mark["out"] = dayfolder.out_files(a.folder)
        mark_file.write_text(json.dumps(mark, indent=1) + "\n")
    print(f"{a.day_id}: {len(added)} photos added, {len(res['uploaded'])} out/ files uploaded, {len(res['deleted'])} deleted")
    for line in skipped:
        print("  skipped:", line)
    return 0


def cmd_move(a):
    """A local day (SQLite and its folder) into Supabase with the same id, free to build there (tools/move_day.py)."""
    from tools import move_day

    supabase_env()
    try:
        est = move_day.move(a.day_id, a.host_user)
    except move_day.Refused as exc:
        print(exc, file=sys.stderr)
        return 1
    print(f"Moved {a.day_id} into Supabase. A build there would cost:" if est else f"Moved {a.day_id} (no photos yet).")
    if est:
        print_estimate(est)
    return 0


def cmd_give_day(a):
    """A Supabase day to another login: it becomes the host, and the host person becomes theirs (e.g. the Berlin and
    New York days on lore for the test user). Ends with the day's estimate, as move does: only logins change, so
    people.json and the cache stay as they were and it should still say $0.00."""
    import uuid

    import dayfolder
    import store_pg
    from tools import move_day

    supabase_env()
    try:
        user = str(uuid.UUID(a.to_user))
    except ValueError:
        print(f"--to-user must be a Supabase auth user id (a UUID), not {a.to_user!r}.", file=sys.stderr)
        return 1
    with store_pg.PgRepo() as r:
        day = r.day(a.day_id)
        if day is None:
            print(f"No day with id {a.day_id!r}.", file=sys.stderr)
            return 1
        if not r.user_exists(user):
            print(f"No Supabase auth user {user}.", file=sys.stderr)
            return 1
        try:
            with r.tx():
                before = r.give_day(a.day_id, user)
        except ValueError as exc:
            print(exc, file=sys.stderr)
            return 1
        old_host_left = before["host_user"] != user and r.person_of_user(a.day_id, before["host_user"]) is None
    person = before["host_person"]
    print(f"{a.day_id}: {user} is the host now" + (f", and the host person {person!r} is theirs." if person else
                                                   " (the day has no host person yet)."))
    if before["host_user"] != user:
        print(f"  The earlier host login {before['host_user']} no longer hosts it"
              + (" and has no person in it, so it can't open the day any more." if old_host_left else "."))
    with dayfolder.Workdir(a.day_id) as work:   # downloaded as a build sees it
        est = move_day.estimate(work.path, day["genre"])
    if est:
        print("A build there would cost:")
        print_estimate(est)
    else:
        print("No photos yet.")
    return 0


# ------------------------------------------------------------------ arguments
def parser():
    ap = argparse.ArgumentParser(prog="cli.py", description="The photo pipeline on a day folder. Paid Gemini calls are blocked unless --allow-paid.")
    sub = ap.add_subparsers(dest="cmd", required=True, metavar="command")

    def add(name, fn, help, paid=False):
        p = sub.add_parser(name, help=help)
        p.add_argument("day", type=pathlib.Path, help="the day folder: photos/<person>/*.jpg, selfies/, people.json, out/")
        if paid:
            p.add_argument("--allow-paid", action="store_true",
                           help="allow paid Gemini or Gradium calls for what isn't cached: shows the estimate and asks first")
            p.add_argument("--yes", action="store_true", help="with --allow-paid: don't ask")
        p.set_defaults(fn=fn)
        return p

    p = add("run-day", cmd_run_day, "steps 0-4: places, names, route, map, sort out, faces, describe, venue", paid=True)
    p.add_argument("--redo", choices=["describe", "venue", "review"], help="ignore cached results from this step on (paid)")
    add("facts", cmd_facts, "step 5a: background facts per place for the narrator, one Tavily search each (paid, credits)",
        paid=True)
    p = add("script", cmd_script, "step 5: the narrator's script per genre, and out/script/review.html", paid=True)
    p.add_argument("--genre", default="nature", choices=list(GENRES) + ["all"])
    p.add_argument("--model", default="neon", choices=list(MODELS) + ["both"])
    p.add_argument("--redo", action="store_true", help="write the scripts again (paid)")
    p = add("awards", cmd_awards, "step 6: the award ceremony per genre", paid=True)
    p.add_argument("--genre", default="nature", choices=list(GENRES) + ["all"])
    p.add_argument("--redo", action="store_true", help="write the ceremony again (paid)")
    p.add_argument("--plan", action="store_true", help="only show the awards code picks and who gets them (free, no call)")
    p = add("trips", cmd_trips, "step 6a: one short narrator line per trip between places, per genre", paid=True)
    p.add_argument("--genre", default="nature", choices=list(GENRES) + ["all"])
    p.add_argument("--redo", action="store_true", help="write the trip lines again (paid)")
    p = add("voice", cmd_voice, "step 6b: the narrator's voice, one Gradium clip per line not cached yet (paid, credits)", paid=True)
    p.add_argument("--genre", default="nature", choices=list(GENRES))
    p = add("export", cmd_export, "step 7: the episode file per genre, from the cache (free)")
    p.add_argument("--genre", default="nature", choices=list(GENRES) + ["all"])
    p.add_argument("--app-js", help="also write the episodes as window.EPISODES to this .js file")
    p = add("route", cmd_route, "step 0c: the routes between places, from out/day.json (free OSRM lookups)")
    p.add_argument("--redo", action="store_true", help="look the routes up again")
    add("map", cmd_map, "step 0d: the map of the day from OpenStreetMap, from out/day.json and out/route.json (free, cached)")
    add("eval", cmd_eval, "compare out/day.json with the test day's manifest.json (free)")
    p = add("build", cmd_build, "the app's build: run-day, script (Neon), awards and export for one genre", paid=True)
    p.add_argument("--genre", default="nature", choices=list(GENRES))
    p = add("estimate", cmd_estimate, "what a build would cost, from the cache files (no calls)")
    p.add_argument("--genre", default="nature", choices=list(GENRES) + ["all"])

    p = sub.add_parser("pull", help="a Supabase day into a new local folder: photos, selfies, people.json, out/")
    p.add_argument("day_id", help="the day's id")
    p.add_argument("folder", type=pathlib.Path, help="a new or empty folder")
    p.set_defaults(fn=cmd_pull)
    p = sub.add_parser("push", help="a folder's new or changed out/ files (and photos the day lacks) to a Supabase day")
    p.add_argument("folder", type=pathlib.Path, help="the day folder, usually one made by pull")
    p.add_argument("day_id", help="the day's id")
    p.set_defaults(fn=cmd_push)
    p = sub.add_parser("move", help="a local day (SQLite and its folder) into Supabase with the same id, free to build there")
    p.add_argument("day_id", help="the local day's id (backend/data/days/<id>)")
    p.add_argument("--host-user", required=True, help="the Supabase auth user id (UUID) who becomes the host")
    p.set_defaults(fn=cmd_move)
    p = sub.add_parser("give-day", help="a Supabase day to another login: its host, and the host person's login")
    p.add_argument("day_id", help="the day's id")
    p.add_argument("--to-user", required=True, help="the Supabase auth user id (UUID) who becomes the host")
    p.set_defaults(fn=cmd_give_day)
    return ap


def main(argv=None):
    a = parser().parse_args(argv)
    folder = a.folder if a.cmd == "push" else getattr(a, "day", None)
    if folder is not None and not folder.is_dir():
        print(f"No day folder at {folder}", file=sys.stderr)
        return 1
    try:
        return a.fn(a) or 0
    except gemini.PaidCallBlocked as exc:
        print(f"Stopped before a paid call: {exc}. Nothing was spent. Rerun with --allow-paid to see the estimate and "
              "confirm.", file=sys.stderr)
        return 2
    except (B.NoPhotos, B.BuildFailed) as exc:
        print(exc, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
