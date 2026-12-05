"""Request bodies for the API."""

from __future__ import annotations

from pydantic import BaseModel, Field


class ChatIn(BaseModel):
    query: str = Field(..., min_length=1, max_length=4000)
    session_id: str | None = Field(default=None, max_length=100)


class FeedbackIn(BaseModel):
    request_id: str
    rating: int = Field(..., ge=-1, le=1)


class DocumentIn(BaseModel):
    id: str
    text: str
    category: str = "general"
    visibility: str = "public"
    source: str | None = None


class FAQIn(BaseModel):
    question: str
    answer: str
    category: str
    sources: list[str] = []


class EvalRunIn(BaseModel):
    dataset: str = "golden_set"
    llm: str = Field(default="mock", pattern="^(mock|openrouter|live)$")
    kb: str | None = Field(default=None, pattern="^(sample|full)$")
    judge_model: str | None = None
    limit: int = Field(default=0, ge=0, le=1000)
    baselines: bool = True
