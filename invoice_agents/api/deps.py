"""Shared API dependencies: the orchestrator, the run queue, request guards and inbox constants.

Routers receive these through FastAPI's `Depends`, so tests swap in their own with `app.dependency_overrides`.
"""
from __future__ import annotations

import tempfile
from pathlib import Path

from fastapi import HTTPException, Request

from invoice_agents.api.jobs import RunQueue
from invoice_agents.core.config import ROOT
from invoice_agents.orchestration.orchestrator import Orchestrator

INVOICE_DIR = ROOT / "data" / "invoices"
UPLOAD_DIR = Path(tempfile.gettempdir()) / "acme-ap-uploads"
SUPPORTED = {".txt", ".pdf", ".json", ".csv", ".xml", ".eml"}
MODELS = ["grok-4.20-0309-reasoning", "grok-4.7", "grok-4.20-0309-non-reasoning", "claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5"]
MAX_UPLOAD_BYTES = 10 * 1024 * 1024

_orchestrator: dict[str, Orchestrator] = {}
_queue = RunQueue(max_queued=50)


def get_orchestrator() -> Orchestrator:
    if "main" not in _orchestrator:
        _orchestrator["main"] = Orchestrator()
    return _orchestrator["main"]


def get_queue() -> RunQueue:
    return _queue


def local_only(request: Request) -> None:
    """Secrets and resets can only be changed from this machine (the API has no user auth; it's a local operator console)."""
    host = request.client.host if request.client else ""
    if host not in ("127.0.0.1", "::1", "localhost", "testclient"):
        raise HTTPException(403, "Settings can only be changed from the machine running the server.")


def inbox_file(name: str) -> Path:
    """Resolve a file name inside the inbox, refusing path traversal."""
    p = (INVOICE_DIR / name).resolve()
    if p.parent != INVOICE_DIR.resolve() or not p.exists():
        raise HTTPException(404, "unknown invoice")
    return p
