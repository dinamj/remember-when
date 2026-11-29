"""Small Gradium text-to-speech helper (the narrator's voice). Standard library only. Reads GRADIUM_API_KEY from .env in
the repo root, like gemini.py reads GEMINI_API_KEY. The key goes in the x-api-key header (Bearer gives 401).

    tts(text, voice_id, json_config)   one clip: Ogg Opus bytes, its length and the text segments with their times
    credits()                          the account's credits left (free call)

Money: 1 credit per character of text sent (checked: a 20-character line cost 20 credits). tts honours
gemini.paid_calls_blocked() like every paid call, so a free build or a CLI command without --allow-paid raises
gemini.PaidCallBlocked before anything is sent.
"""
import base64
import json
import re
import time
import urllib.error
import urllib.request

from . import REPO, gemini

API = "https://api.gradium.ai/api"
MODEL = "default"      # Gradium's current production model
FORMAT = "opus"        # Ogg Opus, 48 kHz mono, about 53 kbit/s: about 2 MB for a whole episode (wav would be 10x)


def api_key(required=True):
    env = REPO / ".env"
    for line in (env.read_text().splitlines() if env.is_file() else []):
        m = re.match(r"\s*GRADIUM_API_KEY\s*=\s*(.*)\s*$", line)
        if m and m.group(1).strip().strip('"').strip("'"):
            return m.group(1).strip().strip('"').strip("'")
    if required:
        raise RuntimeError("GRADIUM_API_KEY missing in .env")
    return None


def _request(path, body=None, timeout=120):
    headers = {"x-api-key": api_key()}
    if body is not None:
        headers["Content-Type"] = "application/json"
    return urllib.request.Request(API + path, data=None if body is None else json.dumps(body).encode(),
                                  method="GET" if body is None else "POST", headers=headers)


def credits():
    """{remaining_credits, allocated_credits, billing_period, ...} of the account. Free."""
    with urllib.request.urlopen(_request("/usages/credits"), timeout=30) as r:
        return json.load(r)


def tts(text, voice_id, json_config=None, retries=3):
    """One clip of text in the voice. Returns (audio bytes, meta): meta {seconds (the clip's length, trailing silence
    included), segments [{text, start_s, stop_s}] (Gradium's text timings), request_id, credits (= len(text))}."""
    if gemini.calls_blocked():   # before the key is read or anything is sent
        raise gemini.PaidCallBlocked(f"paid calls are blocked: this would call Gradium for {len(text)} characters "
                                     "(the voice cache is missing a clip)")
    # json_config goes as a JSON string: Gradium ignores it as an object (padding_bonus 2.0 as a string
    # made a line 2.3x longer, as an object nothing changed)
    body = {"text": text, "voice_id": voice_id, "output_format": FORMAT, "model_name": MODEL, "only_audio": False,
            "json_config": json.dumps(json_config or {})}
    for attempt in range(retries + 1):
        try:
            with urllib.request.urlopen(_request("/speech/tts", body), timeout=300) as r:
                raw = r.read()
            break
        except urllib.error.HTTPError as e:
            msg = f"Gradium HTTP {e.code}: {e.read().decode(errors='replace')[:300]}"
            if e.code in (429, 500, 502, 503) and attempt < retries:
                time.sleep(3 * (attempt + 1)); continue
            raise RuntimeError(msg)
    # newline-delimited JSON: ready, audio (base64 Ogg pages, start_s/stop_s), text (segments), end_of_stream, error
    audio, segments, seconds, request_id, ended = [], [], 0.0, None, False
    for ln in raw.splitlines():
        if not ln.strip():
            continue
        m = json.loads(ln)
        kind = m.get("type")
        if kind == "ready":
            request_id = m.get("request_id")
        elif kind == "audio":
            audio.append(base64.b64decode(m["audio"]))
            seconds = max(seconds, m.get("stop_s") or 0.0)
        elif kind == "text":
            segments.append({"text": m["text"], "start_s": m["start_s"], "stop_s": m["stop_s"]})
        elif kind == "error":
            raise RuntimeError(f"Gradium error {m.get('code')}: {m.get('message')}")
        elif kind == "end_of_stream":
            ended = True
    data = b"".join(audio)
    if not ended or not data.startswith(b"OggS"):
        raise RuntimeError("Gradium sent no complete clip")
    return data, {"seconds": round(seconds, 3), "segments": segments, "request_id": request_id, "credits": len(text)}
