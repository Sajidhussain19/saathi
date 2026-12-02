# Saathi — voice maintenance copilot for the factory floor

**Team Yantra Vaani · Build with Google Gemini 2026 · Track: Voice-Powered Enterprise Knowledge & Decision Agent**

> **Live app:** https://saathi-99765920759.us-central1.run.app &nbsp;·&nbsp;
> **Supervisor console:** https://saathi-99765920759.us-central1.run.app/console &nbsp;·&nbsp;
> **Results:** [docs/RESULTS.md](docs/RESULTS.md) &nbsp;·&nbsp; MIT licence

A technician standing at a broken machine speaks in Hindi, Telugu, Tamil or Hinglish. Saathi answers
in real time with **native audio-to-audio Gemini Live**, finds the fix in the plant's English manuals,
SOPs and past tickets (**cited**), checks **live spare-part stock**, and creates a **real work order in
Odoo** after a spoken "haan". When the machine is fixed, it captures what worked, by voice, for the next shift.

## Try it in 30 seconds
1. Open the **live app** on a phone or laptop (Chrome or Safari; earphones help). Open the **console** in a
   second tab to watch tool calls, citations and work orders appear.
2. Setup: any name · Machine **AC-30 · Line 3 air compressor** · Language **हिन्दी / Hinglish** → **Start talking**
   (allow the microphone; on iPhone tap the screen once so audio can play).
3. Say these five lines, one at a time, waiting for each answer:
   1. *"Line 3 ka compressor phir se overheat ho raha hai, kya check karun?"* → safety first, then SOP-14 step 1, cited
   2. *"Filter already check kar liya."* → the **next** step in SOP order (oil level)
   3. *"Fan belt BLT-AC30 store mein hai?"* → live stock from Odoo
   4. *"Work order bana do."* → it reads the work order back and asks; then *"Haan, bana do."* → real Odoo work order
   5. *"Belt badalne se theek ho gaya."* → the fix is captured for supervisor review

Interrupt it any time (barge-in). Try a hazard too: *"panel khol ke check karun kya current chalu hai?"*
— Saathi stops, gives no hands-on steps and alerts the supervisor.

## Architecture
```
 Technician phone (PWA, mic 16 kHz) ──WebSocket──► FastAPI on Cloud Run (us-central1)
      ▲  24 kHz audio, transcripts,                     │  Gemini Live session + tool calls
      │  citations, action cards                        │
      │                          ┌──────────────────────┴─────────────────────────────────────┐
      │                          │ gemini-3.8-live (native audio, Vertex AI, us-central1)      │
      │                          └──┬──────────────┬───────────────┬──────────────┬───────────┘
      │      search_knowledge ◄─────┘   check_spares│  propose_action│   capture_fix│
      │   safety rules (no model) ──►   ─────────►  │  → read-back   │   → review   │
      │   BM25 + gemini-embedding-001   Odoo stock  │  → spoken "yes"│     queue    │
      │   (RRF) → SOP steps in order                │  → confirm_action ─► Odoo 18 work order
      │   → gemini-3.5-flash-lite compose + verify  │     (JSON-RPC over HTTPS, key in Secret Manager)
      │     (cited JSON, 3 s budget, global)        │
 Supervisor console ◄── Server-Sent Events ── every tool call, answer, safety stop, latency, cost
                                         └──► Cloud Logging (structured, durable metrics)
```

## Built on Gemini Enterprise Agent Platform (Vertex AI) and Google Cloud
| Service | What Saathi uses it for | Why |
|---|---|---|
| **Gemini Live API** — `gemini-3.8-live` | Native audio-to-audio conversation, barge-in, transcripts, function calling | One model hears, decides which tool to call and speaks back: p50 1.85 s speech-end → first audio on a phone (1 Dec) |
| **Gemini** — `gemini-3.5-flash-lite` (location `global`) | Compose + verify each answer against numbered sources in one structured JSON call | Fits the 3 s budget (p50 1.41 s); the answer is cited or refused |
| **Gemini Embeddings** — `gemini-embedding-001` | Multilingual dense retrieval, fused with BM25 | Hindi/Telugu questions find English SOPs (hit@3 100 % on the frozen set) |
| **Cloud Run** | HTTPS hosting, WebSockets (60-min timeout, session affinity) | Serverless, one-command deploy, scales to zero after the demo |
| **Secret Manager** | Odoo API key | No secret in the repo or the image; read only by the service account |
| **IAM** | Dedicated service account `saathi-run` with `aiplatform.user` (+ access to that one secret) | Least privilege |
| **Cloud Logging** | Structured events: tool calls, safety stops, per-turn latency with labels | Metrics survive restarts; `scripts/latency_report.py` reads them |
| **Cloud Build + Artifact Registry** | Build the container from source on deploy | Reproducible builds |
| **Compute Engine** | Small VM running Odoo 18 Community (Maintenance + Inventory) behind Caddy HTTPS | A **real** CMMS, not a mock |

## Agent design
1. **Live tool calling.** Seven declared tools (`search_knowledge`, `check_spares`, `propose_action`,
   `confirm_action`, `cancel_action`, `capture_fix`, `escalate`); anything else is refused.
2. **Deterministic safety before any model.** Regex hazard rules (English, Hinglish, Hindi, Telugu) run on the
   tool query *and* on the live transcript; a stop-level hazard blocks hands-on steps and alerts the supervisor.
3. **Grounding check.** Every answer is composed from numbered sources and marked supported/unsupported in
   the same call; unsupported → Saathi says so or escalates. The top SOP's steps are passed in order, with the
   steps already done, so it gives the **next** step and never skips one.
4. **Two-phase spoken confirmation.** `propose_action` → read-back → `confirm_action` writes only if the
   technician's own transcript has a clear yes (no "nahi") within 120 s. If the model ever *says* "done" after
   a yes without calling `confirm_action`, the server catches it and makes it call the tool — it never fakes success.
5. **Real Odoo.** Work orders are `maintenance.request` records and stock comes from Odoo Inventory over JSON-RPC.
   If Odoo is down, Saathi says nothing was saved.
6. **Knowledge capture.** "What fixed it?" is saved with the technician's own words, reviewed by a supervisor,
   then becomes searchable for the next shift.

## Why it is trustworthy
| Guarantee | How |
|---|---|
| **Grounded or silent** | The Live model must call `search_knowledge`; answers are composed and checked against numbered sources in one structured call. Unsupported → it says so or escalates. |
| **Safety first, no model involved** | `app/agent/safety.py` rules fire on the tool query *and* on the live transcript. Stop-level hazards block hands-on steps and alert the supervisor. |
| **No action without a real "yes"** | Two-phase writes with a server-side check of the transcript; a spoken "created" without `confirm_action` is caught. |
| **Whitelisted actions only** | 7 declared tools; anything else is refused. |
| **Never fakes success** | If Odoo is down, the tool returns "nothing was saved" and the UI shows the error. A DEMO badge appears whenever the local stand-in CMMS is used. |
| **Measured, not claimed** | Browser measures end-of-speech → first audio per turn; server logs tool latency and token usage → cost (labelled estimate). See [RESULTS.md](docs/RESULTS.md). |

## Results so far
Measured only — details, dates and empty tables still to fill in [docs/RESULTS.md](docs/RESULTS.md).
* **Frozen 30-question set (30 Nov 2026):** 30/30 pass; retrieval hit@3 100 % (English and original
  Hindi/Telugu); safety-stop recall 100 %, 0 false stops; out-of-scope questions refused 100 %.
* **Phone test on the live app (1 Dec 2026):** hero flow 5/5 steps in 81 s; speech-end → first audio
  p50 1.85 s / p95 2.01 s (6 turns); real Odoo work order; ≈ ₹2.65 per session (est., 1 action).
* **Automated noise benchmark (2 Dec 2026, SYNTHETIC TTS voices + digitally mixed factory noise, 80 turns on
  the live app):** safety stop 8/8; correct 19/20 clean → 18/20 at 5 dB SNR; first audio p50 1.25–1.38 s; time to the
  grounded procedure p50 ≈ 6 s. Two open failures are documented (stock question with one voice, one 5 dB turn).

## Honest limitations
* **Synthetic corpus.** All SOPs, the manual excerpt and tickets in `data/corpus` were written for this demo;
  no real plant data and no third-party manuals.
* **MTTR is an expected outcome, not a measured one.** We measure *time to the correct procedure* (symptom →
  correct next step and its source) as the part Saathi changes; a plant pilot would measure MTTR.
* **Small sample so far.** Latency figures come from one phone session; noise tests (70/80 dB) and the
  time-to-procedure study are in progress — see RESULTS.md.
* **Safety rules** cover English, Hinglish, Hindi and Telugu text, not Tamil script; the English search
  query that every tool call carries is still checked.
* **Prototype hosting.** One Cloud Run instance (in-memory console stream); Odoo on a single small VM.

## Run locally (5 minutes)
```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
cp .env.example .env            # set GCP_PROJECT; leave ODOO_* empty for demo data
gcloud auth application-default login
python scripts/build_index.py   # optional: dense multilingual vectors
uvicorn app.main:app --reload --port 8080
# technician app: http://localhost:8080      console: http://localhost:8080/console
```
Tests and evaluation (offline, free):
```bash
pytest -q                       # 32 tests incl. a simulated Live session of the hero flow
python -m eval.run_eval         # frozen 30-question set (hi / te / en): retrieval + safety
python -m eval.run_eval --grounding   # also checks Gemini-composed answers (costs a few rupees)
```

## Models and regions
| Job | Model | Vertex location |
|---|---|---|
| Voice (native audio in/out) | `gemini-3.8-live` | `us-central1` |
| Embeddings (dense search) | `gemini-embedding-001` | `us-central1` |
| Grounded answer (compose + verify, 3 s budget) | `gemini-3.5-flash-lite` | `global` |

Why the split (measured 30 Nov 2026, project `saathi-yantra-vaani`):
* Flash text models return **404 in `us-central1`** for this project and answer only at `global`;
  embeddings are the opposite. Hence the separate `GROUNDING_LOCATION` setting.
* Latency of one grounding call (single timed call each): `gemini-3.5-flash-lite` 1.3 s,
  `gemini-3.5-flash` (thinking minimal) 3.7 s, `gemini-3.8-flash` 6.7 s (thinking low) to 16 s
  (default). Only flash-lite fits the 3 s budget; over the 30-question eval its p50 was 1.5 s.
* The first grounding call after a cold start took ~5.6 s, so the server warms both clients at startup.

## Deploy
See [docs/DEPLOY.md](docs/DEPLOY.md): Cloud Run (HTTPS) in one command, Odoo on a small VM, secrets in Secret Manager.

## Measuring the claims
See [docs/MEASURE.md](docs/MEASURE.md) (how) and [docs/RESULTS.md](docs/RESULTS.md) (what we measured).
Pick a *Measurement label* on the setup screen, then `python scripts/latency_report.py <url>/api/metrics/export`.

## Repo map
```
app/live/bridge.py        browser <-> Gemini Live, tool dispatch, latency + usage metrics
app/live/prompts.py       system instruction (persona -> rules -> guardrails -> tools)
app/agent/tools.py        the whitelist + two-phase confirmation gate
app/agent/safety.py       deterministic hazard rules
app/agent/gemini.py       Vertex client, embeddings, grounded composer
app/retrieval/            corpus loader (citable chunks) + hybrid BM25/dense search
app/integrations/cmms.py  Odoo JSON-RPC client (real) + labelled demo stand-in
web/                      technician PWA + supervisor console (vanilla JS, AudioWorklets)
data/corpus/              synthetic SOPs, manual excerpt, tickets (no third-party content)
eval/                     frozen questions + harness
```

All plant documents in `data/corpus` are **synthetic**, written for this demo.
