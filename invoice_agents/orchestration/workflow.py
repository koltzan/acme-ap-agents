"""The directive graph.

Nodes are agents, each carrying a standing `instruction` (its directive). Edges are the hand-offs the
baton may travel: `flow` edges move work forward and must form a DAG (checked with Kahn's algorithm); `loopback` edges are rework paths (validator -> intake "re-extract", audit -> VP
"objection") and are exempt from the cycle check but budgeted with `max_uses`.

The graph is versioned with compare-and-swap (`expected_version`) and a full history, so edits are
auditable and restorable. It is *data the business can edit*. The guardrails in `guards.py` are not.
"""
from __future__ import annotations

import json
from collections import defaultdict, deque
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, model_validator

from invoice_agents.core.config import SETTINGS
from invoice_agents.infra.db import connect

ROLES = {
    "intake": "Extracts structured invoice data from any document format.",
    "validator": "Runs inventory, arithmetic, vendor, duplicate and fraud controls; investigates with tools; answers questions.",
    "approver": "VP-level decision maker: approve / reject / escalate with written reasoning.",
    "auditor": "Internal-audit critic: challenges the approver's decision before money moves.",
    "treasury": "System payment executor: pays through the bank API only when the payment gate passes, or records the rejection / hold.",
}
TERMINALS = {"done": "Case closed", "human": "Human review queue"}
SKILLS = {"lookup_inventory_item", "get_vendor_master", "get_vendor_history", "recall_memory", "wiki_search", "wiki_read"}


class AgentNode(BaseModel):
    id: str = Field(pattern=r"^[a-z][a-z0-9-]{0,63}$")
    role: str
    title: str = Field(max_length=120)
    instruction: str = Field(max_length=2400, description="Standing directive injected into this agent's prompt")
    skills: list[str] = Field(default_factory=list, max_length=10)
    model: Optional[str] = None
    memory: bool = True
    wiki: bool = Field(default=True, description="Read relevant wiki pages each turn; may append to vendors/precedents")
    max_turns: int = Field(default=3, ge=1, le=10)


class Edge(BaseModel):
    model_config = ConfigDict(populate_by_name=True)
    source: str = Field(alias="from")
    target: str = Field(alias="to")
    label: str = Field(description="Intent carried with the baton, e.g. 'validated', 'objection'")
    kind: Literal["flow", "loopback"] = "flow"
    description: str = ""
    max_uses: int = Field(default=1, ge=1, le=10)
    enabled: bool = True


class DirectiveGraph(BaseModel):
    meta: dict = Field(default_factory=lambda: {"title": "Acme AP invoice workflow", "description": ""})
    entry: str
    max_hops: int = Field(default=14, ge=4, le=40)
    nodes: list[AgentNode] = Field(min_length=1, max_length=40)
    edges: list[Edge] = Field(max_length=120)

    @model_validator(mode="after")
    def _shape(self):
        problems = structural_problems(self)
        if problems:
            raise ValueError("; ".join(problems))
        return self

    def node(self, node_id: str) -> AgentNode:
        return next(n for n in self.nodes if n.id == node_id)

    def by_role(self, role: str) -> list[AgentNode]:
        return [n for n in self.nodes if n.role == role]

    def out_edges(self, node_id: str) -> list[Edge]:
        return [e for e in self.edges if e.source == node_id and e.enabled]

    def edge(self, source: str, target: str, label: Optional[str] = None) -> Optional[Edge]:
        return next((e for e in self.out_edges(source) if e.target == target and (label is None or e.label == label)), None)

    def dump(self) -> dict:
        return self.model_dump(by_alias=True)


def structural_problems(g: DirectiveGraph) -> list[str]:
    """Report every structural problem at once."""
    out = []
    ids = [n.id for n in g.nodes]
    if len(ids) != len(set(ids)):
        out.append("node ids must be unique")
    if g.entry not in ids:
        out.append(f"entry '{g.entry}' is not a node")
    for n in g.nodes:
        if n.role not in ROLES:
            out.append(f"node '{n.id}' has unknown role '{n.role}'")
        bad = set(n.skills) - SKILLS
        if bad:
            out.append(f"node '{n.id}' lists unknown skills {sorted(bad)}")
    known, seen = set(ids) | set(TERMINALS), set()
    for e in g.edges:
        if e.source not in ids or e.target not in known:
            out.append(f"edge {e.source}->{e.target} references an unknown node")
        if e.source == e.target:
            out.append(f"self-edge on '{e.source}'")
        key = (e.source, e.target, e.label)
        if key in seen:
            out.append(f"duplicate edge {e.source}->{e.target} ({e.label})")
        seen.add(key)
    if not out and topological_order(g) is None:
        out.append("flow edges contain a cycle; mark rework paths as kind 'loopback'")
    return out


def topological_order(g: DirectiveGraph) -> Optional[list[str]]:
    """Kahn's algorithm over enabled flow edges (ties broken by node position). None if cyclic."""
    pos = {n.id: i for i, n in enumerate(g.nodes)}
    indeg = {n.id: 0 for n in g.nodes}
    adj = defaultdict(list)
    for e in g.edges:
        if e.enabled and e.kind == "flow" and e.target in indeg:
            adj[e.source].append(e.target)
            indeg[e.target] += 1
    ready = deque(sorted((n for n, d in indeg.items() if d == 0), key=pos.get))
    order = []
    while ready:
        n = ready.popleft()
        order.append(n)
        for m in sorted(adj[n], key=pos.get):
            indeg[m] -= 1
            if indeg[m] == 0:
                ready.append(m)
    return order if len(order) == len(indeg) else None


def render_markdown(g: DirectiveGraph, version: int) -> str:
    """Deterministic rendering injected into every agent prompt ."""
    lines = [f"## Standing directive graph v{version}: {g.meta.get('title', '')}", ""]
    for i, nid in enumerate(topological_order(g) or [n.id for n in g.nodes], 1):
        n = g.node(nid)
        lines.append(f"### {i}. {n.title} `{n.id}` ({n.role})")
        for e in g.out_edges(nid):
            arrow = "**then:** →" if e.kind == "flow" else "**⤴ rework:**"
            lines.append(f"{arrow} `{e.target}` ({e.label}{', max ' + str(e.max_uses) + '×' if e.max_uses > 1 or e.kind == 'loopback' else ''})")
        lines += [n.instruction, ""]
    lines.append("Only one agent holds the baton at a time. Pass it along an edge above with a note for the receiver.")
    return "\n".join(lines)


DEFAULT_GRAPH = DirectiveGraph(
    entry="intake",
    nodes=[
        AgentNode(id="intake", role="intake", title="Intake", skills=[],
                  instruction="Extract every field exactly as printed. Never invent values. If a colleague hands the baton back "
                              "with a note, re-read the document focusing on what they flagged."),
        AgentNode(id="validator", role="validator", title="Validator",
                  skills=["lookup_inventory_item", "get_vendor_master", "get_vendor_history", "recall_memory", "wiki_search", "wiki_read"],
                  instruction="Run every control. Investigate what rules can't see (addresses, notes that contradict lines, vendor "
                              "history, the wiki). If the numbers look like an extraction mistake rather than a vendor mistake, hand the "
                              "baton back to Intake with a precise note. Answer the approver's questions with evidence. Keep the "
                              "vendor's wiki dossier current."),
        AgentNode(id="vp", role="approver", title="VP Finance", skills=["recall_memory"],
                  instruction="Decide approved / rejected / escalated under policy. Weigh each warning as a plausible business reason "
                              "or a risk. Use what you remember and the wiki's precedents. If one fact would change your mind, ask the Validator. "
                              "After a hard call, record the precedent in the wiki."),
        AgentNode(id="auditor", role="auditor", title="Internal Audit", skills=["recall_memory"],
                  instruction="Be adversarial but fair. Object if the decision ignores a finding, misreads policy, or approves a large "
                              "invoice without justification. Sign off only if you would put your name on it."),
        AgentNode(id="treasury", role="treasury", title="Treasury", memory=True,
                  instruction="Pay approved invoices exactly once, for the validated amount. Record rejections and holds with reasons."),
    ],
    edges=[
        Edge(source="intake", target="validator", label="extracted", description="Structured invoice ready for checks", max_uses=2),
        Edge(source="validator", target="intake", label="re_extract", kind="loopback", description="Looks like an extraction error; re-read with a hint"),
        Edge(source="validator", target="vp", label="validated", description="Findings, fraud score and summary", max_uses=2),
        Edge(source="vp", target="validator", label="question", kind="loopback", description="Approver asks the validator to check a fact"),
        Edge(source="vp", target="auditor", label="review", description="Decision submitted for audit sign-off", max_uses=3),
        Edge(source="auditor", target="vp", label="objection", kind="loopback", description="Audit objects; approver must reconsider", max_uses=2),
        Edge(source="auditor", target="treasury", label="signed_off", description="Decision signed off; execute it"),
        Edge(source="treasury", target="done", label="closed", description="Paid, or rejection recorded"),
        Edge(source="treasury", target="human", label="hold", description="Escalation parked for a human approver"),
    ],
)

SCHEMA = """
CREATE TABLE IF NOT EXISTS directive_graph (id INTEGER PRIMARY KEY CHECK (id = 1), version INTEGER NOT NULL, graph TEXT NOT NULL,
    note TEXT, updated_by TEXT, updated_at TEXT);
CREATE TABLE IF NOT EXISTS directive_graph_versions (version INTEGER PRIMARY KEY, graph TEXT NOT NULL, note TEXT, updated_by TEXT, created_at TEXT);
"""


class VersionConflict(Exception):
    def __init__(self, current: int):
        super().__init__(f"version conflict (current {current})")
        self.current = current


class DirectiveStore:
    def __init__(self, path: Optional[Path] = None):
        self.path = Path(path or SETTINGS.db_path)
        with connect(self.path) as c:
            c.executescript(SCHEMA)

    def get(self) -> tuple[int, DirectiveGraph, dict]:
        with connect(self.path) as c:
            row = c.execute("SELECT * FROM directive_graph WHERE id = 1").fetchone()
            if row is None:  # lazy seed on first read
                self._write(c, 1, DEFAULT_GRAPH, "seed: default AP workflow", "system")
                row = c.execute("SELECT * FROM directive_graph WHERE id = 1").fetchone()
            return row["version"], DirectiveGraph.model_validate(json.loads(row["graph"])), dict(row)

    def update(self, graph: DirectiveGraph, *, expected_version: int, note: str, updated_by: str) -> int:
        with connect(self.path) as c:
            cur = c.execute("SELECT version FROM directive_graph WHERE id = 1").fetchone()
            current = cur["version"] if cur else 0
            if current != expected_version:
                raise VersionConflict(current)
            self._write(c, current + 1, graph, note, updated_by)
            return current + 1

    def history(self) -> list[dict]:
        with connect(self.path) as c:
            return [dict(r) | {"graph": json.loads(r["graph"])} for r in
                    c.execute("SELECT * FROM directive_graph_versions ORDER BY version DESC")]

    def version(self, v: int) -> Optional[DirectiveGraph]:
        with connect(self.path) as c:
            r = c.execute("SELECT graph FROM directive_graph_versions WHERE version = ?", (v,)).fetchone()
            return DirectiveGraph.model_validate(json.loads(r["graph"])) if r else None

    @staticmethod
    def _write(c, version: int, graph: DirectiveGraph, note: str, by: str):
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        blob = json.dumps(graph.dump())
        c.execute("INSERT INTO directive_graph (id, version, graph, note, updated_by, updated_at) VALUES (1,?,?,?,?,?) "
                  "ON CONFLICT(id) DO UPDATE SET version=excluded.version, graph=excluded.graph, note=excluded.note, "
                  "updated_by=excluded.updated_by, updated_at=excluded.updated_at", (version, blob, note, by, now))
        c.execute("INSERT INTO directive_graph_versions (version, graph, note, updated_by, created_at) VALUES (?,?,?,?,?)",
                  (version, blob, note, by, now))
