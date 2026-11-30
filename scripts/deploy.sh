#!/usr/bin/env bash
# One-command deploy of Saathi to Cloud Run (HTTPS by default).
# Usage: PROJECT=my-project ./scripts/deploy.sh
set -euo pipefail
PROJECT="${PROJECT:?set PROJECT}"
REGION="${REGION:-us-central1}"
SERVICE="${SERVICE:-saathi}"
SA="saathi-run@${PROJECT}.iam.gserviceaccount.com"

gcloud config set project "$PROJECT" >/dev/null
gcloud services enable run.googleapis.com aiplatform.googleapis.com cloudbuild.googleapis.com \
  artifactregistry.googleapis.com secretmanager.googleapis.com logging.googleapis.com

# Least-privilege service account: Vertex AI user + read the Odoo secret.
gcloud iam service-accounts describe "$SA" >/dev/null 2>&1 || \
  gcloud iam service-accounts create saathi-run --display-name "Saathi Cloud Run"
gcloud projects add-iam-policy-binding "$PROJECT" --member "serviceAccount:$SA" \
  --role roles/aiplatform.user --condition=None >/dev/null

SECRETS=""
if gcloud secrets describe odoo-api-key >/dev/null 2>&1; then
  gcloud secrets add-iam-policy-binding odoo-api-key --member "serviceAccount:$SA" \
    --role roles/secretmanager.secretAccessor >/dev/null
  SECRETS="--set-secrets=ODOO_API_KEY=odoo-api-key:latest"
fi

gcloud run deploy "$SERVICE" --source . --region "$REGION" --service-account "$SA" \
  --allow-unauthenticated --max-instances 1 --min-instances "${MIN_INSTANCES:-0}" \
  --cpu 1 --memory 1Gi --timeout 3600 --session-affinity --concurrency 20 \
  --set-env-vars "GCP_PROJECT=$PROJECT,GCP_LOCATION=$REGION,LIVE_MODEL=${LIVE_MODEL:-gemini-3.8-live},GROUNDING_MODEL=${GROUNDING_MODEL:-gemini-3.5-flash-lite},GROUNDING_LOCATION=${GROUNDING_LOCATION:-global},ODOO_URL=${ODOO_URL:-},ODOO_DB=${ODOO_DB:-saathi},ODOO_USER=${ODOO_USER:-admin}" \
  $SECRETS

gcloud run services describe "$SERVICE" --region "$REGION" --format 'value(status.url)'
