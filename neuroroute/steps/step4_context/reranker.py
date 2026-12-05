"""Reranker: reorder the vector DB's candidates so the best few chunks reach the model.

Vector search is fast but coarse. The pipeline fetches ``retrieval_candidates`` chunks (20),
the reranker scores each against the question, and the top ``retrieval_top_k`` (5) go to the
model. Two implementations, both self-hosted with no per-call fee:

* ``HybridLexicalReranker`` - BM25 over the candidates blended with the vector score. No
  dependencies; the default and what the offline demo uses.
* ``CrossEncoderReranker`` - a multilingual cross-encoder (default ``BAAI/bge-reranker-v2-m3``)
  through sentence-transformers. Much better ordering; needs the model download and a few ms
  per candidate on CPU.
"""

from __future__ import annotations

import math
from collections import Counter
from typing import Protocol

from ...core.schemas import Chunk
from ...core.text import STOPWORDS, _stem, tokenize


class Reranker(Protocol):
    name: str

    def rerank(self, query: str, chunks: list[Chunk], top_n: int) -> list[Chunk]: ...


def _terms(text: str) -> list[str]:
    return [_stem(w) for w in tokenize(text) if w not in STOPWORDS and len(w) > 1]


def _min_max(values: list[float]) -> list[float]:
    lo, hi = min(values), max(values)
    if hi - lo < 1e-9:
        return [1.0 if hi > 0 else 0.0 for _ in values]
    return [(v - lo) / (hi - lo) for v in values]


class NoReranker:
    name = "none"

    def rerank(self, query: str, chunks: list[Chunk], top_n: int) -> list[Chunk]:
        return chunks[:top_n]


class HybridLexicalReranker:
    """``lexical_weight`` x BM25 (normalised over the candidates) + the rest x vector similarity."""

    name = "lexical"

    def __init__(self, lexical_weight: float = 0.6, k1: float = 1.2, b: float = 0.75) -> None:
        self.lexical_weight = lexical_weight
        self.k1 = k1
        self.b = b

    def _bm25(self, query_terms: list[str], docs: list[list[str]]) -> list[float]:
        n = len(docs)
        avg_len = sum(len(d) for d in docs) / n or 1.0
        df = Counter(t for d in docs for t in set(d))
        scores = []
        for doc in docs:
            tf = Counter(doc)
            score = 0.0
            for term in set(query_terms):
                if term not in tf:
                    continue
                idf = math.log(1 + (n - df[term] + 0.5) / (df[term] + 0.5))
                freq = tf[term]
                score += idf * freq * (self.k1 + 1) / (freq + self.k1 * (1 - self.b + self.b * len(doc) / avg_len))
            scores.append(score)
        return scores

    def rerank(self, query: str, chunks: list[Chunk], top_n: int) -> list[Chunk]:
        if not chunks:
            return []
        query_terms = _terms(query)
        lexical = _min_max(self._bm25(query_terms, [_terms(c.text) for c in chunks]))
        vector = _min_max([c.score for c in chunks])
        w = self.lexical_weight
        for chunk, lex, vec in zip(chunks, lexical, vector):
            chunk.rerank_score = round(w * lex + (1 - w) * vec, 4)
        return sorted(chunks, key=lambda c: c.rerank_score, reverse=True)[:top_n]


class CrossEncoderReranker:
    name = "cross-encoder"

    def __init__(self, model_name: str = "BAAI/bge-reranker-v2-m3", max_length: int = 512) -> None:
        from sentence_transformers import CrossEncoder  # optional dependency

        self._model = CrossEncoder(model_name, max_length=max_length)

    def rerank(self, query: str, chunks: list[Chunk], top_n: int) -> list[Chunk]:
        if not chunks:
            return []
        logits = self._model.predict([(query, c.text) for c in chunks])
        for chunk, logit in zip(chunks, logits):
            chunk.rerank_score = round(1 / (1 + math.exp(-float(logit))), 4)
        return sorted(chunks, key=lambda c: c.rerank_score, reverse=True)[:top_n]


def build_reranker(kind: str = "lexical", model_name: str = "BAAI/bge-reranker-v2-m3") -> Reranker:
    if kind == "cross-encoder":
        return CrossEncoderReranker(model_name)
    if kind == "none":
        return NoReranker()
    return HybridLexicalReranker()
