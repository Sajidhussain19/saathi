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
Reserve a **static IP** first, so the `<ip>.sslip.io` URL (and its HTTPS certificate and Cloud Run's
`ODOO_URL`) survive stopping and starting the VM. A reserved IP costs a little while the VM is stopped.
```bash
gcloud compute addresses create saathi-odoo-ip --region us-central1
IP=$(gcloud compute addresses describe saathi-odoo-ip --region us-central1 --format='value(address)')
gcloud compute instances create saathi-odoo --zone us-central1-a --machine-type e2-medium   --image-family debian-12 --image-project debian-cloud --boot-disk-size 20GB   --tags http-server,https-server --address "$IP"
gcloud compute firewall-rules create allow-web --allow tcp:80,tcp:443 --target-tags http-server,https-server
gcloud compute scp odoo/docker-compose.yml saathi-odoo:docker-compose.yml --zone us-central1-a
gcloud compute ssh saathi-odoo --zone us-central1-a
# on the VM (Debian 12 ships Compose v1 as `docker-compose`):
sudo apt-get update && sudo apt-get install -y docker.io docker-compose
printf 'PG_PASSWORD=%s
ODOO_HOST=%s.sslip.io
' "$(openssl rand -hex 24)" "<IP>" > .env && chmod 600 .env
sudo docker-compose up -d
```
PowerShell note: quote comma lists, e.g. `"--tags=http-server,https-server"`, or PowerShell splits them.

**Hardening built into `odoo/docker-compose.yml`:** the public database manager and database list are
off (`--no-database-list`), only the `saathi` database is served (`--db-filter=(?i)^saathi$`), and
Odoo has no host port: only Caddy (HTTPS) reaches it. Check: `https://<ip>.sslip.io/web/database/manager`
must say *"The database manager has been disabled by the administrator"*.

Because the manager is off, create the database from the command line (not re-tested: our own database
was created in the web UI before the manager was disabled):
```bash
sudo docker-compose run --rm odoo odoo -d saathi -i base --without-demo=all --stop-after-init
sudo docker-compose up -d
```
Then log in at `https://<ip>.sslip.io` as `admin` / `admin`, **change the password at once**, and under
your avatar → *My Preferences → Account Security* create an **API key**. The admin login does not need
to be a real email (Odoo here sends no mail): we use `admin@saathi.local`.

Seed machines and spare parts (from your laptop or Cloud Shell); safe to run twice:
```bash
ODOO_URL=https://<ip>.sslip.io ODOO_DB=saathi ODOO_USER=<admin-login> ODOO_API_KEY=<key>   python scripts/seed_odoo.py
```
Store the key as a secret (read by the Cloud Run service account only) and redeploy:
```bash
printf '%s' '<key>' | gcloud secrets create odoo-api-key --data-file=-
ODOO_URL=https://<ip>.sslip.io ODOO_USER=<admin-login> PROJECT=<id> ./scripts/deploy.sh
```
`/api/health` should show `"cmms": {"system": "Odoo", "real": true}` and the technician app header
**Odoo live** (green) instead of DEMO DATA.

Stop the VM when not working on the project (the static IP keeps the URL):
`gcloud compute instances stop saathi-odoo --zone us-central1-a` — the app then shows *Odoo offline*
and never pretends a work order was saved.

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
