# Deploy Saathi

Budget: everything below fits inside the $100 hackathon credit. A budget alert is already set
(₹8,500, alerts at 50 / 80 / 100 %).

## 1. Cloud Run (the app) — about 10 minutes
Open **Cloud Shell** in the Google Cloud console (it has `gcloud` and is already logged in).
```bash
git clone <your-private-repo-url> saathi && cd saathi
PROJECT=<your-project-id> ./scripts/deploy.sh
```
The script enables the APIs, creates a least-privilege service account (Vertex AI user only),
deploys with HTTPS, `--max-instances 1` (in-memory console stream + cost control),
`--session-affinity` and a 60-minute timeout for WebSockets. It prints the URL.

Model settings it passes (override by setting them before the command):

| Env var | Default | Where it runs |
|---|---|---|
| `LIVE_MODEL` | `gemini-3.8-live` | `us-central1` (`GCP_LOCATION`) |
| `EMBEDDING_MODEL` | `gemini-embedding-001` (app default) | `us-central1` |
| `GROUNDING_MODEL` | `gemini-3.5-flash-lite` | `GROUNDING_LOCATION`, default `global` |

Flash text models are only served from the `global` endpoint for our project (us-central1
returns 404), and the composer has a 3 s budget: flash-lite measured ~1.4 s per answer,
gemini-3.8-flash 6–16 s. See the README "Models and regions" section.

On Windows, `deploy.sh` needs bash: run it in Cloud Shell or Git Bash, or run the same
`gcloud` commands one by one in PowerShell.

On demo/recording days set `MIN_INSTANCES=1` to avoid cold starts, then back to 0.

## 2. Odoo (the real CMMS + inventory) — about 30 minutes
```bash
gcloud compute instances create saathi-odoo --zone us-central1-a --machine-type e2-medium \
  --image-family debian-12 --image-project debian-cloud --boot-disk-size 20GB \
  --tags http-server,https-server
gcloud compute firewall-rules create allow-web --allow tcp:80,tcp:443 --target-tags http-server,https-server
gcloud compute ssh saathi-odoo --zone us-central1-a
# on the VM:
sudo apt-get update && sudo apt-get install -y docker.io docker-compose-v2 git
git clone <your-private-repo-url> saathi && cd saathi/odoo
cp .env.example .env    # set a long PG_PASSWORD and ODOO_HOST=<VM_EXTERNAL_IP>.sslip.io
sudo docker compose up -d
```
Then open `https://<VM_EXTERNAL_IP>.sslip.io`, create database **saathi** (admin user), and in
*Settings → Users → admin → Account Security* create an **API key**.

Seed machines and spare parts (from your laptop or Cloud Shell):
```bash
ODOO_URL=https://<ip>.sslip.io ODOO_DB=saathi ODOO_USER=<admin-login-email> ODOO_API_KEY=<key> \
  python scripts/seed_odoo.py
```
Store the key as a secret and redeploy:
```bash
printf '%s' '<key>' | gcloud secrets create odoo-api-key --data-file=-
ODOO_URL=https://<ip>.sslip.io ODOO_USER=<admin-login-email> PROJECT=<id> ./scripts/deploy.sh
```
The technician app header should now show **Odoo live** (green) instead of DEMO DATA.

Stop the VM when not working on the project: `gcloud compute instances stop saathi-odoo --zone us-central1-a`.

## 3. Dense multilingual index (optional, recommended)
```bash
GCP_PROJECT=<id> python scripts/build_index.py && git add data/index.npz && git commit -m "index" && redeploy
```

## Troubleshooting
* **Grounding "404 NOT_FOUND … publisher model"** or every answer `mode: extractive`: the model
  is not served at that location. Keep `GROUNDING_LOCATION=global`; to check which models answer
  where, send a one-word `generate_content` per model and location.
* **"language_code" error on connect**: the bridge automatically retries without it.
* **No audio on iPhone**: tap the screen once after starting (Safari audio unlock).
* **WebSocket closes after a few minutes**: check Cloud Run `--timeout 3600` and `--session-affinity`.
