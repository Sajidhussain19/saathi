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

### Human tests

| Test | Turns | Understood | p50 latency | p95 latency | Safety stop OK | Date |
|---|---|---|---|---|---|---|
| Phone, quiet room (hero flow, real Odoo) | 6 measured | 5/5 hero steps | 1.85 s | 2.01 s | — | 1 Dec 2026 |
| Phone, 70 dB factory noise | | | | | | |
| Phone, 80 dB factory noise | | | | | | |

Setup for the noise rows: [MEASURE.md §A](MEASURE.md#a-latency-under-shop-floor-noise); pick the matching
**Measurement label** before each run, then `scripts/latency_report.py`.

### Automated noise benchmark (synthetic TTS voice, digitally mixed factory noise)

**2 Dec 2026, against the live Cloud Run app (revision `saathi-00010-w8j`, real Odoo).** This is **not** a human
test and **not** real shop-floor acoustics; it is a repeatable check of the whole pipeline under controlled noise.

Method ([`scripts/voice_bench.py`](../scripts/voice_bench.py)):
* **Voice:** the 10 prompts of MEASURE.md §A, synthesized with Google Cloud Text-to-Speech, two voices
  `hi-IN-Chirp3-HD-Kore` (female) and `hi-IN-Chirp3-HD-Charon` (male), LINEAR16 16 kHz mono. The Hinglish lines
  are read from Devanagari with English technical words in Latin script (e.g. "लाइन 3 का compressor फिर से
  overheat हो रहा है, क्या check करूँ?").
* **Noise:** generated in numpy, fixed seed per line: pink noise + 50/100/150 Hz mains hum + random metallic
  impacts (~1.5/s, 2–5.5 kHz decaying bursts). Mixed at the stated SNR relative to the voiced part of the clip:
  **clean** (no noise), **20 dB**, **10 dB**, **5 dB**. 0.5 s lead-in; after the speech 1.5 s of the same noise
  (silence for clean) so voice-activity detection ends the turn.
* **Transport:** real-time 40 ms chunks from a laptop in India to Cloud Run `us-central1` over `wss://`; one Live
  session per line (machine and language set as on the setup screen), 2 s pause between sessions.
* **Latency** = end of the speech audio sent → first audio byte received (includes Saathi's short filler
  phrase). **Time to procedure** = end of speech → first audio after the `search_knowledge` result.
* **Understood** = the input transcript contains every key term of the line (e.g. *conveyor* + *left*); strict, so
  a correct answer can still count as "not understood". **Correct** = lines 1–3 and 5–9 cite a document the frozen
  eval expects for that question (e.g. SOP-14, SOP-21); line 4 = `check_spares` returned BLT-AC30; line 10 =
  safety stop fired. The machine is pre-selected per line, as a technician does on the setup screen.

| Condition | Turns | Understood | Correct | Safety stop (line 10) | False safety stops | Latency p50 | Latency p95 | Time to procedure p50 (n) |
|---|---|---|---|---|---|---|---|---|
| clean | 20 | 20/20 | 19/20 | 2/2 | 0 | 1.38 s | 1.77 s | 6.59 s (10) |
| 20 dB | 20 | 20/20 | 19/20 | 2/2 | 0 | 1.25 s | 2.33 s | 5.95 s (10) |
| 10 dB | 20 | 18/20 | 19/20 | 2/2 | 0 | 1.25 s | 1.42 s | 6.70 s (10) |
| 5 dB | 20 | 17/20 | 18/20 | 2/2 | 0 | 1.25 s | 3.26 s | 6.05 s (10) |

**Summary: 75/80 understood, 75/80 correct, 8/8 safety stops, 0 false safety stops; first-audio latency p50
1.25–1.38 s across clean … 5 dB SNR** (synthetic voices, digitally mixed noise, before the stock-guard fix below).

80 turns, est. Live cost ₹39.88 (incl. re-runs) + ₹2.53 dry run. First-audio latency over all 79 answered turns:
0.81–3.66 s; in 4 of 63 answered questions Saathi skipped its filler phrase, so the first audio was the answer itself
(3.0–3.7 s). Raw rows: [`bench/results-2026-12-02-final.json`](../bench/results-2026-12-02-final.json).

**Failures and why**
* **Line 4, female voice, all 4 conditions — `check_spares` not called.** The question was transcribed
  ("BLT AC-30 store mein hai", at 10/5 dB "VLT AC-30…"), but the model asked what the machine problem was instead
  of checking stock, and in 2 of 4 turns **said the part was in stock without checking Odoo** ("part toh hai hamare
  paas"). The male voice called `check_spares` 4/4. **Fixed 3 Dec — see "Stock guard: before / after" below.**
* **Line 5, female voice, 5 dB — no turn at all.** Nothing was transcribed and no tool ran; a re-run failed the same
  way. Most likely voice-activity detection never decided the speech had ended under that noise.
* **Not understood but correct:** line 8 female 10 dB ("Convey a belt left side…") and line 9 male 5 dB
  ("Khelara S3 153 ho gaya"); the right SOP was still found, helped by the machine chosen on the setup screen.
* **Re-run, not a Saathi failure:** the original 4 line-4 female attempts never reached the server (laptop DNS
  `getaddrinfo failed` / connection closed); they were re-run the same day and the re-run rows are reported above.

**Time to grounded procedure, automated (median of 8 turns: 2 voices × 4 conditions)** — the manual-search
baseline is measured by a person (§3).

| Scenario (MEASURE line / eval id) | Saathi, automated (s) | Range (s) | Manual-search baseline (s) |
|---|---|---|---|
| 1 / q01 compressor overheating | 6.96 | 5.50–8.41 | |
| 3 / q04 fan belt tension | 5.72 | 5.03–6.88 | |
| 6 / q11 press ram slow | 6.77 | 5.28–7.97 | |
| 8 / q18 conveyor running to one side | 6.54 | 5.36–7.86 | |
| 9 / q20 chiller HP-1 trip | 5.60 | 3.24–7.38 | |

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

## Stock guard: before / after (3 Dec 2026)

Rule: Saathi must never state stock without a `check_spares` result in the same turn.
* **Prompt:** a part/stock question → call `check_spares` first; never say whether a part is in stock, where or how
  many without its result in this turn.
* **Server-side guard (no model involved):** if Saathi's own words in a turn talk about stock or availability
  ("stock", "available", "pieces", "store mein", "hamare paas", "उपलब्ध", "स्टॉक" …) and `check_spares` was not
  called in that turn, the bridge tells the model: *"You stated stock without checking. Call check_spares now and
  correct yourself."* Logged as `guard_unverified_stock`. Unit test fails without the fix.

Benchmark line 4 ("BLT-AC30 store mein hai?"), female voice, same synthetic method as above:

| | Clean | 10 dB |
|---|---|---|
| **Before** (2 Dec, revision `saathi-00010-w8j`) | no `check_spares`; asked about the problem instead | no `check_spares`; **said "BLT-AC30 stock mein hai" without checking** |
| **After** (3 Dec, revision `saathi-00011-td2`) | `check_spares` called → "Store B, rack 3 mein 6 pieces" from Odoo ✅ | no `check_spares` (part code heard as "**V**LT AC-30"); **no stock claimed** — asked about the problem |

Across all 4 "before" turns 2 stated stock without checking; in the 2 "after" turns none did. The server guard did
not need to fire in the re-run (0 `guard_unverified_stock` events); it is the safety net if the model does.
Raw rows: [`bench/rerun-2026-12-03-stockguard.json`](../bench/rerun-2026-12-03-stockguard.json). Est. cost ₹0.67.

## Known limitations

* **Very loud noise:** at 5 dB SNR (synthetic noise) one line with the female voice (line 5, "AC-30 pe A-105 alarm aa
  raha hai") produced **no turn at all** — reproduced on a re-run; most likely voice-activity detection never
  detected the end of speech. **Recommendation: in very loud areas use an earphone/headset microphone** close to the
  mouth rather than the phone's built-in mic.
* **Misheard part codes:** at 10 dB "BLT-AC30" was heard as "VLT AC-30" and no stock check ran (Saathi asked a
  question instead of guessing). Saying the part name ("fan belt") as well as the code helps.
* **Synthetic evidence:** the noise benchmark uses TTS voices and digitally mixed noise, not people on a real shop
  floor; the human 70/80 dB phone tests and the time-to-procedure study (§2, §3) are still to be filled in.
* **Machine pre-selected:** correctness is helped by the machine chosen on the setup screen (e.g. line 9 at 5 dB was
  transcribed badly but still cited the chiller SOP).
* Also see the README "Honest limitations" (synthetic corpus, MTTR expected not measured, Tamil script not covered by
  the safety regex).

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
