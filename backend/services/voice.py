"""Step 6b: the narrator's voice. One Gradium clip per spoken line of the episode, cached in <day>/out/voice/.

    .venv/bin/python backend/cli.py voice testdata/berlin-day --genre sports --allow-paid

Spoken lines (spoken()): the cold open, each place's intro, each stop's line, each trip's line (trips.py), the
closing, and the ceremony's intro, teases, winners' names ("Ben!"), award lines, "And the star of the day is…", the
star's name and the outro. Not spoken: photo captions (shown for photos on the way, as text), award "why" (the card's
text), and the player's hints ("Press play to watch …", "Paused").
A name called out more than once ("Ben!" for two awards and as the star) is one clip: clips are keyed by text.

Cache: out/voice/<key>.ogg (Ogg Opus) and out/voice/<key>.json (text, voice, settings, length, Gradium's text
segments). The key hashes the text, voice_id, settings, model and format (cache_key), so the same line in the same
voice is never paid for twice, a rebuild with nothing changed makes no call, and a changed script pays only for its
changed lines. The .json is written last: it marks the clip as cached.

Money: 1 credit per character. The Berlin test day speaks 3,100-3,400 characters per genre.
"""
import hashlib
import json
import pathlib
import subprocess
from concurrent.futures import ThreadPoolExecutor

from . import gradium

# One voice per genre (picked after a listening test). Settings are Gradium's
# json_config: padding_bonus (negative is faster, default 0), temp (lower is more stable, default 0.7).
VOICES = {
    "nature": ("x69x43aS-5mVLCX2", {}),        # Christian
    "true-crime": ("fs2Qj_X2Z2WvWJSU", {}),    # Christopher
    "reality": ("SG3KnxbSOkkrY097", {}),       # Lauren
    "sports": ("W5htOuyiFI4Fwhxs", {"padding_bonus": -0.5, "temp": 0.5}),   # Hunter; faster, more stable (values: suggestion)
    "fairy-tale": ("KRo-uwfno-KcEgBM", {}),    # Abigail
}
# Played faster than Gradium speaks, by ffmpeg's atempo (pitch stays). Nature 10% faster: Gradium's own
# speed setting, padding_bonus, made Christian at most ~9% faster, and only at -4.0, the end of its range.
TEMPO = {"nature": 1.1}
PAD = 0.2          # seconds the player stays on a line after its clip ends (the clips already end in ~0.85 s of silence)
WORKERS = 2         # Gradium's free plan allows 2 sessions at once
CHARS_PER_EPISODE = 3700   # estimate for a script not written yet: the Berlin and New York days speak 3,100-3,464, plus
                           # about 200 for the trip lines and the names called out


def spoken(ep):
    """The episode's spoken lines in playing order: the line dicts ({text, seconds, ...}) themselves, so attach() can
    fill them in. Lines with no text are left out."""
    out = [ep.get("cold_open")]
    for p in ep.get("places", []):
        ch = p.get("chapter") or {}
        out += [ch.get("intro")] + ch.get("stops", [])
    out += [t.get("line") for t in ep.get("travels", [])]   # played between the places, listed after them
    out.append(ep.get("closing"))
    aw = ep.get("awards")
    if aw:
        out.append(aw.get("intro"))
        for a in aw.get("items", []):
            out += [a.get("tease"), a.get("reveal"), a.get("line")]
        out += [aw.get("star_intro"), aw.get("star_reveal"), aw.get("outro")]
    return [x for x in out if isinstance(x, dict) and (x.get("text") or "").strip()]


def cache_key(text, voice_id, config, tempo=1.0):
    key = {"text": text, "voice": voice_id, "config": config, "model": gradium.MODEL, "format": gradium.FORMAT}
    if tempo != 1.0:   # only then, so the clips cached before TEMPO keep their keys
        key["tempo"] = tempo
    if config:   # older clips were made without their settings (gradium.tts sent them as an object)
        key["config_sent"] = True
    blob = json.dumps(key, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(blob.encode()).hexdigest()[:20]


def clip_key(genre, text):
    voice_id, config = VOICES[genre]
    return cache_key(text, voice_id, config, TEMPO.get(genre, 1.0))


def retime(data, meta, tempo):
    """The clip played `tempo` times as fast (ffmpeg atempo, same pitch), with its length and text timings to match."""
    if tempo == 1.0:
        return data, meta
    r = subprocess.run(["ffmpeg", "-v", "error", "-i", "pipe:0", "-filter:a", f"atempo={tempo}", "-c:a", "libopus",
                        "-b:a", "64k", "-ar", "48000", "-f", "ogg", "pipe:1"], input=data, capture_output=True,
                       check=True, timeout=60)
    segments = [{**s, "start_s": round(s["start_s"] / tempo, 3), "stop_s": round(s["stop_s"] / tempo, 3)}
                for s in meta["segments"]]
    return r.stdout, {**meta, "seconds": round(meta["seconds"] / tempo, 3), "segments": segments, "tempo": tempo}


def meta_file(out, key):
    return pathlib.Path(out) / "voice" / f"{key}.json"


def cached(out, genre, text):
    """The clip's meta if this line is cached in this genre's voice, else None."""
    key = clip_key(genre, text)
    f = meta_file(out, key)
    if not (f.is_file() and f.with_suffix(".ogg").is_file()):
        return None
    try:
        return {**json.loads(f.read_text()), "key": key}
    except ValueError:
        return None


def todo(out, genre, ep):
    """The distinct texts of the episode's spoken lines that have no cached clip yet, in playing order."""
    texts = dict.fromkeys(x["text"] for x in spoken(ep))
    return [t for t in texts if cached(out, genre, t) is None]


def enabled():
    """Whether the voice step runs: only with GRADIUM_API_KEY in .env (else episodes keep estimated line lengths)."""
    return gradium.api_key(required=False) is not None


def attach(ep, out, genre):
    """Each spoken line with a cached clip gets audio (the clip's day-relative path) and seconds (its real length plus
    PAD); the others keep their estimate. Sets ep["timing"]["source"]: "audio" (all), "mixed" or "estimate"."""
    lines = spoken(ep)
    n = 0
    for x in lines:
        c = cached(out, genre, x["text"])
        if c:
            x["audio"] = f"out/voice/{c['key']}.ogg"
            x["seconds"] = round(c["seconds"] + PAD, 2)
            n += 1
    ep["timing"]["source"] = "audio" if lines and n == len(lines) else "mixed" if n else "estimate"
    if n:
        ep["timing"]["voice"] = VOICES[genre][0]
    return n


def run(day, genre, ep, on_step=None):
    """Voices the episode's lines that aren't cached. Returns {"calls", "credits", "failed"}. Without GRADIUM_API_KEY:
    nothing (the step says so)."""
    out = pathlib.Path(day) / "out"

    def step(status, **info):
        if on_step:
            on_step("voice", status, info)

    if not enabled():
        step("done", detail="no GRADIUM_API_KEY: narration without voice", cached=True)
        return {"calls": 0, "credits": 0, "failed": []}
    texts = todo(out, genre, ep)
    total = len(dict.fromkeys(x["text"] for x in spoken(ep)))
    if not texts:
        step("done", detail=f"{total} lines · cached", cached=True)
        return {"calls": 0, "credits": 0, "failed": []}
    chars = sum(len(t) for t in texts)
    step("running", detail=f"{len(texts)} lines, {chars} characters")
    voice_id, config = VOICES[genre]
    tempo = TEMPO.get(genre, 1.0)
    (out / "voice").mkdir(parents=True, exist_ok=True)

    def one(text):
        data, meta = retime(*gradium.tts(text, voice_id, config), tempo)
        key = cache_key(text, voice_id, config, tempo)
        meta_file(out, key).with_suffix(".ogg").write_bytes(data)
        meta_file(out, key).write_text(json.dumps({"text": text, "voice_id": voice_id, "config": config,
                                                   "model": gradium.MODEL, "format": gradium.FORMAT, **meta},
                                                  indent=1, ensure_ascii=False))
        return meta["credits"]

    failed, spent = [], 0
    with ThreadPoolExecutor(WORKERS) as pool:
        futures = [(t, pool.submit(one, t)) for t in texts]
        for t, f in futures:
            try:
                spent += f.result()
            except Exception as exc:
                if isinstance(exc, gradium.gemini.PaidCallBlocked):
                    raise
                failed.append(f"{t[:40]}…: {exc}")
    detail = f"{len(texts) - len(failed)} of {len(texts)} lines voiced · {spent} credits"
    if failed:   # not a failed build: those lines keep their estimated length, and the next build tries them again
        detail += f" · {len(failed)} failed"
        print("[voice] failed:", *failed, sep="\n  ", flush=True)
    step("done", detail=detail, credits=spent)
    return {"calls": len(texts), "credits": spent, "failed": failed}
