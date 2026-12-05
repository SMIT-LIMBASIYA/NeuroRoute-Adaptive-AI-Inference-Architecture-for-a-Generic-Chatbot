"""Chat, feedback and conversation-memory routes."""

from __future__ import annotations

import json
import queue
import threading
from dataclasses import asdict
from typing import Iterator

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse

from ...core.schemas import ChatRequest, ChatResponse, User
from ...steps.step2_memory import session_key
from ..deps import current_user, pipeline
from ..schemas import ChatIn, FeedbackIn

router = APIRouter(tags=["chat"])


def response_json(resp: ChatResponse) -> dict:
    data = asdict(resp)
    data["route"] = resp.route.value
    return data


@router.post("/chat")
def chat(body: ChatIn, user: User = Depends(current_user)) -> dict:
    try:
        resp = pipeline.handle(ChatRequest(body.query, user, body.session_id))
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"{type(exc).__name__}: {exc}") from exc
    return response_json(resp)


@router.post("/chat/stream")
def chat_stream(body: ChatIn, user: User = Depends(current_user)) -> StreamingResponse:
    """Same answer as /chat, sent as newline-delimited JSON so the UI can draw the flow live:
    ``{"type": "step_start" | "step_end", ...step}`` while the pipeline runs, then
    ``{"type": "result", "data": <same body as /chat>}`` or ``{"type": "error", "detail": ...}``."""
    events: queue.Queue = queue.Queue()
    request = ChatRequest(body.query, user, body.session_id)

    def run() -> None:
        try:
            events.put({"type": "result", "data": response_json(pipeline.handle(request, on_step=events.put))})
        except Exception as exc:
            events.put({"type": "error", "detail": f"{type(exc).__name__}: {exc}"})
        finally:
            events.put(None)

    threading.Thread(target=run, name="neuroroute-chat-stream", daemon=True).start()

    def lines() -> Iterator[str]:
        while (event := events.get()) is not None:
            yield json.dumps(event, default=str) + "\n"

    return StreamingResponse(lines(), media_type="application/x-ndjson",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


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
