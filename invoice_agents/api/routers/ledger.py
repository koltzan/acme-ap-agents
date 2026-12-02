"""The ledger (system of record) and resetting state."""
from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from invoice_agents.api.deps import get_orchestrator, get_queue, local_only
from invoice_agents.api.jobs import RunQueue
from invoice_agents.infra.db import connect
from invoice_agents.infra.maintenance import reset_state
from invoice_agents.orchestration.orchestrator import Orchestrator

router = APIRouter(prefix="/api")
Orch = Annotated[Orchestrator, Depends(get_orchestrator)]


class ResetIn(BaseModel):
    ledger: bool = True
    memory: bool = False
    runs: bool = False
    wiki: bool = False


@router.get("/ledger")
def ledger(o: Orch):
    with connect(o.repo.path) as c:
        q = lambda sql: [dict(r) for r in c.execute(sql)]  # noqa: E731
        return {"invoices": q("SELECT * FROM processed_invoices ORDER BY id DESC"), "payments": q("SELECT * FROM payments ORDER BY id DESC"),
                "inventory": q("SELECT * FROM inventory"), "vendors": q("SELECT * FROM vendors")}


@router.post("/reset", dependencies=[Depends(local_only)])
def reset(body: ResetIn, o: Orch, queue: Annotated[RunQueue, Depends(get_queue)]):
    if queue.active_batch:
        raise HTTPException(409, "A batch is running; reset after it finishes.")
    reset_state(o.repo.path, o.wiki, ledger=body.ledger, memory=body.memory, runs=body.runs, agent_wiki=body.wiki)
    return {"ok": True}
