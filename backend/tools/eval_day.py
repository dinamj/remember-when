"""Compare the pipeline's out/day.json with the test day's ground truth (manifest.json). Free: reads files only.

    .venv/bin/python backend/cli.py eval testdata/berlin-day
"""
import itertools
import json
import pathlib
import sys


def main(day):
    day = pathlib.Path(day)
    got = json.loads((day / "out/day.json").read_text())
    truth = {m["file"]: m for m in json.loads((day / "manifest.json").read_text())["photos"]}
    ph = got["photos"]
    T = lambda p: truth[p["file"]]
    print(f"# {day.name}: {len(ph)} photos")

    # places: majority truth place per found place
    ok = 0
    for pl in got["places"]:
        ts = [T(p)["place"] for p in ph if p["place"] == pl["id"]]
        maj = max(set(ts), key=ts.count); ok += ts.count(maj)
        print(f"- {pl['id']}: {len(ts)} photos, true place {maj} ({ts.count(maj)}/{len(ts)})")
    print(f"places: {ok}/{len(ph)} photos in the right place")

    # blur and bursts
    tb = {p["file"] for p in ph if T(p)["blurry"]}; gb = {p["file"] for p in ph if p["blurry"]}
    print(f"blurry: found {len(gb & tb)}/{len(tb)}, false alarms {len(gb - tb)}")
    pairs = lambda key, src: {frozenset((a["file"], b["file"])) for a, b in itertools.combinations(ph, 2)
                              if src(a) and src(a) == src(b)}
    tp, gp = pairs("burst", lambda p: T(p)["burst"]), pairs("burst", lambda p: p["burst"])
    print(f"bursts (photo pairs): found {len(gp & tp)}/{len(tp)}, false {len(gp - tp)}")

    # faces
    def face_stats(sel):
        tp = fp = fn = 0
        for p in sel:
            g = {f["person"] for f in p["faces"] if f.get("person")}; t = set(T(p)["people"])
            tp += len(g & t); fp += len(g - t); fn += len(t - g)
        return tp, fp, fn
    for label, sel in (("all photos", ph), ("photos sent to the AI", [p for p in ph if p["analyze"]])):
        tp_, fp_, fn_ = face_stats(sel)
        print(f"faces, {label}: precision {tp_ / max(1, tp_ + fp_):.2f}, recall {tp_ / max(1, tp_ + fn_):.2f} (TP {tp_}, FP {fp_}, FN {fn_})")
    probable = [(p["id"], f["person"], f["sim"]) for p in ph for f in p["faces"] if f.get("match") == "probable"]
    print(f"probable matches: {probable}")

    # descriptions
    d = [p for p in ph if p.get("description")]
    names = {v.lower(): k for k, v in got["people"].items()}
    extra = [(p["id"], n["name"]) for p in d for n in p["description"]["people"]
             if names.get(n["name"].lower()) not in T(p)["people"]]
    print(f"described: {len(d)}; names in descriptions not in the photo: {extra or 'none'}")
    for p in d:
        if T(p)["place_shot"]:
            print(f"  place shot {p['id']} ({T(p)['id']}): {p['description']['shot_type']}, visibility {p['description']['venue_visibility']}")

    # venues
    for pl in got["places"]:
        f = day / "out" / f"venue-{pl['id']}.json"
        if not f.exists():
            continue
        v = json.loads(f.read_text())
        imgs = v["meta"].get("images", [])
        idmap = {p["id"]: T(p)["id"] for p in ph}
        lay = json.loads((day / "out" / f"layout-{pl['id']}.json").read_text())
        print(f"venue {pl['id']}: {v['data']['venue']['kind']}, {len(v['data']['props'])} props, plinth {v['data']['plinth']['size']}, "
              f"{v['meta']['seconds']} s, ${v['meta']['cost']:.3f}, images {[idmap[i] for i in imgs]}, "
              f"types the renderer can't build yet: {lay['_meta']['unbuilt_types']}")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "testdata/berlin-day")
