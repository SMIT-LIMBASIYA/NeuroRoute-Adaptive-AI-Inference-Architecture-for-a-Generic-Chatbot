"""Shared state and request dependencies for the API routes.

Authentication here is a placeholder: the user id and role come from ``X-User-Id`` / ``X-User-Role``
headers, which your API gateway or session middleware must set after verifying the login.
Never expose these headers directly to clients.
"""

from __future__ import annotations

import os

from fastapi import Header, HTTPException

from ..core.schemas import User
from ..factory import build_from_env
from ..ops.tuning import AdaptiveTuner

pipeline = build_from_env()
tuner = AdaptiveTuner(pipeline.settings, pipeline.log_store)

ADMIN_TOKEN = os.getenv("NEUROROUTE_ADMIN_TOKEN")
DEFAULT_USER_ID = os.getenv("NEUROROUTE_DEFAULT_USER_ID", "u1")
DEFAULT_USER_ROLE = os.getenv("NEUROROUTE_DEFAULT_USER_ROLE", "member")


def current_user(x_user_id: str | None = Header(default=None),
                 x_user_role: str | None = Header(default=None)) -> User:
    # Without the header the demo user is assumed; NEUROROUTE_DEFAULT_USER_ID= (empty) makes it anonymous.
    user_id = x_user_id or DEFAULT_USER_ID
    if not user_id or user_id == "anonymous":
        return User(None, "public", authenticated=False)
    return User(user_id, x_user_role or DEFAULT_USER_ROLE, authenticated=True)


def require_admin(x_admin_token: str | None = Header(default=None)) -> None:
    """Admin routes need NEUROROUTE_ADMIN_TOKEN. The offline demo (no token set) allows them,
    so the dashboard and evaluation tabs work out of the box on a laptop."""
    if ADMIN_TOKEN:
        if x_admin_token != ADMIN_TOKEN:
            raise HTTPException(status_code=403, detail="admin token required")
        return
    if pipeline.components.get("mode") != "offline":
        raise HTTPException(status_code=403, detail="set NEUROROUTE_ADMIN_TOKEN to use admin routes")
