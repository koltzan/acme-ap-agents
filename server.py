"""HTTP API + web UI entry point.  Run:  uvicorn server:app --port 8000   (UI at http://localhost:8000)

The application lives in `invoice_agents/api/` (one router per resource); this file only exposes it to uvicorn.
"""
from invoice_agents.api.app import app

__all__ = ["app"]
