"""Health and the inbox: what the server is running, and the invoice files waiting to be processed."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Annotated

from fastapi import APIRouter, Depends
from fastapi.responses import FileResponse

from invoice_agents.api import provider_keys
from invoice_agents.api.deps import INVOICE_DIR, SUPPORTED, get_orchestrator, get_queue, inbox_file
from invoice_agents.api.jobs import RunQueue
from invoice_agents.core.config import SETTINGS
from invoice_agents.documents.parsers import STRUCTURED, heuristic_parse_text, parse_structured, read_text
from invoice_agents.llm import provider_of
from invoice_agents.orchestration.orchestrator import Orchestrator

router = APIRouter(prefix="/api")
Orch = Annotated[Orchestrator, Depends(get_orchestrator)]


@router.get("/health")
def health(o: Orch, queue: Annotated[RunQueue, Depends(get_queue)]):
    v, _, _ = o.directives.get()
    return {"ok": True, "llm": o.model_label, "llm_available": provider_keys.key_for(SETTINGS.xai_model) != "",
            "provider": provider_of(SETTINGS.xai_model), "graph_version": v, "queue": queue.status(),
            "policy": SETTINGS.policy.__dict__ | {"fx_to_usd": SETTINGS.policy.fx_to_usd}}


@router.get("/invoices")
def invoices(o: Orch):
    """Inbox rows: file metadata, a quick parser preview of the header fields, and the latest run for the file."""
    latest: dict[str, dict] = {}
    for r in o.runs.list(500):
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


@router.get("/invoices/{name}/raw")
def invoice_raw(name: str):
    """The original file, served inline so the browser can render PDFs natively."""
    p = inbox_file(name)
    media = {".pdf": "application/pdf", ".json": "application/json", ".csv": "text/csv", ".xml": "application/xml"}.get(p.suffix.lower(), "text/plain")
    return FileResponse(p, media_type=media, headers={"Content-Disposition": f'inline; filename="{p.name}"'})


@router.get("/invoices/{name}")
def invoice_text(name: str):
    p = inbox_file(name)
    return {"name": name, "text": read_text(p) if p.suffix == ".pdf" else p.read_text(errors="replace")}
