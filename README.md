# Remember When

Everyone who spent the day together adds their photos to one shared pool. A narrator then tells the day back to you: who did what, where you went, and who wins the awards, played on a map of the real city with each place rebuilt as a small 3D scene.

**Try it:** https://remember-when-app.pages.dev (sign in with Google, or press "Try the demo")

**Demo video:** https://youtu.be/9_4BMYxRdDY

## The problem

- After a day with friends, the photos are spread over everyone's phones and rarely looked at again.
- A gallery shows pictures. It doesn't know who is in them, what happened or what was memorable.

## What Remember When does

1. **Start a day** and invite the others with a link or QR code.
2. **Join** with your name, pronouns, a colour and a selfie.
3. **Pool the photos.** Everyone uploads their own.
4. **Pick a narrator:** nature documentary, true crime, reality TV, sports commentary or fairy tale.
5. **Build.** The app works out the places and the route, finds who is in which photo, rebuilds the places in 3D, writes the script and records the voice.
6. **Watch the episode:**
   - a map of the day's real city, with the route along the streets
   - each place as a clay-style 3D scene with the group in it, lit for the time of day
   - the photos, placed in the scene, and a timeline to move through the day
   - a spoken narrator with subtitles
   - an award ceremony at the end: almost everyone gets one, one person is the star of the day
7. **Share** the link with the group.

## How it works

![Architecture: the group's phones upload photos through the web app to the server and the shared photo pool; the build pipeline on Google Cloud Run uses Gemini, Tavily and Gradium to make the narrated 3D replay](docs/images/architecture-pitch.webp)

### The build pipeline

![Build pipeline: upload, group into places, sort out and match faces, describe each photo (Gemini 3.8 Flash), rebuild places in 3D and visual review (Gemini 4 Neon), facts per place (Tavily), script and awards (Gemini 4 Neon), narrator voice (Gradium), narrated episode](docs/images/architecture-pipeline.webp)

| Part of the build | How |
|---|---|
| Places | Photo times and GPS positions are grouped into at most 5 places. Other photos count as taken on the way |
| People | OpenCV models on our server match faces to the selfies. Where that misses someone, Gemini may name them by clothes that clearly match |
| 3D places | Gemini returns a layout as JSON using a fixed catalog of props. Code builds the scene, so the model never writes 3D code |
| Visual review | The scene is rendered in headless Chromium. Gemini compares the screenshots with the real photos and returns changes, at most 2 rounds |
| Awards | Code picks the winners from the facts of the day. The model only writes the lines |
| Placement | Code moves props that overlap or hang over the edge |

## Partner technologies

| Partner | Used for |
|---|---|
| Google DeepMind (Gemini) | Understanding photos, rebuilding places, writing the episode |
| Gradium | The narrator's voice |
| Tavily | Background facts about each place, to be used in the narration |
| Aikido | Security scanning of this repository |

### Gemini models

All calls use `generateContent` with a JSON response schema ([gemini.py](backend/services/gemini.py)). Gemini is in the core path: without it there is no episode.

| Model | Step | Input | Output | Code |
|---|---|---|---|---|
| `gemini-3.8-flash` | Describe, one call per photo | The photo, the names and positions of matched faces | Who does what, clothes, objects, kind of shot | [describe.py](backend/services/describe.py) |
| `gemini-4-neon` | Venue, one call per place | Up to about 10 photos, all photo descriptions, map name candidates | 3D layout, where the group is, the place's name | [venue.py](backend/services/venue.py) |
| `gemini-4-neon` | Visual review, up to 2 rounds per place | Screenshots of the 3D scene and real photos | Changes to props | [review.py](backend/services/review.py) |
| `gemini-4-neon` | Script, one call per narrator | The day as text, background facts | Opening, a chapter per place, photo stops, closing | [script.py](backend/services/script.py) |
| `gemini-4-neon` | Awards, one call per narrator | The awards and winners picked by code | The ceremony's lines | [awards.py](backend/services/awards.py) |
| `gemini-4-neon` | Trips, one call per narrator | The trips between places | One short line per trip | [trips.py](backend/services/trips.py) |

### Gradium

- Text-to-speech over the REST API (`/api/speech/tts`), Ogg Opus ([gradium.py](backend/services/gradium.py), [voice.py](backend/services/voice.py)).
- A fitting voice for each of the five narrators.
- One clip per spoken line, made during the build. The player times each line by its clip.

### Tavily

- One advanced search with an answer per place, using the place's name and area ([tavily.py](backend/services/tavily.py), [facts.py](backend/services/facts.py)).
- The script gets the answer as background and uses at most one fact per place.
- Weak results and sensitive places or sentences (deaths, disasters, memorials) are filtered out.

### Aikido

- Used to scan this repository for security vulnerabilities.

## Tech stack

| Layer | APIs, frameworks and tools |
|---|---|
| Web app | React 18, TypeScript, Vite 6, React Router, three.js 0.160, supabase-js, ogg-opus-decoder, qrcode |
| API | Python 3.14, FastAPI, Uvicorn, python-multipart, httpx, psycopg, PyJWT, cryptography |
| Photo processing | OpenCV (YuNet face detection, SFace face recognition), NumPy, Playwright with Chromium |
| AI APIs | Gemini API, Gradium, Tavily |
| Maps | OpenStreetMap data: Overpass (map), Nominatim and Photon (place names), OSRM (routes) |
| Data and sign-in | Supabase (Postgres, Storage, Auth with Google) |
| Hosting | Cloudflare Pages with a Pages Function, Google Cloud Run, Docker |
| Security and checks | Aikido, pytest, ESLint, TypeScript compiler |
| Assets | Google Fonts, CC0 sounds |

Exact versions: [requirements.txt](backend/requirements.txt), [package.json](frontend/package.json).

## Project layout

| Path | What |
|---|---|
| [frontend/](frontend/) | The web app, including the player and the 3D scenes |
| [frontend/functions/](frontend/functions/) | The Pages Function that forwards `/api` to the API |
| [backend/](backend/) | The API |
| [backend/services/](backend/services/) | The build pipeline, one module per step |
| [supabase/](supabase/) | Database migrations |
| [shared/](shared/) | Colour palettes the web app and the pipeline read |
| [docs/images/](docs/images/) | Architecture diagrams |

## Setup and deployment

The app has three parts:

| Part | Runs on |
|---|---|
| Web app | Cloudflare Pages. It forwards `/api` to the API |
| API and builds | Google Cloud Run |
| Database, photo storage, sign-in | Supabase |

You need a Supabase project, a Google Cloud project with billing, a Cloudflare account, API keys for Gemini, Gradium and Tavily, and Docker and `gcloud` on your machine.

### 1. Supabase

- Apply the SQL files in [supabase/migrations/](supabase/migrations/) in order.
- Turn on Google as a sign-in provider, with a Google OAuth client.
- Add the web app's address to the allowed redirect URLs.

### 2. Settings

Copy the example file to `.env`, which is gitignored, and fill it in.

```bash
cp .env.example .env
```

| Variable | What |
|---|---|
| `GEMINI_API_KEY`, `GRADIUM_API_KEY`, `TAVILY_API_KEY` | The AI APIs |
| `SUPABASE_URL`, `SUPABASE_PUBLISHABLE_KEY`, `SUPABASE_SECRET_KEY`, `DATABASE_URL` | Your Supabase project |
| `DEPLOY_PROJECT` | Your Google Cloud project ID (required) |
| `DEPLOY_ACCOUNT` | The `gcloud` login to use. Empty: the active one |
| `REMEMBER_WHEN_DEMO_DAY` | The ID of the day "Try the demo" shows. Leave it empty for no demo login |

### 3. API

Once per project, create the image repository and the secret:

```bash
./deploy.sh setup
```

Upload the keys from `.env`:

```bash
./deploy.sh secrets
```

Build and deploy:

```bash
./deploy.sh
```

To offer the demo, build a day in the app, set its ID (the part after `/d/` in its address) as `REMEMBER_WHEN_DEMO_DAY` and run `./deploy.sh` again.

### 4. Web app

Get the API's address:

```bash
./deploy.sh url
```

- Create a Cloudflare Pages project from the repository: root `frontend`, build command `npm run build`, output `dist`.
- Set two variables on the project, for production and preview: `NODE_VERSION=22`, and `API_ORIGIN` with the API's address.
- Every push to `main` then deploys the web app.

## Security and privacy

- API keys stay in the server's secret store. The browser only gets the Supabase publishable key.
- Only members of a day can see its photos. Photos are served through links that expire after an hour.
- Face matching has a consent box on the join screen. Without consent the selfie isn't kept.
- Face data of the faces in uploaded photos is stored until the photo, person or day is deleted.
- The host can delete a whole day. Anyone can leave a day, which removes their photos.
- Privacy page: https://remember-when-app.pages.dev/privacy

## Current limits

- JPEG photos only, with their time and ideally GPS data.
- Each account can start up to 3 new builds.
- English only.
- One day per episode.

## Technical documentation

| Document | What |
|---|---|
| [docs/images/](docs/images/) | The architecture and build pipeline diagrams (also shown above) |
| [backend/services/README.md](backend/services/README.md) | The pipeline, step by step |

## Team

Dina and Robin.

## Credits

- Map data © OpenStreetMap contributors.
- Ceremony sounds: CC0 recordings ([sources](frontend/public/sfx/README.md)).
- Face models from [OpenCV Zoo](https://github.com/opencv/opencv_zoo).
