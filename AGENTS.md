# AGENTS.md — rules for anyone (human or AI) changing this repo

1. **Main is always deployable.** Run `pytest -q` and `python -m eval.run_eval` before every commit to main.
   Risky work goes on a branch.
2. **Never edit `eval/questions.jsonl` to improve scores.** Add new questions in a new file if needed.
3. **No new write actions** without the two-phase gate in `app/agent/tools.py` (propose → spoken yes → confirm).
4. **Safety rules run before any model.** Do not move hazard handling into the prompt only.
5. **No secrets in the repo.** `ODOO_API_KEY` comes from Secret Manager; `.env` is git-ignored.
6. **No invented numbers.** UI metrics come from `app/core/metrics.py`. Estimates are labelled "est.".
7. **Corpus is synthetic.** Do not add third-party manuals unless their licence allows it.
8. Live model: `gemini-3.8-live` (no thinking_level). Region: `us-central1`.

Run: see README.md. Deploy: docs/DEPLOY.md. Measure: docs/MEASURE.md.
