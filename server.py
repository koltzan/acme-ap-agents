"""HTTP API + static frontend.  Run:  .venv/bin/uvicorn server:app --port 8000   (UI at http://localhost:8000)"""
from __future__ import annotations

import asyncio
import json
import tempfile
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ValidationError

from invoice_agents.config import ROOT, SETTINGS, update_env_file
from invoice_agents.db import connect, init_db
from invoice_agents.guards import check_workflow
from invoice_agents.llm import provider_of
from invoice_agents.logging_utils import configure_logging
from invoice_agents.memory import HUMAN, KINDS, MemoryPermissionError
from invoice_agents.pipeline import Orchestrator
from invoice_agents.wiki import AGENT_WRITABLE, SECTIONS, slugify
from invoice_agents.workflow import ROLES, SKILLS, TERMINALS, DirectiveGraph, VersionConflict, render_markdown

configure_logging(SETTINGS.log_dir)
init_db(SETTINGS.db_path)
INVOICE_DIR = ROOT / "data" / "invoices"
UPLOAD_DIR = Path(tempfile.gettempdir()) / "acme-ap-uploads"
SUPPORTED = {".txt", ".pdf", ".json", ".csv", ".xml", ".eml"}
MODELS = ["grok-4.20-0309-reasoning", "grok-4.7", "grok-4.20-0309-non-reasoning", "claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5"]

# Runs are executed by ONE background worker fed by a bounded queue. One worker on purpose: the ledger and duplicate
# detection need a single writer (SQLite, and "never pay twice"). The queue bound gives back-pressure (HTTP 429) instead
# of unbounded threads. Scaling out = a durable job table/queue + per-vendor partitioning, not more threads here.
MAX_QUEUED_RUNS = 50
MAX_UPLOAD_BYTES = 10 * 1024 * 1024
_worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="baton-worker")
_queue_lock = threading.Lock()
_queued = 0
_active_batch: Optional[str] = None


@asynccontextmanager
async def lifespan(_: FastAPI):
    # Runs in flight when the server last stopped can't resume: close them so the log doesn't show them running forever.
    store = orch().runs   # creates the runs table on a fresh database
    with connect(store.path) as c:
        c.execute("UPDATE runs SET status='error', decision='error' WHERE status IN ('running', 'queued')")
    yield
    _worker.shutdown(wait=False, cancel_futures=True)


app = FastAPI(title="Acme AP agents", lifespan=lifespan)
_orch: dict[str, Orchestrator] = {}


def orch() -> Orchestrator:
    if "main" not in _orch:
        _orch["main"] = Orchestrator()
    return _orch["main"]


def _enqueue(n: int, fn) -> None:
    """Submit work to the single run worker, refusing (429) when the queue is full."""
    global _queued
    with _queue_lock:
        if _queued + n > MAX_QUEUED_RUNS:
            raise HTTPException(429, f"Run queue is full ({_queued} waiting). Try again shortly.", headers={"Retry-After": "30"})
        _queued += n

    def job():
        global _queued
        try:
            fn()
        finally:
            with _queue_lock:
                _queued -= n
    _worker.submit(job)


def _local_only(request: Request) -> None:
    """Secrets can only be changed from this machine (the API has no user auth; it's a local operator console)."""
    host = request.client.host if request.client else ""
    if host not in ("127.0.0.1", "::1", "localhost", "testclient"):
        raise HTTPException(403, "Settings can only be changed from the machine running the server.")


# -- status ------------------------------------------------------------------------------------------
@app.get("/api/health")
def health():
    o = orch()
    queue = {"queued": _queued, "active_batch": _active_batch, "max_queued": MAX_QUEUED_RUNS}
    v, _, _ = o.directives.get()
    return {"ok": True, "llm": o.model_label, "llm_available": _key_for(SETTINGS.xai_model) != "", "provider": provider_of(SETTINGS.xai_model), "graph_version": v, "queue": queue,
            "policy": SETTINGS.policy.__dict__ | {"fx_to_usd": SETTINGS.policy.fx_to_usd}}


@app.get("/api/invoices")
def invoices():
    """Inbox rows: file metadata, a quick parser preview of the header fields, and the latest run for the file."""
    from datetime import datetime, timezone

    from invoice_agents.parsers import STRUCTURED, heuristic_parse_text, parse_structured, read_text
    latest: dict[str, dict] = {}
    for r in orch().runs.list(500):
        latest.setdefault(r["source_file"], r)
    rows = []
    for p in sorted(INVOICE_DIR.iterdir()):
        if p.suffix.lower() not in SUPPORTED:
            continue
        try:
            inv = parse_structured(p) if p.suffix.lower() in STRUCTURED else heuristic_parse_text(read_text(p))
            head = {"invoice_number": inv.invoice_number, "vendor": inv.vendor, "invoice_date": str(inv.invoice_date) if inv.invoice_date else None,
                    "total": inv.total, "currency": inv.currency}
        except Exception:
            head = {}
        last = latest.get(p.name)
        rows.append({"name": p.name, "ext": p.suffix.lstrip("."), "bytes": p.stat().st_size,
                     "received_at": datetime.fromtimestamp(p.stat().st_mtime, timezone.utc).isoformat(timespec="seconds"), **head,
                     "last_run": {k: last[k] for k in ("run_id", "status", "decision", "started_at")} if last else None})
    return rows


@app.get("/api/invoices/{name}/raw")
def invoice_raw(name: str):
    """The original file, served inline so the browser can render PDFs natively."""
    p = (INVOICE_DIR / name).resolve()
    if p.parent != INVOICE_DIR.resolve() or not p.exists():
        raise HTTPException(404)
    media = {".pdf": "application/pdf", ".json": "application/json", ".csv": "text/csv", ".xml": "application/xml"}.get(p.suffix.lower(), "text/plain")
    return FileResponse(p, media_type=media, headers={"Content-Disposition": f'inline; filename="{p.name}"'})


@app.get("/api/invoices/{name}")
def invoice_text(name: str):
    p = (INVOICE_DIR / name).resolve()
    if p.parent != INVOICE_DIR.resolve() or not p.exists():
        raise HTTPException(404)
    if p.suffix == ".pdf":
        from invoice_agents.parsers import read_text
        return {"name": name, "text": read_text(p)}
    return {"name": name, "text": p.read_text(errors="replace")}


# -- settings ----------------------------------------------------------------------------------------
def _key_hint(key: str) -> Optional[str]:
    return f"{key[:4]}…{key[-4:]}" if key and len(key) > 10 else ("set" if key else None)


def _key_for(model: str) -> str:
    return SETTINGS.anthropic_api_key if provider_of(model) == "anthropic" else SETTINGS.xai_api_key


def _check_key(key: str, provider: str = "xai") -> list[str]:
    """Ask the provider which models this key can use. Raises HTTPException with a readable reason on failure."""
    if provider == "anthropic":
        import anthropic
        try:
            models = anthropic.Anthropic(api_key=key, base_url=SETTINGS.anthropic_base_url, timeout=15.0, max_retries=0).models.list()
            return sorted(m.id for m in models)
        except (anthropic.AuthenticationError, anthropic.PermissionDeniedError):
            raise HTTPException(400, "Anthropic rejected this key.")
        except anthropic.APIConnectionError:
            raise HTTPException(502, "Couldn't reach api.anthropic.com to verify the key.")
    from openai import APIConnectionError, AuthenticationError, OpenAI, PermissionDeniedError
    try:
        models = OpenAI(api_key=key, base_url=SETTINGS.xai_base_url, timeout=15.0, max_retries=0).models.list().data
    except (AuthenticationError, PermissionDeniedError):
        raise HTTPException(400, "xAI rejected this key.")
    except APIConnectionError:
        raise HTTPException(502, "Couldn't reach api.x.ai to verify the key.")
    return sorted(m.id for m in models if m.id.startswith("grok") and "imagine" not in m.id)


@app.get("/api/settings")
def get_settings():
    return {"xai_key_set": bool(SETTINGS.xai_api_key), "xai_key_hint": _key_hint(SETTINGS.xai_api_key),
            "anthropic_key_set": bool(SETTINGS.anthropic_api_key), "anthropic_key_hint": _key_hint(SETTINGS.anthropic_api_key),
            "model": SETTINGS.xai_model, "provider": provider_of(SETTINGS.xai_model), "models": MODELS}


class SettingsIn(BaseModel):
    xai_api_key: Optional[str] = None         # None = leave unchanged, "" = remove
    anthropic_api_key: Optional[str] = None
    model: Optional[str] = None
    provider: Optional[str] = None            # for /test: which key to check


@app.post("/api/settings/test")
def test_settings(body: SettingsIn):
    provider = body.provider or ("anthropic" if body.anthropic_api_key else "xai")
    saved = SETTINGS.anthropic_api_key if provider == "anthropic" else SETTINGS.xai_api_key
    key = ((body.anthropic_api_key if provider == "anthropic" else body.xai_api_key) or "").strip() or saved
    if not key:
        raise HTTPException(400, "No key to test.")
    return {"ok": True, "provider": provider, "models": _check_key(key, provider)}


@app.put("/api/settings")
def put_settings(body: SettingsIn, request: Request):
    """Saves to .env (gitignored, 0600) and applies immediately: the next agent turn uses the new key/model."""
    _local_only(request)
    env: dict[str, str] = {}
    if body.xai_api_key is not None:
        key = body.xai_api_key.strip()
        if key:
            if not key.startswith("xai-"):
                raise HTTPException(422, "xAI keys start with 'xai-'.")
            _check_key(key)
        SETTINGS.xai_api_key = key
        env["XAI_API_KEY"] = key
    if body.anthropic_api_key is not None:
        key = body.anthropic_api_key.strip()
        if key:
            if key.startswith("sk-ant-oat"):
                raise HTTPException(422, "That's a Claude Code / claude.ai OAuth token. Apps can't use subscription logins; create an API key at console.anthropic.com.")
            if not key.startswith("sk-ant-api"):
                raise HTTPException(422, "Anthropic API keys start with 'sk-ant-api'.")
            _check_key(key, "anthropic")
        SETTINGS.anthropic_api_key = key
        env["ANTHROPIC_API_KEY"] = key
    if body.model:
        if body.model not in MODELS:
            raise HTTPException(422, f"Model must be one of {MODELS}.")
        SETTINGS.xai_model = body.model
        env["XAI_MODEL"] = body.model
    if env:
        update_env_file(env)
        for o in _orch.values():
            o.reset_llms()
    return get_settings()


# -- runs --------------------------------------------------------------------------------------------
class RunRequest(BaseModel):
    file: str


@app.post("/api/runs")
def start_run(req: RunRequest):
    p = (INVOICE_DIR / req.file).resolve()
    if p.parent != INVOICE_DIR.resolve() or not p.exists():
        raise HTTPException(404, "unknown invoice")
    run_id = uuid.uuid4().hex[:10]
    _enqueue(1, lambda: orch().process(p, run_id=run_id))
    _mark_queued(run_id, p.name)
    return {"run_id": run_id}


def _mark_queued(run_id: str, name: str, batch_id: Optional[str] = None) -> None:
    """Make a submitted run visible (status 'queued') before the worker reaches it."""
    o = orch()
    o.runs.start(run_id, source_file=name, llm_model=o.model_label, graph_version=0, batch_id=batch_id)


@app.post("/api/runs/upload")
async def upload_run(file: UploadFile = File(...)):
    if Path(file.filename or "").suffix.lower() not in SUPPORTED:
        raise HTTPException(415, f"supported: {sorted(SUPPORTED)}")
    UPLOAD_DIR.mkdir(exist_ok=True)
    dest = UPLOAD_DIR / f"{uuid.uuid4().hex[:6]}_{Path(file.filename).name}"
    size = 0
    with dest.open("wb") as f:   # stream to disk with a hard size cap
        while chunk := await file.read(1 << 20):
            size += len(chunk)
            if size > MAX_UPLOAD_BYTES:
                f.close()
                dest.unlink(missing_ok=True)
                raise HTTPException(413, f"File too large (max {MAX_UPLOAD_BYTES // (1024 * 1024)} MB).")
            f.write(chunk)
    run_id = uuid.uuid4().hex[:10]
    _enqueue(1, lambda: orch().process(dest, run_id=run_id))
    _mark_queued(run_id, dest.name)
    return {"run_id": run_id}


class BatchRequest(BaseModel):
    # A replay of the inbox must start from a clean world: if the ledger is reset but memory/wiki still remember the
    # previous replay, agents "recall" payments the system of record says never happened.
    reset_ledger: bool = True


@app.post("/api/batch")
def start_batch(req: BatchRequest):
    global _active_batch
    if _active_batch:
        raise HTTPException(409, f"Batch {_active_batch} is still running.")
    files = [p for p in sorted(INVOICE_DIR.iterdir()) if p.suffix.lower() in SUPPORTED]
    batch_id = uuid.uuid4().hex[:8]
    run_ids = [uuid.uuid4().hex[:10] for _ in files]

    def go():
        global _active_batch
        try:
            if req.reset_ledger:   # inside the worker, so it can't race a run that is still writing
                _reset(ledger=True, memory=True, wiki=True)
            o = orch()
            for p, rid in zip(files, run_ids):
                o.process(p, batch_id=batch_id, run_id=rid)
        finally:
            _active_batch = None
    _enqueue(len(files), go)
    _active_batch = batch_id
    for p, rid in zip(files, run_ids):
        _mark_queued(rid, p.name, batch_id)
    return {"batch_id": batch_id, "count": len(files)}


@app.get("/api/runs")
def list_runs(limit: int = 200):
    return orch().runs.list(limit)


@app.get("/api/runs/{run_id}")
def get_run(run_id: str):
    r = orch().runs.get(run_id)
    if not r:
        raise HTTPException(404)
    return r


@app.get("/api/runs/{run_id}/events")
def run_events(run_id: str, after: int = 0):
    return orch().runs.events(run_id, after)


@app.get("/api/runs/{run_id}/stream")
async def stream(run_id: str):
    store = orch().runs

    async def gen():
        last, idle = 0, 0
        while True:
            evs = await asyncio.to_thread(store.events, run_id, last)   # keep blocking DB reads off the event loop
            for ev in evs:
                last = ev["seq"]
                yield f"data: {json.dumps(ev, default=str)}\n\n"
                if ev["type"] == "run_finished":
                    return
            idle = 0 if evs else idle + 1
            if idle > 1200:   # ~10 min with no events
                return
            await asyncio.sleep(0.4)
    return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})


# -- directive graph -------------------------------------------------------------------------------
def _graph_payload(version: int, graph: DirectiveGraph, meta: Optional[dict] = None) -> dict:
    errors, warnings = check_workflow(graph)
    return {"version": version, "graph": graph.dump(), "rendered": render_markdown(graph, version), "errors": errors, "warnings": warnings,
            "note": (meta or {}).get("note"), "updated_by": (meta or {}).get("updated_by"), "updated_at": (meta or {}).get("updated_at"),
            "roles": ROLES, "skills": sorted(SKILLS), "terminals": TERMINALS, "models": MODELS, "default_model": SETTINGS.xai_model}


@app.get("/api/directives")
def get_directives():
    v, g, meta = orch().directives.get()
    return _graph_payload(v, g, meta)


class GraphIn(BaseModel):
    graph: dict
    expected_version: Optional[int] = None
    note: str = ""


def _parse(graph: dict) -> DirectiveGraph:
    try:
        return DirectiveGraph.model_validate(graph)
    except ValidationError as exc:
        raise HTTPException(422, {"errors": [e["msg"] for e in exc.errors()]})


@app.post("/api/directives/validate")
def validate_directives(body: GraphIn):
    g = _parse(body.graph)
    errors, warnings = check_workflow(g)
    return {"errors": errors, "warnings": warnings, "rendered": render_markdown(g, (body.expected_version or 0) + 1)}


@app.put("/api/directives")
def put_directives(body: GraphIn):
    g = _parse(body.graph)
    errors, warnings = check_workflow(g)
    if errors:   # guardrail: an unsafe graph can't be saved
        raise HTTPException(422, {"errors": errors, "warnings": warnings})
    try:
        v = orch().directives.update(g, expected_version=body.expected_version or 0, note=body.note or "edited in UI", updated_by="human")
    except VersionConflict as exc:
        raise HTTPException(409, {"current_version": exc.current})
    _, g2, meta = orch().directives.get()
    return _graph_payload(v, g2, meta)


@app.get("/api/directives/versions")
def directive_versions():
    return [{k: r[k] for k in ("version", "note", "updated_by", "created_at")} for r in orch().directives.history()]


@app.get("/api/directives/versions/{v}")
def directive_version(v: int):
    g = orch().directives.version(v)
    if not g:
        raise HTTPException(404)
    return _graph_payload(v, g)


# -- memory ------------------------------------------------------------------------------------------
@app.get("/api/memory/banks")
def banks():
    return orch().memory.banks()


@app.get("/api/memory/{bank}")
def bank_items(bank: str, kind: str = "memory_units", q: str = "", limit: int = 100):
    if kind not in KINDS:
        raise HTTPException(400)
    return orch().memory.query(banks=[bank], kind=kind, q=q, limit=limit)


class MemoryIn(BaseModel):
    kind: str
    payload: dict


@app.post("/api/memory/{bank}")
def bank_write(bank: str, body: MemoryIn):
    try:
        return {"id": orch().memory.write(actor=HUMAN, bank_id=bank, kind=body.kind, payload=body.payload)}
    except (KeyError, ValueError) as exc:
        raise HTTPException(422, str(exc))
    except MemoryPermissionError as exc:
        raise HTTPException(403, str(exc))


@app.delete("/api/memory/{kind}/{mid}")
def bank_forget(kind: str, mid: str):
    if kind not in KINDS:
        raise HTTPException(400)
    if not orch().memory.forget(actor=HUMAN, kind=kind, id=mid):
        raise HTTPException(404)
    return {"ok": True}


# -- wiki --------------------------------------------------------------------------------------------
@app.get("/api/wiki")
def wiki_pages(section: Optional[str] = None):
    return {"sections": SECTIONS, "agent_writable": sorted(AGENT_WRITABLE), "pages": orch().wiki.pages(section)}


@app.get("/api/wiki/search")
def wiki_search(q: str):
    return orch().wiki.search(q, limit=20)


@app.get("/api/wiki/page/{slug:path}/revisions")
def wiki_revisions(slug: str):
    return orch().wiki.revisions(slug)


@app.get("/api/wiki/page/{slug:path}/revisions/{rev}")
def wiki_revision(slug: str, rev: int):
    r = orch().wiki.revision(slug, rev)
    if not r:
        raise HTTPException(404)
    return r


@app.get("/api/wiki/page/{slug:path}")
def wiki_page(slug: str):
    p = orch().wiki.get(slug)
    if not p:
        raise HTTPException(404)
    return p


class WikiIn(BaseModel):
    section: str
    title: str
    body: str
    note: str = ""
    slug: Optional[str] = None


@app.put("/api/wiki/page")
def wiki_write(body: WikiIn):
    slug = "index" if body.section == "index" else (body.slug or f"{body.section}/{slugify(body.title)}")
    try:
        orch().wiki.human_write(slug=slug, section=body.section, title=body.title, body=body.body, note=body.note)
    except ValueError as exc:
        raise HTTPException(422, str(exc))
    return orch().wiki.get(slug)


# -- ledger ------------------------------------------------------------------------------------------
@app.get("/api/ledger")
def ledger():
    with connect(SETTINGS.db_path) as c:
        q = lambda sql: [dict(r) for r in c.execute(sql)]  # noqa: E731
        return {"invoices": q("SELECT * FROM processed_invoices ORDER BY id DESC"), "payments": q("SELECT * FROM payments ORDER BY id DESC"),
                "inventory": q("SELECT * FROM inventory"), "vendors": q("SELECT * FROM vendors")}


class ResetIn(BaseModel):
    ledger: bool = True
    memory: bool = False
    runs: bool = False
    wiki: bool = False


def _reset(ledger=True, memory=False, runs=False, wiki=False):
    """ledger: processed invoices, payments AND payment claims. memory: learned facts/entities (firm directives and
    mental models stay). wiki: agent-written vendors/precedents pages (human playbooks/concepts stay)."""
    with connect(SETTINGS.db_path) as c:
        if ledger:
            for t in ("processed_invoices", "payments", "payment_claims"):
                c.execute(f"DELETE FROM {t}")
        if memory:
            for t in ("memory_units", "memory_fts", "memory_entities"):
                c.execute(f"DELETE FROM {t}")
        if runs:
            c.execute("DELETE FROM runs")
            c.execute("DELETE FROM run_events")
    if wiki:
        orch().wiki.reset_agent_content()


@app.post("/api/reset")
def reset(body: ResetIn, request: Request):
    _local_only(request)
    if _active_batch:
        raise HTTPException(409, "A batch is running; reset after it finishes.")
    _reset(body.ledger, body.memory, body.runs, body.wiki)
    return {"ok": True}


# -- frontend ----------------------------------------------------------------------------------------
DIST = ROOT / "frontend" / "dist"
if DIST.exists():
    app.mount("/assets", StaticFiles(directory=DIST / "assets"), name="assets")

    @app.get("/{path:path}")
    def spa(path: str):
        f = DIST / path
        return FileResponse(f if path and f.is_file() else DIST / "index.html")
