"""Screenshots of a built scene, for the visual review (review.py): the app's scene kit in headless Chromium.

The page is frontend/render.html (frontend/src/render/renderScene.ts), built on its own into frontend/dist-render/
(cd frontend && npm run build:render). render() rebuilds it first when it's missing or older than the scene kit, if
npm and frontend/node_modules are there. Chromium comes from Playwright (pip install playwright; its browser:
playwright install chromium), else the installed Google Chrome. Without a GPU, WebGL runs in software (SwiftShader):
a few seconds per place.

available() says whether this machine can render; the hosted API (Cloud Run) has neither Playwright nor a browser, so
there the review step skips (review.py)."""
import base64
import pathlib
import shutil
import subprocess
import threading

from . import REPO

FRONTEND = REPO / "frontend"
PAGE_DIR = FRONTEND / "dist-render"
SOURCES = [FRONTEND / "render.html", FRONTEND / "src" / "render", FRONTEND / "src" / "three"]
HOST = "http://render.invalid/"   # served from PAGE_DIR by a Playwright route, no server or port
ARGS = ["--use-angle=swiftshader", "--enable-unsafe-swiftshader", "--ignore-gpu-blocklist"]
TYPES = {".html": "text/html", ".js": "text/javascript", ".css": "text/css", ".json": "application/json",
         ".svg": "image/svg+xml", ".png": "image/png", ".woff2": "font/woff2"}
_lock = threading.Lock()   # one render at a time: Chromium in software mode takes the whole CPU anyway


class RendererMissing(RuntimeError):
    """This machine can't render scenes (no Playwright, no browser or no render page)."""


def _newest(paths):
    return max((f.stat().st_mtime for p in paths for f in ([p] if p.is_file() else p.rglob("*")) if f.is_file()), default=0)


def _page_stale():
    page = PAGE_DIR / "render.html"
    return not page.is_file() or _newest(SOURCES) > page.stat().st_mtime


def _can_build():
    return bool(shutil.which("npm")) and (FRONTEND / "node_modules").is_dir()


def available():
    """None if this machine can render, else why not (a short sentence)."""
    try:
        import playwright.sync_api  # noqa: F401
    except ImportError:
        return "Playwright isn't installed (pip install playwright)"
    if not (PAGE_DIR / "render.html").is_file() and not _can_build():
        return "the render page isn't built (cd frontend && npm run build:render)"
    return None


def ensure_page():
    """Builds the render page if it's missing or older than its sources (and npm is there)."""
    if _page_stale() and _can_build():
        r = subprocess.run(["npm", "run", "build:render"], cwd=FRONTEND, capture_output=True, text=True)
        if r.returncode:
            raise RendererMissing("npm run build:render failed: " + (r.stderr or r.stdout)[-400:])
    if not (PAGE_DIR / "render.html").is_file():
        raise RendererMissing("the render page isn't built (cd frontend && npm run build:render)")


def render(layout, width=1024, height=768):
    """[{name, label, jpeg (bytes)}] for the fixed views of renderScene.ts (top, sw, se, ne, nw)."""
    why = available()
    if why:
        raise RendererMissing(why)
    from playwright.sync_api import Error, sync_playwright
    with _lock:
        ensure_page()
        with sync_playwright() as pw:
            try:
                browser = pw.chromium.launch(args=ARGS)
            except Error:
                try:
                    browser = pw.chromium.launch(channel="chrome", args=ARGS)
                except Error as e:
                    raise RendererMissing(f"no Chromium for Playwright (playwright install chromium): {str(e)[:200]}")
            try:
                page = browser.new_page(viewport={"width": width, "height": height})
                errors = []
                page.on("pageerror", lambda e: errors.append(str(e)))

                def serve(route):
                    rel = route.request.url[len(HOST):].split("?")[0] or "render.html"
                    f = (PAGE_DIR / rel).resolve()
                    if PAGE_DIR.resolve() not in f.parents or not f.is_file():
                        return route.fulfill(status=404, body="")
                    route.fulfill(status=200, body=f.read_bytes(), content_type=TYPES.get(f.suffix, "application/octet-stream"))
                page.route(HOST + "**", serve)
                page.goto(HOST + "render.html")
                page.wait_for_function("window.renderReady === true", timeout=30000)
                views = page.evaluate("([l, w, h]) => window.renderScene(l, { width: w, height: h })", [layout, width, height])
                if errors:
                    raise RuntimeError("render page error: " + errors[0][:300])
            finally:
                browser.close()
    return [{"name": v["name"], "label": v["label"], "jpeg": base64.b64decode(v["image"].split(",", 1)[1])} for v in views]


def save(views, folder):
    """Writes the views as <folder>/<name>.jpg; returns the paths."""
    folder = pathlib.Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    out = []
    for v in views:
        (folder / f"{v['name']}.jpg").write_bytes(v["jpeg"])
        out.append(folder / f"{v['name']}.jpg")
    return out
