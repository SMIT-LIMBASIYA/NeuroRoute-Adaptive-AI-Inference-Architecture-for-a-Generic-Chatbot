"""HTTP API.  Run:  uvicorn neuroroute.api:app --reload

deps.py (pipeline + auth), schemas.py (request bodies), app.py (FastAPI app + UI),
routes/chat.py, routes/dashboard.py, routes/evaluation.py, routes/admin.py.
"""

from .app import app

__all__ = ["app"]
