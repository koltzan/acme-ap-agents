"""Runs: start one invoice, an upload or the whole inbox; list runs; stream a run's events live."""
from __future__ import annotations

import asyncio
import json
import uuid
from pathlib import Path
from typing import Annotated, Optional

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from invoice_agents.api.deps import INVOICE_DIR, MAX_UPLOAD_BYTES, SUPPORTED, UPLOAD_DIR, get_orchestrator, get_queue, inbox_file
from invoice_agents.api.jobs import RunQueue
from invoice_agents.infra.maintenance import reset_state
from invoice_agents.orchestration.orchestrator import Orchestrator

router = APIRouter(prefix="/api")
Orch = Annotated[Orchestrator, Depends(get_orchestrator)]
Queue = Annotated[RunQueue, Depends(get_queue)]


class RunRequest(BaseModel):
    file: str


class BatchRequest(BaseModel):
    # A replay of the inbox must start from a clean world (see infra.maintenance.reset_state).
    reset_ledger: bool = True


def _mark_queued(o: Orchestrator, run_id: str, name: str, batch_id: Optional[str] = None) -> None:
    """Make a submitted run visible (status 'queued') before the worker reaches it."""
    o.runs.start(run_id, source_file=name, llm_model=o.model_label, graph_version=0, batch_id=batch_id)


def _enqueue_one(o: Orchestrator, queue: RunQueue, path: Path) -> dict:
    run_id = uuid.uuid4().hex[:10]
    queue.submit(1, lambda: o.process(path, run_id=run_id))
    _mark_queued(o, run_id, path.name)
    return {"run_id": run_id}


@router.post("/runs")
def start_run(req: RunRequest, o: Orch, queue: Queue):
    return _enqueue_one(o, queue, inbox_file(req.file))


@router.post("/runs/upload")
async def upload_run(o: Orch, queue: Queue, file: UploadFile = File(...)):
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
    return _enqueue_one(o, queue, dest)


@router.post("/batch")
def start_batch(req: BatchRequest, o: Orch, queue: Queue):
    if queue.active_batch:
        raise HTTPException(409, f"Batch {queue.active_batch} is still running.")
    files = [p for p in sorted(INVOICE_DIR.iterdir()) if p.suffix.lower() in SUPPORTED]
    batch_id = uuid.uuid4().hex[:8]
    run_ids = [uuid.uuid4().hex[:10] for _ in files]

    def go():
        try:
            if req.reset_ledger:   # inside the worker, so it can't race a run that is still writing
                reset_state(o.repo.path, o.wiki, ledger=True, memory=True, agent_wiki=True)
            for p, rid in zip(files, run_ids):
                o.process(p, batch_id=batch_id, run_id=rid)
        finally:
            queue.active_batch = None
    queue.submit(len(files), go)
    queue.active_batch = batch_id
    for p, rid in zip(files, run_ids):
        _mark_queued(o, rid, p.name, batch_id)
    return {"batch_id": batch_id, "count": len(files)}


@router.get("/runs")
def list_runs(o: Orch, limit: int = 200):
    return o.runs.list(limit)


@router.get("/runs/{run_id}")
def get_run(run_id: str, o: Orch):
    r = o.runs.get(run_id)
    if not r:
        raise HTTPException(404)
    return r


@router.get("/runs/{run_id}/events")
def run_events(run_id: str, o: Orch, after: int = 0):
    return o.runs.events(run_id, after)


@router.get("/runs/{run_id}/stream")
async def stream(run_id: str, o: Orch):
    store = o.runs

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
