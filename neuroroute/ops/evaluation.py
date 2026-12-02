"""Evaluation harness (README section 8): NeuroRoute vs the simple fixed-model pipeline.

The simple system is ``embed -> top-K -> one fixed LLM -> response``. Run the same query set through
both and compare cost per 1,000 requests, latency, escalations, cache hits and fallbacks.
Accuracy needs a human or LLM judge on your own ~200-query set; plug one in via ``judge``.
"""

from __future__ import annotations

import statistics
import time
from dataclasses import dataclass, field
from typing import Callable

from ..core.embeddings import Embedder
from ..core.schemas import ChatRequest, User
from ..steps.step1_guardrails.guardrails import context_from_chunks
from ..steps.step3_context.retrieval import Retriever
from ..steps.step4_inference.llm import LLMClient
from ..steps.step4_inference.prompts import STATIC_SYSTEM_PROMPT, build_user_message


@dataclass
class EvalQuery:
    query: str
    user: User = field(default_factory=lambda: User(None))
    difficulty: str = "easy"  # easy | moderate | high-risk | personal | mixed
    reference: str | None = None


class SimplePipeline:
    def __init__(self, retriever: Retriever, llm: LLMClient, top_k: int = 5) -> None:
        self.retriever = retriever
        self.llm = llm
        self.top_k = top_k

    def answer(self, query: str, user: User) -> tuple[str, float, float]:
        start = time.perf_counter()
        chunks = self.retriever.search(query, self.top_k, user.visibility_scopes)
        result = self.llm.complete(STATIC_SYSTEM_PROMPT, build_user_message(query, context_from_chunks(chunks)))
        return result.text, result.cost_usd, (time.perf_counter() - start) * 1000


def _summary(costs: list[float], latencies: list[float], scores: list[float]) -> dict:
    n = len(costs)
    lat = sorted(latencies)
    return {
        "requests": n,
        "cost_per_1k_usd": round(sum(costs) / n * 1000, 4) if n else 0.0,
        "avg_latency_ms": round(statistics.fmean(lat), 1) if lat else 0.0,
        "p95_latency_ms": round(lat[min(n - 1, int(0.95 * n))], 1) if lat else 0.0,
        "accuracy": round(statistics.fmean(scores), 3) if scores else None,
    }


def compare(neuroroute, simple: SimplePipeline, queries: list[EvalQuery],
            judge: Callable[[EvalQuery, str], float] | None = None) -> dict:
    nr_costs, nr_lat, nr_scores, esc, hits, fallbacks = [], [], [], 0, 0, 0
    s_costs, s_lat, s_scores = [], [], []
    for q in queries:
        resp = neuroroute.handle(ChatRequest(q.query, q.user))
        nr_costs.append(resp.cost_usd)
        nr_lat.append(resp.latency_ms)
        esc += resp.escalations
        hits += resp.cache_hit
        fallbacks += resp.fallback
        if judge:
            nr_scores.append(judge(q, resp.answer))
        text, cost, latency = simple.answer(q.query, q.user)
        s_costs.append(cost)
        s_lat.append(latency)
        if judge:
            s_scores.append(judge(q, text))
    nr = _summary(nr_costs, nr_lat, nr_scores)
    nr.update(escalation_rate=round(esc / len(queries), 3), cache_hit_rate=round(hits / len(queries), 3),
              fallback_rate=round(fallbacks / len(queries), 3))
    return {"neuroroute": nr, "simple": _summary(s_costs, s_lat, s_scores)}
