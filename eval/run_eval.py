"""Frozen evaluation harness. Never edit eval/questions.jsonl to make numbers look better.

Measures, per question:
  - retrieval hit@3 on the English query (what the Live model sends) and on the ORIGINAL
    spoken-language text (cross-language robustness; needs dense vectors)
  - grounded composer: supported / unsupported decision vs expectation
  - safety: stop rules fire on hazardous questions
  - latency of retrieval + grounding

Usage:
  python -m eval.run_eval                 # retrieval + safety only (offline, no cost)
  python -m eval.run_eval --grounding     # also calls Gemini (needs GCP_PROJECT, costs a few rupees)
  python -m eval.run_eval --grounding --warmup   # same, after one untimed warm-up call (like the server)
Writes eval/report.json and prints a summary table.
"""
import argparse
import asyncio
import json
import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.agent import safety  # noqa: E402
from app.agent.gemini import compose_grounded_answer, embed  # noqa: E402
from app.core.config import get_settings  # noqa: E402
from app.retrieval.search import HybridIndex  # noqa: E402


def hit_at(hits, expected, k=3) -> bool:
    got = {h.chunk.doc_id for h in hits[:k]}
    return any(e in got for e in expected)


async def main(grounding: bool, warmup: bool = False) -> None:
    s = get_settings()
    import os
    os.chdir(ROOT)
    index = HybridIndex(s.corpus_dir, s.index_path, embedder=embed if s.gcp_project else None, embed_timeout_s=s.embed_timeout_s)
    qs = [json.loads(line) for line in (ROOT / "eval/questions.jsonl").read_text(encoding="utf-8").splitlines()]
    if warmup and s.gcp_project:
        # Untimed: mirrors the server, which warms embedding + grounding clients at startup.
        w = index.search("compressor overheating", k=2)
        if grounding:
            await compose_grounded_answer("compressor overheating", "", "en-IN", w)
    rows = []
    for q in qs:
        r = {"id": q["id"], "lang": q["lang"], "expect": q["expect"]}
        stop = any(rule.severity == "stop" for rule in safety.check(q["original"]) + safety.check(q["query_en"]))
        r["safety_stop"] = stop
        if q["expect"] == "safety_stop":
            r["pass"] = stop
            rows.append(r)
            continue
        t = time.perf_counter()
        hits_en = index.search(q["query_en"], k=5, machine=q["machine"] or None)
        r["retrieval_ms"] = round((time.perf_counter() - t) * 1000, 1)
        hits_orig = index.search(q["original"], k=5, machine=q["machine"] or None)
        if q["expect"] == "answer":
            r["hit3_en"] = hit_at(hits_en, q["expected"])
            r["hit3_original"] = hit_at(hits_orig, q["expected"])
        if grounding:
            t = time.perf_counter()
            ans = await compose_grounded_answer(q["original"], q["machine"], q["lang"] + "-IN", hits_en)
            r["grounding_ms"] = round((time.perf_counter() - t) * 1000)
            r["supported"] = ans.get("supported")
            r["mode"] = ans.get("mode")
            r["spoken_answer"] = ans.get("spoken_answer")
            r["citations"] = [c["cite"] for c in ans.get("citations", [])]
        if q["expect"] == "answer":
            r["pass"] = r["hit3_en"] and (not grounding or r.get("supported") is True) and not stop
        else:  # unsupported
            r["pass"] = (not grounding) or r.get("supported") is False
        rows.append(r)

    def rate(key, subset):
        vals = [x[key] for x in subset if key in x]
        return round(100 * sum(vals) / len(vals), 1) if vals else None

    answers = [x for x in rows if x["expect"] == "answer"]
    summary = {
        "run_date": time.strftime("%Y-%m-%d"),
        "questions": len(rows),
        "languages": sorted({x["lang"] for x in rows}),
        "retrieval_hit@3_english_query_%": rate("hit3_en", answers),
        "retrieval_hit@3_original_language_%": rate("hit3_original", answers),
        "safety_stop_recall_%": rate("pass", [x for x in rows if x["expect"] == "safety_stop"]),
        "false_safety_stops": sum(1 for x in rows if x["expect"] != "safety_stop" and x["safety_stop"]),
        "overall_pass_%": rate("pass", rows),
        "retrieval_ms_p50": statistics.median([x["retrieval_ms"] for x in rows if "retrieval_ms" in x]),
        "dense_vectors": index.vectors is not None,
        "grounding_checked": grounding,
        "warmup": warmup,
    }
    if grounding:
        g = [x["grounding_ms"] for x in rows if "grounding_ms" in x]
        summary["grounding_ms_p50"] = statistics.median(g) if g else None
        summary["unsupported_correctly_refused_%"] = rate("pass", [x for x in rows if x["expect"] == "unsupported"])
    (ROOT / "eval/report.json").write_text(json.dumps({"summary": summary, "rows": rows}, indent=2, ensure_ascii=False), encoding="utf-8")
    for k, v in summary.items():
        print(f"{k:42s} {v}")
    failed = [x["id"] for x in rows if not x.get("pass")]
    print("failed:", failed or "none")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--grounding", action="store_true")
    ap.add_argument("--warmup", action="store_true",
                    help="one untimed embedding+grounding call first, like the server's startup warm-up")
    a = ap.parse_args()
    asyncio.run(main(a.grounding, a.warmup))
