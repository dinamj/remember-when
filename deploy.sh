#!/usr/bin/env bash
# Deploys Remember When's API and builds to Cloud Run. The web app is on
# Cloudflare Pages and deploys itself on every push to main (frontend/functions/api forwards /api here). Run from anywhere in the repo:
#   ./deploy.sh            build the image (Cloud Build, from this checkout as it is) and deploy it
#   ./deploy.sh secrets    upload the app's settings from .env as a new version of the secret (then ./deploy.sh)
#   ./deploy.sh setup      once per project: the image repository, the secret and its access (then secrets, deploy)
#   ./deploy.sh url        print the service's URL
# Needs gcloud signed in with access to the project (gcloud auth login). Defaults below; override with the environment,
# e.g. TEST_LOGIN=0 ./deploy.sh turns the test-login buttons off on the hosted app.
# If gcloud says "No module named 'grpc'": point CLOUDSDK_PYTHON at a Python 3.13 venv with grpcio installed.
set -euo pipefail
cd "$(dirname "$0")"

PROJECT=${PROJECT:-lore-516015}
REGION=${REGION:-europe-west1}        # next to lore's database (eu-west-1, Ireland)
SERVICE=${SERVICE:-remember-when}
SECRET=${SECRET:-remember-when-env}
TEST_LOGIN=${TEST_LOGIN:-1}           # on for the group test and the demo
IMAGE="$REGION-docker.pkg.dev/$PROJECT/$SERVICE/app"
# the .env lines the hosted app needs; nothing else goes into the secret
KEYS='GEMINI_API_KEY|GRADIUM_API_KEY|TAVILY_API_KEY|SUPABASE_URL|SUPABASE_PUBLISHABLE_KEY|SUPABASE_SECRET_KEY|DATABASE_URL'
g() { gcloud --project "$PROJECT" "$@"; }

secrets() {
  [ -f .env ] || { echo ".env is missing" >&2; exit 1; }
  tmp=$(mktemp); trap 'rm -f "$tmp"' RETURN
  grep -E "^\s*(export\s+)?($KEYS)\s*=" .env > "$tmp" || true
  echo "Uploading these .env settings (names only): $(sed -E 's/^\s*(export\s+)?//; s/\s*=.*//' "$tmp" | tr '\n' ' ')"
  g secrets versions add "$SECRET" --data-file="$tmp" --format='value(name)'
}

case "${1:-deploy}" in
  setup)
    g services enable run.googleapis.com cloudbuild.googleapis.com artifactregistry.googleapis.com secretmanager.googleapis.com
    g artifacts repositories describe "$SERVICE" --location "$REGION" >/dev/null 2>&1 ||
      g artifacts repositories create "$SERVICE" --location "$REGION" --repository-format docker
    g secrets describe "$SECRET" >/dev/null 2>&1 || g secrets create "$SECRET" --replication-policy automatic
    number=$(g projects describe "$PROJECT" --format='value(projectNumber)')
    # Cloud Run runs as the default compute service account; it may read this one secret
    g secrets add-iam-policy-binding "$SECRET" --role roles/secretmanager.secretAccessor \
      --member "serviceAccount:$number-compute@developer.gserviceaccount.com" --format none
    echo "Next: ./deploy.sh secrets, then ./deploy.sh"
    ;;
  secrets) secrets ;;
  url) g run services describe "$SERVICE" --region "$REGION" --format='value(status.url)' ;;
  deploy)
    tag="$IMAGE:$(git rev-parse --short HEAD)$(git diff --quiet HEAD -- . 2>/dev/null || echo "-dirty-$(date +%H%M%S)")"
    g builds submit --region "$REGION" --tag "$tag" .
    # One instance, always on, CPU always allocated: builds run as background threads in the API process and their
    # locks assume one process (jobs.py). The settings come from the secret, mounted as the app's .env (Dockerfile).
    g run deploy "$SERVICE" --region "$REGION" --image "$tag" \
      --execution-environment gen2 --cpu 1 --memory 2Gi --no-cpu-throttling --cpu-boost \
      --min-instances 1 --max-instances 1 --timeout 3600 --allow-unauthenticated \
      --set-secrets "/secrets/env=$SECRET:latest" \
      --set-env-vars "REMEMBER_WHEN_BACKEND=supabase,TEST_LOGIN=$TEST_LOGIN"
    ;;
  *) sed -n 2,10p "$0" >&2; exit 2 ;;
esac
