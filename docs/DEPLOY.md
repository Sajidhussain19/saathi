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
* **"language_code" error on connect**: the bridge automatically retries without it.
* **No audio on iPhone**: tap the screen once after starting (Safari audio unlock).
* **WebSocket closes after a few minutes**: check Cloud Run `--timeout 3600` and `--session-affinity`.
