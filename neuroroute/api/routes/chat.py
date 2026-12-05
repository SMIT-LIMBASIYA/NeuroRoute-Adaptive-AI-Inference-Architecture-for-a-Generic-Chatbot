"""Chat, feedback and conversation-memory routes."""

from __future__ import annotations

from dataclasses import asdict

from fastapi import APIRouter, Depends, HTTPException

from ...core.schemas import ChatRequest, User
from ...steps.step2_memory import session_key
from ..deps import current_user, pipeline
from ..schemas import ChatIn, FeedbackIn

router = APIRouter(tags=["chat"])


@router.post("/chat")
def chat(body: ChatIn, user: User = Depends(current_user)) -> dict:
    try:
        resp = pipeline.handle(ChatRequest(body.query, user, body.session_id))
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"{type(exc).__name__}: {exc}") from exc
    data = asdict(resp)
    data["route"] = resp.route.value
    return data


@router.post("/feedback")
def feedback(body: FeedbackIn) -> dict:
    pipeline.log_store.set_feedback(body.request_id, body.rating)
    return {"ok": True}


@router.get("/chat/sessions/{session_id}")
def session_history(session_id: str, user: User = Depends(current_user)) -> dict:
    """The turns the pipeline remembers for this session (only the caller's own sessions)."""
    key = session_key(user.id, session_id)
    turns = pipeline.memory.history(key) if key else []
    return {"session_id": session_id, "turns": [asdict(t) for t in turns]}


@router.delete("/chat/sessions/{session_id}")
def clear_session(session_id: str, user: User = Depends(current_user)) -> dict:
    pipeline.clear_session(user.id, session_id)
    return {"cleared": True}
