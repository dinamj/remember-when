"""Small Tavily web-search helper (a hackathon partner). Standard library only. Reads TAVILY_API_KEY from .env in the
repo root, like gemini.py and gradium.py. The key goes in the Authorization header, never in a URL.

    search(query, ...)          one search: Tavily's answer plus the top results (url, title, content, score)
    cached_search(out_dir, ...) the same, filed in <day>/out/tavily/<key>.json under a hash of the request
    usage()                     the key's and the account's credits used this month (free call)

Money: basic search 1 credit, advanced 2; 1,000 free credits a month, then $0.008 per credit (docs). search
honours gemini.paid_calls_blocked() like every paid call. The build uses it through facts.py (background facts per
place for the script call).
"""
import json
import re
import time
import urllib.error
import urllib.request

from . import REPO, gemini, keys

API = "https://api.tavily.com"
CREDITS = {"basic": 1, "advanced": 2}
USD_PER_CREDIT = 0.008   # pay as you go, after the free 1,000 a month


def api_key(required=True):
    env = REPO / ".env"
    for line in (env.read_text().splitlines() if env.is_file() else []):
        m = re.match(r"\s*TAVILY_API_KEY\s*=\s*(.*)\s*$", line)
        if m and m.group(1).strip().strip('"').strip("'"):
            return m.group(1).strip().strip('"').strip("'")
    if required:
        raise RuntimeError("TAVILY_API_KEY missing in .env")
    return None


def _call(path, body=None, timeout=60):
    req = urllib.request.Request(API + path, data=None if body is None else json.dumps(body).encode(),
                                 method="GET" if body is None else "POST",
                                 headers={"Authorization": f"Bearer {api_key()}", "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def usage():
    """{key: {usage, limit, ...}, account: {current_plan, plan_usage, plan_limit, ...}}. Free."""
    return _call("/usage")


def search(query, depth="basic", max_results=5, answer="basic", retries=2, **extra):
    """One Tavily search. Returns the raw response: query, answer, results [{url, title, content, score}], ..."""
    if gemini.calls_blocked():   # before the key is read or anything is sent
        raise gemini.PaidCallBlocked(f"paid calls are blocked: this would run a Tavily search ({CREDITS[depth]} credit)")
    body = {"query": query, "search_depth": depth, "max_results": max_results, "include_answer": answer, **extra}
    for attempt in range(retries + 1):
        try:
            return _call("/search", body)
        except urllib.error.HTTPError as e:
            if e.code in (429, 500, 502, 503) and attempt < retries:
                time.sleep(2 * (attempt + 1))
                continue
            raise RuntimeError(f"Tavily search failed: HTTP {e.code} {e.read()[:300]!r}") from None


def cache_file(out_dir, query, depth="basic", max_results=5, answer="basic", **extra):
    """Where cached_search files this request: <out_dir>/tavily/<hash of the request>.json."""
    req = {"query": query, "depth": depth, "max_results": max_results, "answer": answer, **extra}
    return out_dir / "tavily" / f"{keys.key_of(req)}.json"


def cached_search(out_dir, query, depth="basic", max_results=5, answer="basic", **extra):
    """search() through the day's cache: same request, same file, no second charge. Returns (response, was_cached)."""
    req = {"query": query, "depth": depth, "max_results": max_results, "answer": answer, **extra}
    path = cache_file(out_dir, query, depth, max_results, answer, **extra)
    if path.is_file():
        return json.loads(path.read_text())["response"], True
    resp = search(query, depth, max_results, answer, **extra)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"request": req, "response": resp}, ensure_ascii=False, indent=1))
    return resp, False
