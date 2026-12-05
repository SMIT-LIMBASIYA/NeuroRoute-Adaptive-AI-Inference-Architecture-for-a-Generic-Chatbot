"""Metric functions: retrieval (recall / precision / MRR), RAG triad, correctness, latency and cost.

RAG triad (as in TruLens):
* context relevance  - is the retrieved context about the question?
* groundedness       - is the answer supported by the context?
* answer relevance   - does the answer address the question?

Each has a free lexical estimate here; ``judge.py`` replaces them with LLM-judge scores when a
judge model is configured. The report says which one was used.
"""

from __future__ import annotations

import re
import statistics

from ..core.text import content_words, overlap
from ..steps.step6_verification.confidence import HEDGE_PATTERNS, ConfidenceScorer


def doc_id(chunk_id: str) -> str:
    """'events-summit#2' -> 'events-summit'."""
    return chunk_id.split("#", 1)[0]


# --- retrieval ---------------------------------------------------------------------------------
def retrieval_metrics(retrieved_chunk_ids: list[str], relevant_docs: set[str], k: int) -> dict:
    """recall@k: share of relevant documents found in the top-k chunks.
    precision@k: share of the top-k chunks that come from a relevant document.
    mrr: 1 / rank of the first relevant chunk.  hit@k: at least one relevant chunk in the top-k."""
    top = [doc_id(c) for c in retrieved_chunk_ids[:k]]
    if not relevant_docs:
        return {}
    found = relevant_docs & set(top)
    first = next((i for i, d in enumerate(top, 1) if d in relevant_docs), None)
    return {
        f"recall@{k}": round(len(found) / len(relevant_docs), 4),
        f"precision@{k}": round(sum(d in relevant_docs for d in top) / k, 4),
        "mrr": round(1 / first, 4) if first else 0.0,
        f"hit@{k}": 1.0 if found else 0.0,
    }


# --- RAG triad (lexical estimates) --------------------------------------------------------------
def context_relevance(question: str, chunk_texts: list[str]) -> float:
    """Mean share of the question's content words found in each chunk, best chunk counted twice."""
    q = content_words(question)
    if not q or not chunk_texts:
        return 0.0
    scores = [overlap(q, content_words(t)) for t in chunk_texts]
    return round((max(scores) * 2 + statistics.fmean(scores)) / 3, 4)


def groundedness(answer: str, context: str) -> float:
    if not context.strip():
        return 0.0
    return round(overlap(content_words(answer), content_words(context)), 4)


def answer_relevance(question: str, answer: str) -> float:
    if HEDGE_PATTERNS.search(answer):
        return 0.0
    return ConfidenceScorer.coverage(question, content_words(answer))


# --- correctness -------------------------------------------------------------------------------
def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", text.lower().replace("*", ""))


def keyword_correctness(answer: str, must_include: list[str], must_not_include: list[str]) -> float:
    """Share of required facts present ('a|b' = either), 0 if a forbidden fact appears."""
    text = _norm(answer)
    if any(_norm(bad) in text for bad in must_not_include):
        return 0.0
    if not must_include:
        return 1.0
    found = sum(any(_norm(alt) in text for alt in item.split("|")) for item in must_include)
    return round(found / len(must_include), 4)


def is_hedge(answer: str) -> bool:
    return bool(HEDGE_PATTERNS.search(answer)) or "not confident" in answer.lower()


# --- aggregates --------------------------------------------------------------------------------
def percentile(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    return round(ordered[min(len(ordered) - 1, int(p * len(ordered)))], 2)


def mean(values: list[float]) -> float | None:
    values = [v for v in values if v is not None]
    return round(statistics.fmean(values), 4) if values else None
