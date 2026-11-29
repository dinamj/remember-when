# Services: the photo pipeline

The steps that turn a day's photos into data for the app, one module per step.

- The app's build job (`backend/jobs.py`) and the CLI (`backend/cli.py`) call the same functions here, with the same cache.
- Services take a day folder in and write to `<day>/out/`. No SQLite, no HTTP.
- Until Nov 24 this was `pipeline/`, with one script per step.

## Setup

From the repo root:

```bash
python3 -m venv .venv && .venv/bin/pip install -r backend/requirements.txt
```

```bash
mkdir -p backend/services/models && curl -L -o backend/services/models/face_detection_yunet_2023mar.onnx https://github.com/opencv/opencv_zoo/raw/main/models/face_detection_yunet/face_detection_yunet_2023mar.onnx && curl -L -o backend/services/models/face_recognition_sface_2021dec.onnx https://github.com/opencv/opencv_zoo/raw/main/models/face_recognition_sface/face_recognition_sface_2021dec.onnx
```

The visual review (step 4b) renders the scenes in headless Chromium. Optional: without it the step skips, and cached reviews still apply.

```bash
.venv/bin/pip install playwright==1.58.0 && .venv/bin/playwright install chromium
```

`render.py` builds the render page itself (`npm run build:render` in `frontend/`) when it's missing or older than the scene kit. With Playwright but no Playwright browser it uses the installed Google Chrome.

`GEMINI_API_KEY` goes in `.env` in the repo root (gitignored), `GRADIUM_API_KEY` for the narrator's voice (without it the voice step skips) and `TAVILY_API_KEY` for background facts per place (without it the facts step skips). The face models are gitignored too. The API server needs them as well, not only the build: it finds the faces at upload (Nov 28). Without them uploads still work, with no faces stored.

## The CLI

Run from the repo root: `.venv/bin/python backend/cli.py <command> <day folder>`. `--help` lists everything.

```bash
.venv/bin/python backend/cli.py run-day testdata/berlin-day
```

```bash
.venv/bin/python backend/cli.py script testdata/berlin-day --genre all --model both
```

```bash
.venv/bin/python backend/cli.py awards testdata/berlin-day --genre all
```

```bash
.venv/bin/python backend/cli.py export testdata/berlin-day --genre all
```

| Command | What | Options |
|---|---|---|
| `run-day` | Steps 0–4: places, names, route, map, sort out, faces, describe, venue; writes `day.json` and the layouts | `--redo describe\|venue` (paid) |
| `script` | Step 5: the narrator's script per genre, plus `out/script/review.html` | `--genre <g>\|all` (default nature), `--model neon\|flash\|both` (default neon), `--redo` (paid) |
| `awards` | Step 6: the award ceremony per genre | `--genre <g>\|all`, `--plan` (who gets what, free, no call), `--redo` (paid) |
| `facts` | Step 5a: background facts per place, one Tavily search each, not cached yet | `--allow-paid` (credits) |
| `trips` | Step 6a: one short narrator line per trip between places (Neon) | `--genre <g>\|all`, `--redo` (paid) |
| `voice` | Step 6b: the narrator's clips (Gradium) for the lines not cached yet, then the episode again | `--genre <g>` (one genre), `--allow-paid` (credits) |
| `export` | Step 7: the episode file per genre, from the cache (free) | `--genre <g>\|all`, `--app-js PATH` also writes `window.EPISODES` (for `demos/app-episode/episode.js`) |
| `route` | Step 0c only: the routes between places (free OSRM lookups) | `--redo` |
| `map` | Step 0d only: the map of the day from OpenStreetMap, from `out/day.json` and `out/route.json` (free Overpass lookups, cached) | |
| `eval` | Compare `out/day.json` with the test day's `manifest.json` (free) | |
| `build` | What the app's Build button runs: run-day, script (Neon), awards, trips, voice and export for one genre | `--genre <g>` |
| `estimate` | What a build would cost, from the cache files alone (no calls) | `--genre <g>\|all` |
| `pull <day id> <folder>` | A Supabase day into a new local folder: photos, selfies, `people.json` from the rows, all of `out/` | needs `DATABASE_URL`, `SUPABASE_URL`, `SUPABASE_SECRET_KEY` (environment, else `.env`) |
| `push <folder> <day id>` | Back to Supabase: the `out/` files that differ from Storage (by MD5), files the folder deleted since the pull, photos the day doesn't have yet (as stored, with a row and a 640 px copy) | same; refuses while the app builds the day |
| `move <day id> --host-user <user id>` | A local-mode day (SQLite and its folder) into Supabase with the same id: rows, photos as stored, selfies, 640 px copies, `out/`. Checks that building it there costs no more than here (refreshes the day-inputs key with Gemini blocked if needed), prints the estimate | same; refuses an id Supabase has |

Genres: `nature`, `true-crime`, `reality`, `sports`, `fairy-tale` (the keys in `script.py`, `GENRES`).

## Paid calls are blocked by default

- Every command runs with paid Gemini calls blocked. A missing cache entry stops the command with an error ("Stopped before a paid call … Nothing was spent") instead of spending money.
- `run-day`, `facts`, `script`, `awards`, `trips`, `voice` and `build` take `--allow-paid`: the CLI prints the cost estimate (dollars for Gemini and Tavily, Tavily's credits too, credits for Gradium) and asks for `y` before it calls anything. `--yes` skips the question.
- With an estimate of $0.00 and 0 credits it runs blocked anyway. The block covers Gradium too.
- The app does the same: a build whose estimate is $0.00 runs blocked; a paid build needs the host's confirmation.
- The cost figures of the paid steps live in `build.py`.

## Day folders and outputs

A day folder has `photos/<person>/*.jpg`, `selfies/<person>.jpg` and optionally `people.json` (`{id: {name, pronouns, color}}`). The app's days in `backend/data/days/<id>/` have the same layout.

Results go to `<day>/out/` (gitignored). The readable files, with the day's photo and place ids:
- `day.json` with everything, `map.json` (the map of the day), and `venue-<place>.json` plus `layout-<place>.json` per place.
- A layout holds the props and the group's figures (`people`, one position each, with the photos it's based on); open it in `demos/scene/index.html?layout=<url>`.
- The latest scripts in `out/script/<genre>.<model>.json`, award ceremonies in `out/awards/<genre>.json`, the player's file in `out/episode-<genre>.json`, with `out/script/review.html` to read them all.

## Facts and awards from the host (stage 1 of "tell us more", Nov 29)

Two optional files in `<day>/out/`, written by hand for now (on a hosted day: `cli.py pull`, edit, build, `cli.py push`). Without them nothing changes: same day text, same cache keys, same awards.

- `notes.txt`: one fact per line (blank lines and lines starting with `#` are skipped). `script.day_text` lists them under "Facts from the group … true, and they beat any guess from the photos", so the script (and the trips and the awards' running gags that follow from it) uses them. They are part of the script's cache key through the day text: editing a fact redoes the script ($0.04 per genre).
- `host-awards.json`: the award set the host wants, in reveal order, instead of `awards.select`'s pick (`awards.host_awards`):

```json
{"star": "dina",
 "awards": [{"id": "caffeine", "winner": "robin"},
            {"id": "charger", "winner": "luna", "name": "Charger Hero Star", "for": "...", "why": "...", "proof": ["IMG_104.jpg"]}]}
```

  - A catalog id (`caffeine`, `paparazzi`, `selfie`, `late` ...) takes its name, "for", "why" (the real numbers) and proof photos from the code; any field can be overridden. Your own id needs `name`, `for` and `why`.
  - `proof`: photo ids or file names. `star` is optional: without it nobody is crowned and the outro sends everyone off warmly.
  - The code doesn't check that the winner tops the award, and `awards --plan` prints the host's set. The awards call only writes the lines, so the facts you put in `why` are what the ceremony can say.

## Cache

Every Gemini result is cached under a hash of its input (`keys.py`: sha1, first 16 hex digits), never under a photo or place id. Ids (p01, place1) follow time order and shift when photos are added, so a result filed by id could be reused for another photo, place or day.

| Step | Cache file | Keyed by |
|---|---|---|
| describe | `describe/<photo key>.json` | the photo key: a hash of the file's bytes; a round-2 description (no face match) also records the outfit list it was made with and is redone when the day's list changes |
| venue | `venue/<key>.json` | the photos sent (photo key and uploader), the group's names, the OSM lookup, model, `VERSION` |
| review | `review/<key>.json` (screenshots of each round in `review/<key>/`) | the venue result it reviews (the venue key and the stored result), model, `VERSION`. Not the layout: changes to `to_layout` or the placement rules keep the cached review |
| script | `script/cache/<genre>.<model>.<key>.json` | the day text (`script.day_text`, which lists every photo and place id the script may use), genre, model, `VERSION` |
| facts | `tavily/<key>.json` (sha1, 16 hex digits) | the search: query (the place's label and area), depth, result count, answer mode |
| voice | `voice/<key>.ogg` and `voice/<key>.json` (sha256, 20 hex digits) | the line's text, the genre's voice id and settings, Gradium's model and format |
| trips | `trips/cache/<genre>.<key>.json` (readable copy `trips/<genre>.json`) | the prompt (each trip's places, times, distance and photos on the way, the Neon script's last line before it and the next place's intro, the people, running gags, cold open), genre, model, `VERSION` |
| awards | `awards/cache/<genre>.<key>.json` | the prompt (the awards code chose, with winners and facts from `day.json`, the star of the day, the Neon script's running gags, proof photo captions), genre, model, `VERSION` |

- **Ids in a cached venue:** the result names photos by the ids of the day it was made for. `meta.photo_keys` records which photo each id was; `venue.remap` turns them into today's ids. So adding photos earlier in the day doesn't rebuild a place whose own photos didn't change.
- **Readable copies:** `venue-<place>.json`, `script/<genre>.<model>.json` and `awards/<genre>.json` are rewritten from the cache on every run. Export reads the script and ceremony cached for the day as it is now, not the readable copies.
- **Prompt changes:** the prompt text isn't part of a key. `VERSION` in `venue.py`, `review.py`, `script.py`, `awards.py` and `trips.py` is: bump it when a prompt or schema change should redo every cached result. Descriptions: `--redo describe`.
- **Not in the keys:** a description doesn't depend on the selfies, `faces.json` or the uploader (either can change the face matches in its prompt). Nor does a venue. Code changes in the free steps (sort out, places) aren't either.
- **`day-inputs.json`:** what `day.json` and the layouts were made from (photos, descriptions, `people.json`, selfies, `faces.json` when there is one, venue keys). The estimate compares it with the current inputs: if run-day would write a different `day.json`, the script and awards count as calls, since their input changes.
- **The estimate** uses the same keys: a call is cached when its keyed file exists.
- **Rerun:** `--redo describe`, `--redo venue` or `--redo review` (run-day) and `--redo` (script, awards, trips).
- **Free caches:** OSM names (`places-osm.json`) by the place's centre, routes (`route.json`) by the two places' ids, centres and times, the map (`map.json`, `meta.key`) by the area, the places' ids and centres and `basemap.VERSION`, with Overpass's raw answers in `map/<query key>.json.gz` (by the query text: the area, or one place's centre). Faces aren't cached; `faces.json` (faces found at upload, written by the app's build from the photos rows) replaces finding them for the photos it lists.
- **Older caches** (by id, before Nov 24): `backend/tools/migrate_cache.py <day> [...]` copies each result to its new name, computed from the current inputs, and treats it as valid for them. It only copies; safe to run again. Done for `testdata/berlin-day` and the days in `backend/data/days/`. An imported day copies `out/`, cache included, so it builds for free.

## Steps

| Step | File | What | Model |
|---|---|---|---|
| 0 | `photos.py` | Read EXIF (time, GPS, phone), group photos into places: 200 m visits, a place needs 15 min or 5 photos (on small days photos ÷ 8, at least 2), at most 5 a day, the rest "on the way"; revisits share a site | none |
| 0b | `placenames.py` | Name candidates per place from OpenStreetMap (Photon, Nominatim); the venue call picks one | none |
| 0c | `route.py` | The route between places along the streets (OSRM, routing.openstreetmap.de: foot profile under 2.5 km or with photos on the way, car above; passes through the photos on the way), shown as a neutral route; cached in `out/route.json` | none |
| 0d | `basemap.py` | The map of the day from OpenStreetMap (Overpass API: one query for the area, one per place, one at a time, each tried on overpass-api.de, VK Maps and private.coffee in turn, up to 6 tries): areas, roads, rail, stations, coastline turned into sea; buildings, small streets and paths around each place; forest trees. Same format as `frontend/public/berlin-map.json`; written to `out/map.json`, served as `GET /api/days/:id/map`. Area: places, routes and photos on the way plus 15 % (at least 1.5 km), less detail above 15 and 35 km a side, at most 80 km. Each try has a hard limit of 3 min, each query 10 min. If the area query fails the build goes on without a map; if a place's query fails the map is written without its detail (`meta.partial`) and the next build asks again for that place only | none |
| 1 | `sortout.py` | Blur score, bursts of near-duplicates, which photos go on to the AI. Nothing is deleted | none (OpenCV) |
| 2 | `faces.py` | Find faces, match them to the selfies | OpenCV YuNet + SFace |
| 3 | `describe.py` | One call per photo: story and scene fields. Two rounds: photos with a face match, then the others with the day's outfits (may name someone by clothes) | `gemini-3.8-flash` |
| 4 | `venue.py` | One call per place: venue JSON from up to 10 images plus all descriptions, and one composed scene of the group, each position backed by photos | `gemini-4-neon`, thinking low |
| 4b | `review.py`, `render.py` | Visual review per place: renders the built scene (`render.py`: the app's scene kit in headless Chromium, a labelled top view and four diagonal views), sends it with up to 6 of the place's photos and the layout; the reply's patches (move, rotate, resize, recolor, remove, add a prop) are applied, then the placement fixes again. At most 2 rounds, stops when there are no patches. Skips where nothing can render (no Playwright or browser) | `gemini-4-neon`, thinking low |
| 5a | `facts.py` | One advanced search per place on its label: background for the script, skipped for weak results and sensitive places | Tavily search (`tavily.py`), 2 credits |
| 5 | `script.py` | One call per day and genre: the narrator's episode script (chapters, stops, running gags) | `gemini-4-neon`, thinking low |
| 6 | `awards.py` | Award catalog and the set to give computed in code; one call per genre writes the ceremony | `gemini-4-neon`, thinking low |
| 6a | `trips.py` | One short line per trip (8-12 words), a call of its own so the script stays cached | `gemini-4-neon`, thinking low |
| 6b | `voice.py` | One clip per spoken line not cached yet, in the genre's voice (`VOICES`); about 3,100–3,500 credits per genre | Gradium TTS (`gradium.py`) |
| 7 | `export.py` | The episode file the player reads, from the cached results (free to rerun); voiced lines get their clip and its length | none |

- `run_day.py` runs steps 0–4b (`run(day, redo, on_step)`), the map step included.
- `build.py` runs the whole build (`build(day, genre)`) and the cost estimate (`estimate(day, genres)`).
- Shared: `catalog.py` (prop types), `gemini.py` (API helper with cost and the paid-call guard), `keys.py` (cache keys), `markers.py` (moves photo markers off the figures), `placement.py` (props over the plinth's edge and clear overlaps, after the venue call).

## Tools (`backend/tools/`)

Not part of the app's build:
- `eval_day.py`: compares `day.json` with the ground truth; run it with `cli.py eval`.
- `migrate_cache.py`: the one-time conversion of a day's cache from ids to input keys (see "Cache").
- `add_walk_photos.py`: added the 4 generated photos on the walk from the bakery to the Delta to the Berlin test day (now 34 photos).
- `venue_call.py`: the first venue experiment (Delta photos, several models), see `demos/delta-stage/compare.html`.
- `make_test_day.py`, `imagegen.py`, `blur.js`: generate the synthetic test day in `testdata/berlin-day/`. Each file's header has its command.
