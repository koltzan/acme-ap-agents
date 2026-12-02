"""The FastAPI application: wires the routers, the run worker's lifecycle and the built React UI."""
from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from invoice_agents.api.deps import get_orchestrator, get_queue
from invoice_agents.api.routers import directives, knowledge, ledger, runs, settings, status
from invoice_agents.core.config import ROOT, SETTINGS
from invoice_agents.core.observability import configure_logging
from invoice_agents.infra.db import connect, init_db

DIST = ROOT / "frontend" / "dist"


@asynccontextmanager
async def lifespan(_: FastAPI):
    # Runs in flight when the server last stopped can't resume: close them so the log doesn't show them running forever.
    store = get_orchestrator().runs   # creates the runs table on a fresh database
    with connect(store.path) as c:
        c.execute("UPDATE runs SET status='error', decision='error' WHERE status IN ('running', 'queued')")
    yield
    get_queue().shutdown()


def create_app() -> FastAPI:
    configure_logging(SETTINGS.log_dir)
    init_db(SETTINGS.db_path)
    app = FastAPI(title="Acme AP agents", lifespan=lifespan)
    for r in (status, settings, runs, directives, knowledge, ledger):
        app.include_router(r.router)
    if DIST.exists():
        app.mount("/assets", StaticFiles(directory=DIST / "assets"), name="assets")

        @app.get("/{path:path}")
        def spa(path: str):
            return FileResponse(ui_file(path))
    return app


def ui_file(path: str):
    """A file from the built UI, or index.html for client-side routes. Never a file outside frontend/dist:
    a raw request for /../../.env must not reach the API keys or the database."""
    root = DIST.resolve()
    f = (root / path).resolve()
    return f if path and f.is_relative_to(root) and f.is_file() else root / "index.html"


app = create_app()
