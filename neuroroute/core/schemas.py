"""Plain data types shared by every component."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from enum import Enum


class Route(str, Enum):
    BLOCKED = "blocked"
    CACHE = "cache"
    SQL = "sql"
    RAG = "rag"
    AGENTIC = "agentic"


class Visibility(str, Enum):
    PUBLIC = "public"
    STAFF = "staff"


@dataclass
class User:
    id: str | None
    role: str = "public"  # "public" | "member" | "staff" | "admin"
    authenticated: bool = False

    @property
    def visibility_scopes(self) -> list[str]:
        if self.role in ("staff", "admin"):
            return [Visibility.PUBLIC.value, Visibility.STAFF.value]
        return [Visibility.PUBLIC.value]


@dataclass
class ChatRequest:
    query: str
    user: User
    session_id: str | None = None
    request_id: str = field(default_factory=lambda: uuid.uuid4().hex)


@dataclass
class GuardrailResult:
    passed: bool
    reason: str | None = None
    sanitized_text: str | None = None
    is_greeting: bool = False
    has_personal_info: bool = False
    allow_cache: bool = True
    decision_cost_usd: float = 0.0


@dataclass
class Decision:
    route: Route
    is_personal: bool
    complexity: float  # 0 (trivial) .. 1 (hard)
    risky: bool
    category: str
    reasons: list[str] = field(default_factory=list)
    used_router_llm: bool = False
    router_cost_usd: float = 0.0


@dataclass
class Chunk:
    id: str
    text: str
    score: float
    category: str = "general"
    visibility: str = Visibility.PUBLIC.value
    source: str | None = None
    rerank_score: float | None = None  # set by the reranker; ``score`` stays the vector similarity

    def summary(self) -> dict:
        return {"id": self.id, "source": self.source or self.id, "category": self.category,
                "score": round(self.score, 4),
                "rerank_score": None if self.rerank_score is None else round(self.rerank_score, 4)}


@dataclass
class SQLResult:
    intent: str
    rows: list[dict]
    direct_answer: str | None = None  # set when a template can answer without an LLM

    def as_context(self) -> str:
        if not self.rows:
            return f"[{self.intent}] no records found for this user."
        lines = [f"[{self.intent}]"]
        for row in self.rows:
            lines.append("- " + ", ".join(f"{k}: {v}" for k, v in row.items()))
        return "\n".join(lines)


@dataclass
class LLMResult:
    text: str
    model: str
    tier: str | None = None
    input_tokens: int = 0  # uncached input tokens
    cached_tokens: int = 0  # input tokens read from the prompt cache
    cache_write_tokens: int = 0
    output_tokens: int = 0
    reasoning_tokens: int = 0  # billed as output
    latency_ms: float = 0.0
    refused: bool = False
    cost_usd: float = 0.0


@dataclass
class ConfidenceReport:
    score: float
    retrieval: float
    groundedness: float
    coverage: float
    verifier: float | None = None
    hedged: bool = False
    verifier_cost_usd: float = 0.0  # returned per call (the scorer is shared between request threads)

    def as_dict(self) -> dict:
        return {"score": self.score, "retrieval": self.retrieval, "groundedness": self.groundedness,
                "coverage": self.coverage, "verifier": self.verifier, "hedged": self.hedged}


@dataclass
class ChatResponse:
    request_id: str
    answer: str
    route: Route
    category: str
    tier: str | None = None
    tier_path: list[str] = field(default_factory=list)
    confidence: float | None = None
    cache_hit: bool = False
    escalations: int = 0
    cost_usd: float = 0.0
    latency_ms: float = 0.0
    blocked: bool = False
    fallback: bool = False
    sources: list[str] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)
    # Follow-up handling (step 2): the question as the pipeline understood it.
    session_id: str | None = None
    standalone_query: str | None = None
    is_followup: bool = False
    # Final ranked chunks (after reranking), for the UI and retrieval metrics.
    retrieved: list[dict] = field(default_factory=list)
    # Why the answer was accepted: confidence components and output-guardrail result.
    validation: dict = field(default_factory=dict)
    budget_level: str = "off"
    # Per-step timeline (see core/trace.py).
    trace: list[dict] = field(default_factory=list)
    llm_calls: int = 0
