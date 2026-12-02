"""Agentic flow for mixed questions: combine the user's records (SQL) with knowledge-base retrieval.

The steps are code-controlled (not model-chosen), so cost and data access stay predictable:
1. run every matching SQL template for the user,
2. retrieve KB chunks using the question plus the facts found in step 1,
3. hand the merged context to the tier selector.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from ...core.schemas import Chunk, SQLResult, User
from ..step1_guardrails.guardrails import context_from_chunks
from .retrieval import Retriever
from .sql_tool import SQLTool


@dataclass
class AgentContext:
    context: str
    chunks: list[Chunk]
    sql_results: list[SQLResult]
    steps: list[str] = field(default_factory=list)

    @property
    def personal_text(self) -> str:
        return "\n".join(r.as_context() for r in self.sql_results)


class AgenticFlow:
    def __init__(self, sql_tool: SQLTool, retriever: Retriever, top_k: int = 5) -> None:
        self.sql_tool = sql_tool
        self.retriever = retriever
        self.top_k = top_k

    def run(self, question: str, user: User, category: str | None = None) -> AgentContext:
        steps: list[str] = []
        sql_results = self.sql_tool.answer(question, user.id) if user.id else []
        steps.append(f"sql:{','.join(r.intent for r in sql_results) or 'none'}")

        facts = " ".join(str(v) for r in sql_results for row in r.rows for v in row.values())
        search_query = f"{question} {facts}".strip()
        categories = [category] if category and category != "general" else None
        chunks = self.retriever.search(search_query, self.top_k, user.visibility_scopes, categories)
        if not chunks and categories:
            chunks = self.retriever.search(search_query, self.top_k, user.visibility_scopes)
        steps.append(f"rag:{len(chunks)}")

        personal = "\n".join(r.as_context() for r in sql_results)
        kb = context_from_chunks(chunks)
        context = "\n\n".join(p for p in (personal and f"USER RECORDS\n{personal}", kb) if p)
        return AgentContext(context, chunks, sql_results, steps)
