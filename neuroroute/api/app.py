"""FastAPI app: the chat UI at /, its static files at /static, and the JSON routes."""

from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from .routes import admin, chat, dashboard, evaluation

FRONTEND_DIR = Path(__file__).resolve().parents[1] / "frontend"

app = FastAPI(title="NeuroRoute", version="0.2.0")
app.include_router(chat.router)
app.include_router(dashboard.router)
app.include_router(evaluation.router)
app.include_router(admin.router)
app.mount("/static", StaticFiles(directory=FRONTEND_DIR), name="static")


@app.get("/", include_in_schema=False)
def index() -> FileResponse:
    return FileResponse(FRONTEND_DIR / "index.html")
