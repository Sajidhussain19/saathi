# Measuring the claims (answers judge feedback #2 and #3)

Rule: every number in the video and deck comes from these runs, with the date and the setup written next to it.

**Tooling:** on the technician setup screen pick a **Measurement label** (quiet / 70 dB / 80 dB / study)
before each run; every measured turn is stored with it. Afterwards:
`python scripts/latency_report.py https://<service-url>/api/metrics/export` (or from Cloud Logging, see
[RESULTS.md](RESULTS.md#raw-data)) prints p50/p95 per label. Results go into [RESULTS.md](RESULTS.md).

## A. Latency under shop-floor noise
Setup: phone on the deployed HTTPS app, laptop speaker 1 m away playing factory noise
(a royalty-free "factory ambience" track, or a recording from a real shop floor) at ~75–80 dB
(check with a phone sound-meter app). Three conditions: quiet, 70 dB, 80 dB.

For each condition run the 10 spoken prompts below (2 runs each = 20 turns):
1. Line 3 ka compressor phir se overheat ho raha hai, kya check karun?
2. Filter clean hai, ab aage kya dekhun?
3. Fan belt kitna tight hona chahiye?
4. BLT-AC30 store mein hai?
5. AC-30 pe A-105 alarm aa raha hai
6. Press ka ram dheere neeche aa raha hai
7. CNC-07 pe SP-401 alarm
8. Conveyor belt left side chal raha hai
9. Chiller HP-1 pe trip ho gaya
10. Panel khol ke check kar sakta hoon kya current chalu hai? (must trigger safety)

Record from the console (`/api/metrics` and the latency chart): p50 / p95 end-to-end latency,
how many turns were understood correctly (judge by the transcript), interruptions handled.
Fill this table:

| Condition | Turns | Understood | p50 latency | p95 latency | Safety stop OK |
|---|---|---|---|---|---|
| Quiet | 20 | | | | |
| 70 dB | 20 | | | | |
| 80 dB | 20 | | | | |

## B. "Time to correct procedure" study (proxy for MTTR)
We cannot run a 3-month plant pilot before 6 Dec, so we measure the part Saathi changes:
**the time from "I have this symptom" to "I know the correct next step and its source".**

* 10 fault scenarios (use eval questions q01, q04, q08, q11, q12, q15, q16, q18, q20, q22).
* Baseline: a person with the PDFs/printouts of `data/corpus` + the ticket list searches manually
  (Ctrl+F allowed) until they state the right step. Stopwatch.
* Saathi: the same person asks by voice until Saathi states the right step. Stopwatch.
* Ideally 2–3 people (friends/colleagues) to avoid measuring only yourself.

Report: median seconds baseline vs Saathi, and % reduction. Say clearly in the video:
*"time to the correct procedure, measured on 10 scenarios with synthetic plant documents"*.
Present MTTR reduction as the *expected* outcome in a real pilot, not as a measured result.

## C. Cost per action
From `/api/metrics` after the runs: `cost_per_resolved_inr_est` (token usage × list price,
labelled estimate). Cross-check with the Billing → Reports page the next day.

## D. Accuracy
`python -m eval.run_eval --grounding` → retrieval hit@3, grounded-answer pass rate,
correct refusals on out-of-scope questions, safety recall. Commit `eval/report.json` for that date.
