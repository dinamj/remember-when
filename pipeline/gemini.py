"""Small Gemini generateContent helper for JSON output. Standard library only. Reads GEMINI_API_KEY from .env."""
import base64
import json
import pathlib
import re
import time
import urllib.error
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
API = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
# USD per 1M tokens [input, output incl. thinking], official pricing page
PRICES = {"gemini-3.8-flash": (0.75, 3.75), "gemini-4-hydrogen": (1.5, 7.5), "gemini-4-neon": (3, 15), "gemini-4-carbon": (2, 10)}


def api_key():
    for line in (ROOT / ".env").read_text().splitlines():
        m = re.match(r"\s*GEMINI_API_KEY\s*=\s*(.*)\s*$", line)
        if m:
            return m.group(1).strip().strip('"').strip("'")
    raise SystemExit("GEMINI_API_KEY missing in .env")


def image_part(path):
    p = pathlib.Path(path)
    mime = {".webp": "image/webp", ".png": "image/png"}.get(p.suffix.lower(), "image/jpeg")
    return {"inline_data": {"mime_type": mime, "data": base64.b64encode(p.read_bytes()).decode()}}


def cost(model, usage):
    pin, pout = PRICES.get(model, (0, 0))
    out = (usage.get("candidatesTokenCount") or 0) + (usage.get("thoughtsTokenCount") or 0)
    return ((usage.get("promptTokenCount") or 0) * pin + out * pout) / 1e6


def generate_json(model, system, parts, schema, thinking="low", retries=3):
    """Returns (data, meta). parts: list of {'text': ...} / image_part(...)."""
    body = {
        "system_instruction": {"parts": [{"text": system}]},
        "contents": [{"role": "user", "parts": parts}],
        "generationConfig": {"responseMimeType": "application/json", "responseJsonSchema": schema, "maxOutputTokens": 65536},
    }
    if thinking:
        body["generationConfig"]["thinkingConfig"] = {"thinkingLevel": thinking}
    req = urllib.request.Request(API.format(model=model), data=json.dumps(body).encode(), method="POST",
                                 headers={"Content-Type": "application/json", "x-goog-api-key": api_key()})
    for attempt in range(retries + 1):
        t0 = time.time()
        try:
            with urllib.request.urlopen(req, timeout=1200) as r:
                resp = json.load(r)
            break
        except urllib.error.HTTPError as e:
            msg = f"HTTP {e.code}: {e.read().decode()[:500]}"
            if e.code in (429, 500, 503) and attempt < retries:
                time.sleep(4 * (attempt + 1)); continue
            raise RuntimeError(msg)
    cand = (resp.get("candidates") or [{}])[0]
    text = "".join(p.get("text", "") for p in cand.get("content", {}).get("parts", []) if not p.get("thought"))
    usage = resp.get("usageMetadata", {})
    meta = {"model": model, "seconds": round(time.time() - t0, 1), "finish": cand.get("finishReason"),
            "usage": usage, "cost": round(cost(model, usage), 5)}
    return json.loads(text), meta
