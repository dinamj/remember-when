# Remember When's API on Cloud Run: FastAPI, the build jobs and the photo pipeline.
# The web app is on Cloudflare Pages (frontend/functions/api), which forwards /api/... here.
# Settings are not in the image: Cloud Run mounts the secret remember-when-env (the .env lines the app needs) at
# /secrets/env, and /app/.env points there, so store.py, gemini.py and gradium.py read it like the repo's .env.
# Build and deploy: ./deploy.sh (builds on this Mac, linux/amd64). The layers go from rarely to often changing, so a
# rebuild reuses Chromium, the face models and the pip and npm installs and only redoes the code layers.

# ---- the scene renderer's page for the visual review (services/render.py): frontend/render.html, built on its own
FROM node:22-slim AS render
WORKDIR /web
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build:render

# ---- the API and the photo pipeline
FROM python:3.14-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
# the build's temporary day folders (dayfolder.Workdir); /app is read-only for the app user. In memory on Cloud Run.
ENV REMEMBER_WHEN_DATA_DIR=/tmp/remember-when
WORKDIR /app
# headless Chromium for the visual review (render.py; WebGL in software, no GPU), with the system libraries it needs.
# Shared with the app user, who runs it. Its own layer before requirements.txt, so a changed requirement doesn't
# reinstall it; deploy.sh passes the version pinned in requirements.txt.
ARG PLAYWRIGHT_VERSION=1.58.0
ENV PLAYWRIGHT_BROWSERS_PATH=/ms-playwright
RUN pip install "playwright==$PLAYWRIGHT_VERSION" && playwright install --with-deps --only-shell chromium && chmod -R a+rX /ms-playwright
# ffmpeg: the voice step plays some narrators faster than Gradium speaks (services/voice.py, TEMPO)
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg && rm -rf /var/lib/apt/lists/*
# the face models (backend/services/README.md), checked against the files the team uses (standard library only)
COPY backend/tools/get_face_models.py backend/tools/get_face_models.py
RUN python backend/tools/get_face_models.py
COPY backend/requirements.txt backend/requirements.txt
RUN pip install -r backend/requirements.txt
# the pipeline reads the palettes from shared (services/catalog.py, export.py)
COPY shared/ shared/
COPY backend/ backend/
COPY --from=render /web/dist-render/ frontend/dist-render/
RUN ln -s /secrets/env /app/.env && useradd --create-home app
USER app
# one process: the build jobs run as threads in it, and their locks assume a single API process (jobs.py)
CMD ["sh", "-c", "exec uvicorn main:app --app-dir backend --host 0.0.0.0 --port \"${PORT:-8080}\" --proxy-headers --forwarded-allow-ips '*'"]
