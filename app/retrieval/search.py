"""Hybrid retrieval: BM25 (exact part numbers, error codes) + dense embeddings
(meaning, cross-language), fused with Reciprocal Rank Fusion.

Dense vectors are precomputed by scripts/build_index.py with gemini-embedding-001
(multilingual) and stored in data/index.npz, so a query costs one embedding call.
If the index or the embedding call is unavailable, search degrades to BM25 only
(fail-safe: slower recall, never a crash).
"""
import logging
import math
import re
import threading
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from .corpus import Chunk, load_corpus

log = logging.getLogger("saathi.search")

TOKEN = re.compile(r"[a-z0-9]+(?:[-.][a-z0-9]+)*")
STOP = set("""a an the and or of to in on for with is are was were be been it this that at by from as
not no do does did can could should would will your you we our their his her its into than then so if
when what which who how why kya hai hain ka ki ke ko se me mein aur bhi""".split())


def tokenize(text: str) -> list[str]:
    toks = TOKEN.findall(text.lower())
    out = []
    for t in toks:
        if t in STOP:
            continue
        out.append(t)
        if "-" in t:                       # "ac-30" also matches "ac 30"
            out.extend(p for p in t.split("-") if p)
    return out


class BM25:
    def __init__(self, docs: list[list[str]], k1: float = 1.5, b: float = 0.75) -> None:
        self.k1, self.b = k1, b
        self.docs = docs
        self.doc_len = [len(d) for d in docs]
        self.avgdl = (sum(self.doc_len) / len(docs)) if docs else 0.0
        self.tf = [Counter(d) for d in docs]
        df: Counter = Counter()
        for d in docs:
            df.update(set(d))
        n = len(docs)
        self.idf = {t: math.log(1 + (n - f + 0.5) / (f + 0.5)) for t, f in df.items()}

    def scores(self, query: list[str]) -> np.ndarray:
        out = np.zeros(len(self.docs))
        for i, tf in enumerate(self.tf):
            s = 0.0
            for t in query:
                if t not in tf:
                    continue
                f = tf[t]
                denom = f + self.k1 * (1 - self.b + self.b * self.doc_len[i] / (self.avgdl or 1))
                s += self.idf.get(t, 0.0) * f * (self.k1 + 1) / denom
            out[i] = s
        return out


_EMBED_POOL = ThreadPoolExecutor(max_workers=4, thread_name_prefix="embed")


@dataclass
class Hit:
    chunk: Chunk
    score: float
    bm25_rank: int | None
    dense_rank: int | None


class HybridIndex:
    def __init__(self, corpus_dir: str, index_path: str | None = None, embedder=None,
                 embed_timeout_s: float = 2.0) -> None:
        self.corpus_dir = corpus_dir
        self.index_path = index_path
        self.embedder = embedder          # callable(list[str], task) -> np.ndarray | None
        self.embed_timeout_s = embed_timeout_s
        self._lock = threading.Lock()
        self.reload()

    def reload(self) -> None:
        chunks = load_corpus(self.corpus_dir)
        bm25 = BM25([tokenize(f"{c.title} {c.machine} {c.text}") for c in chunks])
        vectors = None
        if self.index_path and Path(self.index_path).exists():
            data = np.load(self.index_path, allow_pickle=False)
            ids = list(data["ids"])
            vec_by_id = dict(zip(ids, data["vectors"]))
            if all(c.id in vec_by_id for c in chunks):
                vectors = np.stack([vec_by_id[c.id] for c in chunks]).astype(np.float32)
                vectors /= np.linalg.norm(vectors, axis=1, keepdims=True) + 1e-9
            else:
                missing = [c.id for c in chunks if c.id not in vec_by_id]
                log.warning("index.npz is stale (%d chunks missing vectors); dense search off until rebuilt", len(missing))
        with self._lock:
            self.chunks, self.bm25, self.vectors = chunks, bm25, vectors
        log.info("corpus loaded: %d chunks, dense=%s", len(chunks), vectors is not None)

    def _dense_ranks(self, query: str) -> np.ndarray | None:
        if self.vectors is None or self.embedder is None:
            return None
        try:
            # Hard limit: a stalled embedding call must not freeze a live answer (seen 1 Dec).
            fut = _EMBED_POOL.submit(self.embedder, [query], "RETRIEVAL_QUERY")
            q = fut.result(timeout=self.embed_timeout_s)
            if q is None:
                return None
            q = np.asarray(q[0], dtype=np.float32)
            q /= np.linalg.norm(q) + 1e-9
            return self.vectors @ q
        except FutureTimeout:
            log.warning("dense search timed out after %.1f s, BM25 only", self.embed_timeout_s)
            return None
        except Exception as e:  # fail safe: BM25 only
            log.warning("dense search failed, BM25 only: %s", e)
            return None

    def doc_chunks(self, doc_id: str) -> list[Chunk]:
        """All chunks of one document in file order (SOP safety block, step 1, step 2, ...)."""
        with self._lock:
            chunks = self.chunks
        return [c for c in chunks if c.doc_id == doc_id]

    def search(self, query: str, k: int = 5, machine: str | None = None, rrf_k: int = 60) -> list[Hit]:
        with self._lock:
            chunks, bm25 = self.chunks, self.bm25
        if not chunks:
            return []
        bm = bm25.scores(tokenize(query + " " + (machine or "")))
        bm_order = [i for i in np.argsort(-bm) if bm[i] > 0]
        dense = self._dense_ranks(query)
        dense_order = list(np.argsort(-dense)) if dense is not None else []

        fused: dict[int, float] = {}
        bm_rank = {i: r for r, i in enumerate(bm_order)}
        de_rank = {i: r for r, i in enumerate(dense_order[: max(20, k * 4)])}
        for i, r in bm_rank.items():
            fused[i] = fused.get(i, 0) + 1 / (rrf_k + r + 1)
        for i, r in de_rank.items():
            fused[i] = fused.get(i, 0) + 1 / (rrf_k + r + 1)
        if machine:   # gentle boost for the machine the technician is standing at
            m = machine.lower()
            for i in fused:
                if chunks[i].machine and chunks[i].machine.lower() == m:
                    fused[i] *= 1.25
        order = sorted(fused, key=lambda i: -fused[i])[:k]
        return [Hit(chunks[i], fused[i], bm_rank.get(i), de_rank.get(i)) for i in order]
