"""FastAPI app: the chat UI at /, its static files at /static, and the JSON routes.

When the page is hosted on another site (for example Vercel) set NEUROROUTE_CORS_ORIGINS to that
site's address(es), comma-separated, so browsers there may call this API:
    NEUROROUTE_CORS_ORIGINS=https://app.yourdomain.com,https://neuroroute.vercel.app
"""

from __future__ import annotations

import os
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from .routes import admin, chat, dashboard, evaluation

FRONTEND_DIR = Path(__file__).resolve().parents[1] / "frontend"

# The headers the page sends: JSON bodies, the demo user switcher and the admin token.
CORS_HEADERS = ["Content-Type", "X-User-Id", "X-User-Role", "X-Admin-Token"]


def cors_origins(value: str | None) -> list[str]:
    """Parse NEUROROUTE_CORS_ORIGINS: comma-separated origins, trailing slashes dropped."""
    return [o.strip().rstrip("/") for o in (value or "").split(",") if o.strip()]


def enable_cors(target: FastAPI, origins: list[str]) -> None:
    """Allow exactly these origins (no wildcard: the API takes an admin token header)."""
    if origins:
        target.add_middleware(CORSMiddleware, allow_origins=origins, allow_methods=["GET", "POST", "DELETE"],
                              allow_headers=CORS_HEADERS, max_age=600)


app = FastAPI(title="NeuroRoute", version="0.2.0")
enable_cors(app, cors_origins(os.getenv("NEUROROUTE_CORS_ORIGINS")))
app.include_router(chat.router)
app.include_router(dashboard.router)
app.include_router(evaluation.router)
app.include_router(admin.router)
app.mount("/static", StaticFiles(directory=FRONTEND_DIR), name="static")


@app.get("/", include_in_schema=False)
def index() -> FileResponse:
    return FileResponse(FRONTEND_DIR / "index.html")
