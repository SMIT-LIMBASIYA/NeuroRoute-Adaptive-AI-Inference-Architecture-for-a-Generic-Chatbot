"""Agentic flow for mixed questions: combine the user's records (SQL) with knowledge-base retrieval.

The steps are code-controlled (not model-chosen), so cost and data access stay predictable:
1. run the matching SQL templates for the user and, at the same time, retrieve KB candidates
   for the question (the two do not depend on each other),
2. if the records name things (an event, a ticket subject), fetch extra candidates for them,
3. rerank all candidates against the question plus those facts and hand the merged context on.
"""

from __future__ import annotations

from concurrent.futures import Executor
from dataclasses import dataclass, field

from ...core.schemas import Chunk, SQLResult, User
from ...core.trace import SKIP, Tracer
from ..step1_guardrails.guardrails import context_from_chunks
from .search import KnowledgeSearch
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
    def __init__(self, sql_tool: SQLTool, search: KnowledgeSearch) -> None:
        self.sql_tool = sql_tool
        self.search = search

    def _sql(self, question: str, user: User, tracer: Tracer) -> list[SQLResult]:
        with tracer.step("sql", "SQL tool (user records)") as s:
            results = self.sql_tool.answer(question, user.id) if user.id else []
            s.detail.update(intents=[r.intent for r in results], rows=sum(len(r.rows) for r in results))
            if not results:
                s.status = SKIP
        return results

    def run(self, question: str, user: User, category: str | None = None, tracer: Tracer | None = None,
            pool: Executor | None = None) -> AgentContext:
        tracer = tracer or Tracer()
        if pool is not None:
            tracer.parallel(["sql"], ["retrieval"])
            sql_future = pool.submit(self._sql, question, user, tracer)
            candidates = self.search.candidates_for(question, user, category, tracer=tracer)
            sql_results = sql_future.result()
        else:
            sql_results = self._sql(question, user, tracer)
            candidates = self.search.candidates_for(question, user, category, tracer=tracer)

        facts = " ".join(str(v) for r in sql_results for row in r.rows for v in row.values())
        if facts:
            extra = self.search.candidates_for(f"{question} {facts}", user, category, tracer=tracer,
                                               label="Retrieval for record facts", step="retrieval:facts")
            seen = {c.id for c in candidates}
            candidates += [c for c in extra if c.id not in seen]
        chunks = self.search.rerank(f"{question} {facts}".strip(), candidates, tracer)

        personal = "\n".join(r.as_context() for r in sql_results)
        kb = context_from_chunks(chunks)
        context = "\n\n".join(p for p in (personal and f"USER RECORDS\n{personal}", kb) if p)
        steps = [f"sql:{','.join(r.intent for r in sql_results) or 'none'}", f"rag:{len(chunks)}"]
        return AgentContext(context, chunks, sql_results, steps)
