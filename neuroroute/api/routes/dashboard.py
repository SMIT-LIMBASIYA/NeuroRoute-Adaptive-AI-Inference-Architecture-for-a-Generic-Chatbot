"""Health, public UI config and the request_logs dashboard."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query

from ..deps import pipeline, require_admin

router = APIRouter(tags=["dashboard"])


@router.get("/health")
def health() -> dict:
    return {"status": "ok", "components": pipeline.components}


@router.get("/config")
def config() -> dict:
    """What the UI header shows: which backends and models are in use (no secrets)."""
    s = pipeline.settings
    return {
        "components": pipeline.components,
        "tiers": {t: {"name": m.name, "model_id": m.model_id, "provider": m.provider} for t, m in s.tier_models.items()},
        "thresholds": {"cache_t1": s.thresholds.cache_t1, "cache_t2": s.thresholds.cache_t2,
                       "confidence_accept": s.thresholds.confidence_accept,
                       "confidence_cache_write": s.thresholds.confidence_cache_write,
                       "max_escalations": s.thresholds.max_escalations},
        "retrieval": {"candidates": s.retrieval_candidates, "top_k": s.retrieval_top_k, "reranker": pipeline.reranker.name},
        "memory": {"turns": s.memory_turns, "prompt_turns": s.memory_prompt_turns},
        "parallel_steps": s.parallel_steps,
        "budget": pipeline.budget.status(),
        "load_shedding": s.load_shedding,
    }


@router.get("/dashboard", dependencies=[Depends(require_admin)])
def dashboard(days: int = Query(default=14, ge=1, le=365)) -> dict:
    data = pipeline.log_store.dashboard(days)
    data["budget"] = pipeline.budget.status()
    data["storage"] = pipeline.components.get("logs", "sqlite")  # where request_logs live
    return data


@router.get("/stats", dependencies=[Depends(require_admin)])
def stats() -> dict:
    return pipeline.log_store.summary()
