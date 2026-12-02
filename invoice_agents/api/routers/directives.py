"""The directive graph: read, validate, save (compare-and-swap) and browse versions. Unsafe graphs can't be saved."""
from __future__ import annotations

from typing import Annotated, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ValidationError

from invoice_agents.api.deps import MODELS, get_orchestrator
from invoice_agents.core.config import SETTINGS
from invoice_agents.orchestration.guards import check_workflow
from invoice_agents.orchestration.orchestrator import Orchestrator
from invoice_agents.orchestration.workflow import ROLES, SKILLS, TERMINALS, DirectiveGraph, VersionConflict, render_markdown

router = APIRouter(prefix="/api/directives")
Orch = Annotated[Orchestrator, Depends(get_orchestrator)]


class GraphIn(BaseModel):
    graph: dict
    expected_version: Optional[int] = None
    note: str = ""


def _payload(version: int, graph: DirectiveGraph, meta: Optional[dict] = None) -> dict:
    errors, warnings = check_workflow(graph)
    meta = meta or {}
    return {"version": version, "graph": graph.dump(), "rendered": render_markdown(graph, version), "errors": errors, "warnings": warnings,
            "note": meta.get("note"), "updated_by": meta.get("updated_by"), "updated_at": meta.get("updated_at"),
            "roles": ROLES, "skills": sorted(SKILLS), "terminals": TERMINALS, "models": MODELS, "default_model": SETTINGS.xai_model}


def _parse(graph: dict) -> DirectiveGraph:
    try:
        return DirectiveGraph.model_validate(graph)
    except ValidationError as exc:
        raise HTTPException(422, {"errors": [e["msg"] for e in exc.errors()]})


@router.get("")
def get_directives(o: Orch):
    v, g, meta = o.directives.get()
    return _payload(v, g, meta)


@router.post("/validate")
def validate_directives(body: GraphIn):
    g = _parse(body.graph)
    errors, warnings = check_workflow(g)
    return {"errors": errors, "warnings": warnings, "rendered": render_markdown(g, (body.expected_version or 0) + 1)}


@router.put("")
def put_directives(body: GraphIn, o: Orch):
    g = _parse(body.graph)
    errors, warnings = check_workflow(g)
    if errors:   # guardrail: an unsafe graph can't be saved
        raise HTTPException(422, {"errors": errors, "warnings": warnings})
    try:
        v = o.directives.update(g, expected_version=body.expected_version or 0, note=body.note or "edited in UI", updated_by="human")
    except VersionConflict as exc:
        raise HTTPException(409, {"current_version": exc.current})
    _, g2, meta = o.directives.get()
    return _payload(v, g2, meta)


@router.get("/versions")
def directive_versions(o: Orch):
    return [{k: r[k] for k in ("version", "note", "updated_by", "created_at")} for r in o.directives.history()]


@router.get("/versions/{v}")
def directive_version(v: int, o: Orch):
    g = o.directives.version(v)
    if not g:
        raise HTTPException(404)
    return _payload(v, g)
