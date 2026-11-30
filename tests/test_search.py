import json
from pathlib import Path

from app.core.config import get_settings
from app.retrieval.corpus import load_corpus
from app.retrieval.search import HybridIndex, tokenize


def test_corpus_has_citable_chunks():
    chunks = load_corpus(get_settings().corpus_dir)
    assert len(chunks) > 30
    assert all(c.cite for c in chunks)
    assert any(c.cite == "SOP-14 step 4" for c in chunks)
    assert any(c.cite == "Ticket #4471" for c in chunks)


def test_tokenizer_splits_codes():
    t = tokenize("AC-30 alarm A-105")
    assert "ac-30" in t and "30" in t and "a-105" in t


def test_bm25_hits_expected_docs_for_english_queries():
    idx = HybridIndex(get_settings().corpus_dir, None)
    qs = [json.loads(l) for l in Path("eval/questions.jsonl").read_text(encoding="utf-8").splitlines()]
    answers = [q for q in qs if q["expect"] == "answer"]
    hits = 0
    for q in answers:
        res = idx.search(q["query_en"], k=3, machine=q["machine"] or None)
        hits += any(h.chunk.doc_id in q["expected"] for h in res)
    assert hits / len(answers) >= 0.85, f"hit@3 too low: {hits}/{len(answers)}"


def test_machine_boost_prefers_that_machine():
    idx = HybridIndex(get_settings().corpus_dir, None)
    top = idx.search("overheating temperature high", k=1, machine="AC-30")[0]
    assert top.chunk.machine == "AC-30"
