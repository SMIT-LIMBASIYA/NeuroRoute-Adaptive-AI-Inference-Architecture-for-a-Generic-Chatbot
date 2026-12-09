"""FastAPI app: the chat UI at /, its static files at /static, and the JSON routes.

When the page is hosted on another site (for example Vercel) set NEUROROUTE_CORS_ORIGINS to that
site's address(es), comma-separated, so browsers there may call this API:
    NEUROROUTE_CORS_ORIGINS=https://app.yourdomain.com,https://neuroroute.vercel.app
and NEUROROUTE_SERVE_UI=0, so this server answers only the API and / says so instead of showing
a second copy of the page.
"""

from __future__ import annotations

import os
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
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


def serve_ui(value: str | None) -> bool:
    """NEUROROUTE_SERVE_UI: on unless set to 0 / false / no / off."""
    return (value or "1").strip().lower() not in ("0", "false", "no", "off")


def add_ui(target: FastAPI) -> None:
    """The web page at / and its files at /static (one server for page and API, as on a laptop)."""
    target.mount("/static", StaticFiles(directory=FRONTEND_DIR), name="static")

    @target.get("/", include_in_schema=False)
    def index() -> FileResponse:
        return FileResponse(FRONTEND_DIR / "index.html")


def add_api_root(target: FastAPI) -> None:
    """API only: / names the service, so a browser opening the API address sees what it is."""

    @target.get("/", include_in_schema=False)
    def root() -> JSONResponse:
        return JSONResponse({"service": "NeuroRoute API", "status": "ok",
                             "docs": "/docs", "config": "/config"})


app = FastAPI(title="NeuroRoute", version="0.2.0")
enable_cors(app, cors_origins(os.getenv("NEUROROUTE_CORS_ORIGINS")))
app.include_router(chat.router)
app.include_router(dashboard.router)
app.include_router(evaluation.router)
app.include_router(admin.router)
if serve_ui(os.getenv("NEUROROUTE_SERVE_UI")):
    add_ui(app)
else:
    add_api_root(app)
