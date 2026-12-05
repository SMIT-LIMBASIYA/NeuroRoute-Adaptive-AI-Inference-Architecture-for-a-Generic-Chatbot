"""Admin routes: knowledge-base updates, cache control, load shedding, tuning, budget."""

from __future__ import annotations

from dataclasses import asdict

from fastapi import APIRouter, Depends, Query

from ...ops.spike import FAQ
from ...steps.step4_context.retrieval import Document
from ..deps import pipeline, require_admin, tuner
from ..schemas import DocumentIn, FAQIn

router = APIRouter(prefix="/admin", tags=["admin"], dependencies=[Depends(require_admin)])


@router.post("/documents")
def add_documents(docs: list[DocumentIn]) -> dict:
    cleared = pipeline.ingest_documents([Document(**d.model_dump()) for d in docs])
    return {"ingested": len(docs), "cache_entries_cleared": cleared}


@router.post("/cache/preload")
def preload(faqs: list[FAQIn]) -> dict:
    n = pipeline.preload_cache([FAQ(f.question, f.answer, f.category, tuple(f.sources)) for f in faqs])
    return {"preloaded": n}


@router.post("/cache/invalidate/{category}")
def invalidate(category: str) -> dict:
    return {"cleared": pipeline.cache.invalidate_category(category)}


@router.post("/load-shedding/{state}")
def load_shedding(state: bool) -> dict:
    pipeline.set_load_shedding(state)
    return {"load_shedding": pipeline.settings.load_shedding}


@router.post("/tune")
def tune() -> dict:
    return {"changes": [asdict(c) for c in tuner.run()]}


@router.post("/budget")
def set_budget(daily_usd: float = Query(..., ge=0), soft_ratio: float = Query(default=0.8, gt=0, le=1)) -> dict:
    """Change the daily cap at runtime (0 = no cap)."""
    pipeline.budget.daily_usd = daily_usd
    pipeline.budget.soft_ratio = soft_ratio
    return pipeline.budget.status()
