"""Embed every corpus chunk with gemini-embedding-001 and save data/index.npz.

Run after changing the corpus:  python scripts/build_index.py
Cost: a few paise for this corpus size.
"""
import os
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.chdir(ROOT)

from app.agent.gemini import embed  # noqa: E402
from app.core.config import get_settings  # noqa: E402
from app.retrieval.corpus import load_corpus  # noqa: E402

s = get_settings()
chunks = load_corpus(s.corpus_dir)
texts = [f"{c.title}\n{c.machine}\n{c.text}" for c in chunks]
vecs = embed(texts, "RETRIEVAL_DOCUMENT")
if vecs is None:
    sys.exit("GCP_PROJECT is not set; cannot build dense index (BM25 still works).")
np.savez(s.index_path, ids=np.array([c.id for c in chunks]), vectors=np.array(vecs, dtype=np.float32))
print(f"saved {len(chunks)} vectors -> {s.index_path}")
