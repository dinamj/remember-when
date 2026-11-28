# Remember When's API on Cloud Run: FastAPI, the build jobs and the photo pipeline.
# The web app is on Vercel (frontend/vercel.json), which forwards /api/... here.
# Settings are not in the image: Cloud Run mounts the secret remember-when-env (the .env lines the app needs) at
# /secrets/env, and /app/.env points there, so store.py, gemini.py and gradium.py read it like the repo's .env.
# Build and deploy: ./deploy.sh

# ---- the API and the photo pipeline
FROM python:3.14-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
# the build's temporary day folders (dayfolder.Workdir); /app is read-only for the app user. In memory on Cloud Run.
ENV REMEMBER_WHEN_DATA_DIR=/tmp/remember-when
WORKDIR /app
COPY backend/requirements.txt backend/requirements.txt
RUN pip install -r backend/requirements.txt
# the face models (backend/services/README.md), checked against the files the team uses
COPY backend/tools/get_face_models.py backend/tools/get_face_models.py
RUN python backend/tools/get_face_models.py
# the pipeline reads the palettes from shared (services/catalog.py, export.py)
COPY shared/ shared/
COPY backend/ backend/
RUN ln -s /secrets/env /app/.env && useradd --create-home app
USER app
# one process: the build jobs run as threads in it, and their locks assume a single API process (jobs.py)
CMD ["sh", "-c", "exec uvicorn main:app --app-dir backend --host 0.0.0.0 --port \"${PORT:-8080}\" --proxy-headers --forwarded-allow-ips '*'"]
