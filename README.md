# Saathi — voice maintenance copilot for the factory floor

**Team Yantra Vaani · Build with Google Gemini 2026 · Track: Voice-Powered Enterprise Knowledge & Decision Agent**

A technician standing at a broken machine speaks in Hindi, Telugu, Tamil or Hinglish. Saathi answers
in real time with **native audio-to-audio Gemini Live**, finds the fix in the plant's English manuals,
SOPs and past tickets (**cited**), checks **live spare-part stock**, and creates a **real work order in
Odoo** after a spoken "haan". When the machine is fixed, it captures what worked, by voice, for the next shift.

```
Browser (PWA, mic 16 kHz) ──WebSocket──► FastAPI on Cloud Run ──► Gemini 3.8 Live (Vertex AI, us-central1)
      ▲  24 kHz audio, transcript,              │  tool calls
      │  citations, action cards                ├─► search_knowledge: safety rules → BM25 + Gemini embeddings (RRF)
      │                                         │                     → Gemini Flash-Lite compose + verify (cited, JSON)
Supervisor console ◄── SSE events ──────────────├─► check_spares / propose_action → confirm_action ─► Odoo (JSON-RPC)
                                                └─► capture_fix → review queue → approved → searchable
```

## Why it is trustworthy
| Guarantee | How |
|---|---|
| **Grounded or silent** | The Live model must call `search_knowledge`; answers are composed and checked against numbered sources in one structured call. Unsupported → it says so or escalates. |
| **Safety first, no model involved** | `app/agent/safety.py` regex rules (English, Hinglish, Hindi, Telugu) fire on the tool query *and* on the live transcript. Stop-level hazards block hands-on steps and alert the supervisor. |
| **No action without a real "yes"** | Two-phase writes: `propose_action` → read-back → `confirm_action` executes only if the technician's own transcript contains a clear yes (and no "nahi"), within 120 s. |
| **Whitelisted actions only** | 7 declared tools; anything else is refused. |
| **Never fakes success** | If Odoo is down, the tool returns "nothing was saved" and the UI shows the error. A DEMO badge appears whenever the local stand-in CMMS is used. |
| **Measured, not claimed** | Browser measures end-of-speech → first audio; server logs tool latency and Live API token usage → cost per action (labelled estimate). |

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
pytest -q                       # 20 tests incl. a simulated Live session of the hero flow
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
See [docs/MEASURE.md](docs/MEASURE.md): noise-latency test and the "time to correct procedure" study.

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
