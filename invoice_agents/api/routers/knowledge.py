"""Memory banks and the wiki, as humans see and edit them. Write rules are enforced by the stores, not here."""
from __future__ import annotations

from typing import Annotated, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from invoice_agents.api.deps import get_orchestrator
from invoice_agents.knowledge.memory import HUMAN, KINDS, MemoryPermissionError
from invoice_agents.knowledge.wiki import AGENT_WRITABLE, SECTIONS, slugify
from invoice_agents.orchestration.orchestrator import Orchestrator

router = APIRouter(prefix="/api")
Orch = Annotated[Orchestrator, Depends(get_orchestrator)]


class MemoryIn(BaseModel):
    kind: str
    payload: dict


class WikiIn(BaseModel):
    section: str
    title: str
    body: str
    note: str = ""
    slug: Optional[str] = None


# -- memory --------------------------------------------------------------------------------------------
@router.get("/memory/banks")
def banks(o: Orch):
    return o.memory.banks()


@router.get("/memory/{bank}")
def bank_items(bank: str, o: Orch, kind: str = "memory_units", q: str = "", limit: int = 100):
    if kind not in KINDS:
        raise HTTPException(400)
    return o.memory.query(banks=[bank], kind=kind, q=q, limit=limit)


@router.post("/memory/{bank}")
def bank_write(bank: str, body: MemoryIn, o: Orch):
    try:
        return {"id": o.memory.write(actor=HUMAN, bank_id=bank, kind=body.kind, payload=body.payload)}
    except (KeyError, ValueError) as exc:
        raise HTTPException(422, str(exc))
    except MemoryPermissionError as exc:
        raise HTTPException(403, str(exc))


@router.delete("/memory/{kind}/{mid}")
def bank_forget(kind: str, mid: str, o: Orch):
    if kind not in KINDS:
        raise HTTPException(400)
    if not o.memory.forget(actor=HUMAN, kind=kind, id=mid):
        raise HTTPException(404)
    return {"ok": True}


# -- wiki ----------------------------------------------------------------------------------------------
@router.get("/wiki")
def wiki_pages(o: Orch, section: Optional[str] = None):
    return {"sections": SECTIONS, "agent_writable": sorted(AGENT_WRITABLE), "pages": o.wiki.pages(section)}


@router.get("/wiki/search")
def wiki_search(q: str, o: Orch):
    return o.wiki.search(q, limit=20)


@router.get("/wiki/page/{slug:path}/revisions")
def wiki_revisions(slug: str, o: Orch):
    return o.wiki.revisions(slug)


@router.get("/wiki/page/{slug:path}/revisions/{rev}")
def wiki_revision(slug: str, rev: int, o: Orch):
    r = o.wiki.revision(slug, rev)
    if not r:
        raise HTTPException(404)
    return r


@router.get("/wiki/page/{slug:path}")
def wiki_page(slug: str, o: Orch):
    p = o.wiki.get(slug)
    if not p:
        raise HTTPException(404)
    return p


@router.put("/wiki/page")
def wiki_write(body: WikiIn, o: Orch):
    slug = "index" if body.section == "index" else (body.slug or f"{body.section}/{slugify(body.title)}")
    try:
        o.wiki.human_write(slug=slug, section=body.section, title=body.title, body=body.body, note=body.note)
    except ValueError as exc:
        raise HTTPException(422, str(exc))
    return o.wiki.get(slug)
