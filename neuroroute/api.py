"""FastAPI service.  Run:  uvicorn neuroroute.api:app --reload

Authentication here is a placeholder: the user id and role come from ``X-User-Id`` / ``X-User-Role``
headers, which your API gateway or session middleware must set after verifying the login.
Never expose these headers directly to clients.
"""

from __future__ import annotations

import os
from dataclasses import asdict
from pathlib import Path

from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

from .core.schemas import ChatRequest, User
from .factory import build_from_env
from .ops.spike import FAQ
from .ops.tuning import AdaptiveTuner
from .steps.step3_context.retrieval import Document

app = FastAPI(title="NeuroRoute", version="0.1.0")
pipeline = build_from_env()
tuner = AdaptiveTuner(pipeline.settings, pipeline.log_store)
ADMIN_TOKEN = os.getenv("NEUROROUTE_ADMIN_TOKEN")
DEFAULT_USER_ID = os.getenv("NEUROROUTE_DEFAULT_USER_ID", "u1")
DEFAULT_USER_ROLE = os.getenv("NEUROROUTE_DEFAULT_USER_ROLE", "member")
FRONTEND_HTML = Path(__file__).with_name("frontend").joinpath("index.html")


class ChatIn(BaseModel):
    query: str = Field(..., min_length=1, max_length=4000)
    session_id: str | None = None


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


def current_user(x_user_id: str | None = Header(default=None),
                 x_user_role: str | None = Header(default=None)) -> User:
    if x_user_id == "anonymous":
        return User(None, "public", authenticated=False)
    user_id = x_user_id or DEFAULT_USER_ID
    role = x_user_role or DEFAULT_USER_ROLE
    return User(user_id, role, authenticated=True)


def require_admin(x_admin_token: str | None = Header(default=None)) -> None:
    if not ADMIN_TOKEN or x_admin_token != ADMIN_TOKEN:
        raise HTTPException(status_code=403, detail="admin token required")


@app.get("/", response_class=HTMLResponse)
def index() -> HTMLResponse:
    return HTMLResponse(FRONTEND_HTML.read_text(encoding="utf-8"))


@app.post("/chat")
def chat(body: ChatIn, user: User = Depends(current_user)) -> dict:
    try:
        resp = pipeline.handle(ChatRequest(body.query, user, body.session_id))
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"{type(exc).__name__}: {exc}") from exc
    data = asdict(resp)
    data["route"] = resp.route.value
    return data


@app.post("/feedback")
def feedback(body: FeedbackIn) -> dict:
    pipeline.log_store.set_feedback(body.request_id, body.rating)
    return {"ok": True}


@app.get("/stats", dependencies=[Depends(require_admin)])
def stats() -> dict:
    return pipeline.log_store.summary()


@app.post("/admin/documents", dependencies=[Depends(require_admin)])
def add_documents(docs: list[DocumentIn]) -> dict:
    cleared = pipeline.ingest_documents([Document(**d.model_dump()) for d in docs])
    return {"ingested": len(docs), "cache_entries_cleared": cleared}


@app.post("/admin/cache/preload", dependencies=[Depends(require_admin)])
def preload(faqs: list[FAQIn]) -> dict:
    n = pipeline.preload_cache([FAQ(f.question, f.answer, f.category, tuple(f.sources)) for f in faqs])
    return {"preloaded": n}


@app.post("/admin/cache/invalidate/{category}", dependencies=[Depends(require_admin)])
def invalidate(category: str) -> dict:
    return {"cleared": pipeline.cache.invalidate_category(category)}


@app.post("/admin/load-shedding/{state}", dependencies=[Depends(require_admin)])
def load_shedding(state: bool) -> dict:
    pipeline.set_load_shedding(state)
    return {"load_shedding": pipeline.settings.load_shedding}


@app.post("/admin/tune", dependencies=[Depends(require_admin)])
def tune() -> dict:
    return {"changes": [asdict(c) for c in tuner.run()]}


@app.get("/health")
def health() -> dict:
    return {"status": "ok"}
