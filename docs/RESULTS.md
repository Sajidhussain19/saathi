# Saathi — measured results

Rule: every number here was measured, with its date and setup. Empty cells are **not measured yet**,
never estimated. Cost figures are estimates from token usage × list price and are labelled "est.".
How each test is run: [MEASURE.md](MEASURE.md). How to pull the raw data: [bottom of this page](#raw-data).

## 1. Live voice on the deployed app (Cloud Run, HTTPS)

**Phone test, 1 Dec 2026** — phone browser on the Cloud Run URL, hero flow in Hinglish on AC-30,
real Odoo 18 CMMS.

| Measure | Result | Source |
|---|---|---|
| Hero steps completed | 5 / 5 in 81 s | stopwatch (team) |
| Speech end → first audio, p50 | **1.85 s** | browser-measured, 6 turns, Cloud Logging (re-computed with `scripts/latency_report.py`) |
| Speech end → first audio, p95 | **2.01 s** | same 6 turns |
| Mean input level (browser) | −57 dBFS (quiet room) | same 6 turns |
| Work order created in Odoo | yes, after a spoken "haan" (WO-2) | Odoo `maintenance.request` |
| Cost per session | ≈ ₹2.65 est. (1 confirmed action) | console, token usage × list price |

## 2. Latency under shop-floor noise

Setup: [MEASURE.md §A](MEASURE.md#a-latency-under-shop-floor-noise). Pick the matching
**Measurement label** on the setup screen before each run, then run `scripts/latency_report.py`.

| Condition | Turns | Understood | p50 latency | p95 latency | Safety stop OK | Date |
|---|---|---|---|---|---|---|
| Quiet | | | | | | |
| 70 dB | | | | | | |
| 80 dB | | | | | | |

## 3. Time to the correct procedure (proxy for MTTR)

Setup: [MEASURE.md §B](MEASURE.md#b-time-to-correct-procedure-study-proxy-for-mttr). Same person,
same scenario: printouts + Ctrl+F (baseline) vs asking Saathi by voice (label **study**). Seconds from
"I have this symptom" to stating the correct next step and its source. Synthetic plant documents.

| # | Scenario (eval id) | Machine | Baseline (s) | Saathi (s) |
|---|---|---|---|---|
| 1 | q01 compressor overheating, what to check | AC-30 | | |
| 2 | q04 fan belt tension / deflection | AC-30 | | |
| 3 | q08 hot but oil cooler cold (thermostatic valve) | AC-30 | | |
| 4 | q11 press ram slow, pump whining | HP-12 | | |
| 5 | q12 pressure low, 160 bar | HP-12 | | |
| 6 | q15 alarm SP-401 spindle overload | CNC-07 | | |
| 7 | q16 low coolant flow at nozzle | CNC-07 | | |
| 8 | q18 conveyor belt running to one side | CV-04 | | |
| 9 | q20 chiller HP-1 high-pressure trip | CH-02 | | |
| 10 | q22 how to apply lockout/tagout | — | | |
| | **Median** | | | |

Reduction = (median baseline − median Saathi) / median baseline: _not measured yet_.
A shorter time to the correct procedure is what we measure; MTTR reduction is the **expected**
outcome of a real plant pilot, not a measured result.

## 4. Cost per action

| Measure | Result | Date / source |
|---|---|---|
| Cost per session with 1 confirmed action | ≈ ₹2.65 est. | 1 Dec 2026 phone test, console (`/api/metrics`) |
| Cross-check with Billing → Reports | | |

## 5. Frozen evaluation set (accuracy)

`python -m eval.run_eval --grounding --warmup` on **30 Nov 2026** — 30 questions (Hindi, Telugu,
English), frozen in `eval/questions.jsonl`; dense index; grounding with `gemini-3.5-flash-lite`.
Full rows: [`eval/report.json`](../eval/report.json).

| Measure | Result |
|---|---|
| Overall pass | **30 / 30 (100 %)** |
| Retrieval hit@3 — English query / original language | 100 % / 100 % |
| Safety-stop recall (hazard questions) | 100 %, 0 false stops |
| Out-of-scope questions correctly refused | 100 % |
| Grounded-answer latency p50 | 1.41 s |
| Retrieval latency p50 | 0.38 s |

Same day without the warm-up call: 93.3 % (q01, q02 hit the 3 s grounding timeout on a cold start),
which is why the server now warms its Gemini clients at startup and at every session start.

## Raw data

* **Since the last restart:** `GET /api/metrics/export` (JSON) or `/api/metrics/export?format=csv`,
  optional `&label=70dB`. One row per measured turn: time, session, label, latency, browser noise level.
* **Durable (survives restarts):** every turn is also a structured log line in Cloud Logging:
  ```bash
  gcloud logging read 'resource.type="cloud_run_revision" AND resource.labels.service_name="saathi"
    AND textPayload:"\"event\": \"latency\""' --freshness=7d --limit=5000 --format=json > latency_logs.json
  python scripts/latency_report.py latency_logs.json
  ```
* **Report from the live service:** `python scripts/latency_report.py https://<service-url>/api/metrics/export`
