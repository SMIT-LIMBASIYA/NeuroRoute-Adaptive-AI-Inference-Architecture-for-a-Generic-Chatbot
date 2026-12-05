"""Knowledge search = vector retrieval of candidates, then reranking to the final top-K.

Shared by the RAG route and the agentic flow so both get the same filtering, category
fallback and reranking, and both report the same trace steps.
"""

from __future__ import annotations

from ...core.schemas import Chunk, User
from ...core.trace import SKIP, WARN, Tracer
from .reranker import Reranker
from .retrieval import Retriever


class KnowledgeSearch:
    def __init__(self, retriever: Retriever, reranker: Reranker, candidates: int = 20, top_k: int = 5,
                 min_category_score: float = 0.2) -> None:
        self.retriever = retriever
        self.reranker = reranker
        self.candidates = max(candidates, top_k)
        self.top_k = top_k
        self.min_category_score = min_category_score

    def candidates_for(self, query: str, user: User, category: str | None, vector: list[float] | None = None,
                       tracer: Tracer | None = None, label: str = "Qdrant retrieval",
                       step: str = "retrieval") -> list[Chunk]:
        tracer = tracer or Tracer()
        with tracer.step(step, label) as s:
            categories = [category] if category and category != "general" else None
            chunks = self.retriever.search(query, self.candidates, user.visibility_scopes, categories, vector=vector)
            if categories and (not chunks or chunks[0].score < self.min_category_score):
                # The category guess was wrong or too narrow: search the whole knowledge base.
                chunks = self.retriever.search(query, self.candidates, user.visibility_scopes, vector=vector)
                s.detail["category_fallback"] = True
            s.detail.update(candidates=len(chunks), category=category,
                            top_scores=[round(c.score, 3) for c in chunks[:5]])
            if not chunks:
                s.status = WARN
        return chunks

    def rerank(self, query: str, chunks: list[Chunk], tracer: Tracer | None = None) -> list[Chunk]:
        tracer = tracer or Tracer()
        with tracer.step("rerank", f"Rerank ({self.reranker.name})") as s:
            if not chunks:
                s.status = SKIP
                return []
            before = [c.id for c in chunks[:self.top_k]]
            ranked = self.reranker.rerank(query, chunks, self.top_k)
            s.detail.update(kept=len(ranked), of=len(chunks),
                            order_changed=[c.id for c in ranked] != before,
                            top=[c.summary() for c in ranked[:3]])
        return ranked

    def search(self, query: str, user: User, category: str | None, vector: list[float] | None = None,
               tracer: Tracer | None = None) -> list[Chunk]:
        return self.rerank(query, self.candidates_for(query, user, category, vector, tracer), tracer)
