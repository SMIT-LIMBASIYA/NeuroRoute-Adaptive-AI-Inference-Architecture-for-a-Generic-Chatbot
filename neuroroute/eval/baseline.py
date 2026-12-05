"""The "simple system" from docs/DESIGN.md: embed -> top-K -> one fixed LLM -> response.

No guardrails, routing, cache, reranker or escalation. The evaluation runs it on the same golden
set to show what NeuroRoute's extra steps buy in accuracy, latency and cost.
"""

from __future__ import annotations

import time
from dataclasses import dataclass

from ..core.schemas import User
from ..steps.step1_guardrails.guardrails import context_from_chunks
from ..steps.step4_context.retrieval import Retriever
from ..steps.step5_inference.llm import LLMClient
from ..steps.step5_inference.prompts import STATIC_SYSTEM_PROMPT, build_user_message


@dataclass
class BaselineAnswer:
    answer: str
    cost_usd: float
    latency_ms: float
    chunk_ids: list[str]
    chunk_texts: list[str]
    context: str


class SimplePipeline:
    def __init__(self, retriever: Retriever, llm: LLMClient, top_k: int = 5, name: str = "simple") -> None:
        self.retriever = retriever
        self.llm = llm
        self.top_k = top_k
        self.name = name

    def answer(self, query: str, user: User) -> BaselineAnswer:
        start = time.perf_counter()
        chunks = self.retriever.search(query, self.top_k, user.visibility_scopes)
        context = context_from_chunks(chunks)
        result = self.llm.complete(STATIC_SYSTEM_PROMPT, build_user_message(query, context))
        return BaselineAnswer(result.text, result.cost_usd, (time.perf_counter() - start) * 1000,
                              [c.id for c in chunks], [c.text for c in chunks], context)
