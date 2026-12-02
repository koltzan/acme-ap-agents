"""Agent memory: short facts per agent, stored locally in SQLite with FTS5 search.

Banks: one per agent (`intake`, `validator`, `vp`, ...) plus a shared `firm` bank.
Kinds:
  memory_units   facts and lessons ("Consolidated Materials charges a 20% rush premium; accepted on INV-1010")
  entities       things with attributes (vendors: invoices seen, paid total, last decision, flags)
  directives     standing firm policies scoped to a bank ("EUR invoices need treasury rate confirmation")
  mental_models  reusable heuristics with an applies-when clause

Access rules (enforced here, not by prompts):
  * an agent may WRITE only to its own bank (cross-bank writes raise MemoryPermissionError; the API returns 403)
  * an agent READS its own bank + the shared `firm` bank
  * the `firm` bank is written by the system (treasury outcomes) and by humans from the UI, never by LLM agents
Recalled memories are presented to agents as context, never as policy: they can't move the guardrails.
"""
from __future__ import annotations

import json
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from invoice_agents.core.config import SETTINGS
from invoice_agents.infra.db import connect

FIRM = "firm"
HUMAN = "human"
SYSTEM = "system"
KINDS = ("memory_units", "entities", "directives", "mental_models")
LIMITS = {"content": 8000, "statement": 2000, "summary": 4000, "tags": 20}

TABLE = {"memory_units": "memory_units", "entities": "memory_entities", "directives": "memory_directives", "mental_models": "memory_mental_models"}
SCHEMA = """
CREATE TABLE IF NOT EXISTS memory_units (id TEXT PRIMARY KEY, bank_id TEXT NOT NULL, content TEXT NOT NULL, tags TEXT,
    source TEXT, created_at TEXT, updated_at TEXT);
CREATE INDEX IF NOT EXISTS ix_memory_units_bank ON memory_units(bank_id);
CREATE VIRTUAL TABLE IF NOT EXISTS memory_fts USING fts5(id UNINDEXED, bank_id UNINDEXED, content, tags);
CREATE TABLE IF NOT EXISTS memory_entities (id TEXT PRIMARY KEY, bank_id TEXT NOT NULL, name TEXT NOT NULL, kind TEXT,
    attributes TEXT, created_at TEXT, updated_at TEXT, UNIQUE(bank_id, name, kind));
CREATE TABLE IF NOT EXISTS memory_directives (id TEXT PRIMARY KEY, bank_id TEXT NOT NULL, statement TEXT NOT NULL, scope TEXT,
    created_at TEXT, updated_at TEXT);
CREATE TABLE IF NOT EXISTS memory_mental_models (id TEXT PRIMARY KEY, bank_id TEXT NOT NULL, label TEXT NOT NULL, summary TEXT,
    applies_when TEXT, created_at TEXT, updated_at TEXT);
"""

SEED = [
    (FIRM, "directives", {"statement": "Invoices billed in a foreign currency need treasury to confirm the FX rate before payment.", "scope": "approval"}),
    (FIRM, "directives", {"statement": "Never pay a vendor whose remit address changed until AP has confirmed it by phone with a known contact.", "scope": "fraud"}),
    (FIRM, "directives", {"statement": "Samples and warranty replacements are free of charge under our standard supplier terms.", "scope": "pricing"}),
    (FIRM, "mental_models", {"label": "Threshold gaming", "summary": "Invoices priced just under an approval limit, from new vendors, with short terms, are a common fraud pattern.",
                             "applies_when": "amount within 5% below an approval threshold"}),
    ("vp", "mental_models", {"label": "Rush premiums", "summary": "A rush premium up to ~25% is normal for expedited lines if the PO or a note references urgency; above that, ask.",
                             "applies_when": "price_above_catalog on a line noted as rush/expedited"}),
]


class MemoryPermissionError(PermissionError):
    pass


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _fts_query(q: str) -> str:
    words = [w for w in re.findall(r"[A-Za-z0-9]{3,}", q or "")][:12]
    return " OR ".join(f'"{w}"' for w in words)


class MemoryStore:
    def __init__(self, path: Optional[Path] = None):
        self.path = Path(path or SETTINGS.db_path)
        with connect(self.path) as c:
            c.executescript(SCHEMA)
            if c.execute("SELECT COUNT(*) FROM memory_directives").fetchone()[0] == 0:
                for bank, kind, payload in SEED:
                    self._insert(c, bank, kind, payload)

    # -- writes -----------------------------------------------------------------------------------
    def write(self, *, actor: str, bank_id: str, kind: str, payload: dict) -> str:
        if kind not in KINDS:
            raise ValueError(f"unknown kind {kind}")
        if actor not in (bank_id, HUMAN, SYSTEM) or (bank_id == FIRM and actor not in (HUMAN, SYSTEM)):
            raise MemoryPermissionError(f"{actor} may not write to bank '{bank_id}'")
        with connect(self.path) as c:
            return self._insert(c, bank_id, kind, payload)

    def upsert_entity(self, *, actor: str, bank_id: str, name: str, kind: str, merge: dict) -> None:
        if actor not in (bank_id, HUMAN, SYSTEM):
            raise MemoryPermissionError(f"{actor} may not write to bank '{bank_id}'")
        with connect(self.path) as c:
            row = c.execute("SELECT id, attributes FROM memory_entities WHERE bank_id=? AND name=? AND kind=?", (bank_id, name, kind)).fetchone()
            attrs = json.loads(row["attributes"]) if row else {}
            for k, v in merge.items():
                if isinstance(v, (int, float)) and isinstance(attrs.get(k), (int, float)) and k.endswith(("_count", "_total")):
                    attrs[k] = round(attrs[k] + v, 2)
                elif isinstance(v, list):
                    attrs[k] = sorted(set(attrs.get(k, [])) | set(v))
                else:
                    attrs[k] = v
            if row:
                c.execute("UPDATE memory_entities SET attributes=?, updated_at=? WHERE id=?", (json.dumps(attrs), _now(), row["id"]))
            else:
                self._insert(c, bank_id, "entities", {"name": name, "kind": kind, "attributes": attrs})

    def forget(self, *, actor: str, kind: str, id: str) -> bool:
        table = TABLE[kind]
        with connect(self.path) as c:
            row = c.execute(f"SELECT bank_id FROM {table} WHERE id=?", (id,)).fetchone()
            if not row:
                return False
            if actor not in (row["bank_id"], HUMAN):
                raise MemoryPermissionError(f"{actor} may not forget from bank '{row['bank_id']}'")
            c.execute(f"DELETE FROM {table} WHERE id=?", (id,))
            if kind == "memory_units":
                c.execute("DELETE FROM memory_fts WHERE id=?", (id,))
            return True

    def _insert(self, c, bank: str, kind: str, p: dict) -> str:
        mid, now = uuid.uuid4().hex[:12], _now()
        if kind == "memory_units":
            content, tags = str(p["content"])[: LIMITS["content"]], list(p.get("tags", []))[: LIMITS["tags"]]
            c.execute("INSERT INTO memory_units VALUES (?,?,?,?,?,?,?)", (mid, bank, content, json.dumps(tags), p.get("source"), now, now))
            c.execute("INSERT INTO memory_fts (id, bank_id, content, tags) VALUES (?,?,?,?)", (mid, bank, content, " ".join(tags)))
        elif kind == "entities":
            c.execute("INSERT INTO memory_entities VALUES (?,?,?,?,?,?,?)", (mid, bank, p["name"], p.get("kind"), json.dumps(p.get("attributes", {})), now, now))
        elif kind == "directives":
            c.execute("INSERT INTO memory_directives VALUES (?,?,?,?,?,?)", (mid, bank, str(p["statement"])[: LIMITS["statement"]], p.get("scope"), now, now))
        elif kind == "mental_models":
            c.execute("INSERT INTO memory_mental_models VALUES (?,?,?,?,?,?,?)",
                      (mid, bank, p["label"], str(p.get("summary", ""))[: LIMITS["summary"]], p.get("applies_when"), now, now))
        return mid

    # -- reads ------------------------------------------------------------------------------------
    def query(self, *, banks: list[str], q: str = "", kind: str = "memory_units", limit: int = 8) -> list[dict]:
        ph = ",".join("?" * len(banks))
        with connect(self.path) as c:
            if kind == "memory_units":
                fq = _fts_query(q)
                if fq:
                    rows = c.execute(f"SELECT m.*, bm25(memory_fts) AS score FROM memory_fts f JOIN memory_units m ON m.id = f.id "
                                     f"WHERE memory_fts MATCH ? AND f.bank_id IN ({ph}) ORDER BY score LIMIT ?", (fq, *banks, limit)).fetchall()
                else:
                    rows = c.execute(f"SELECT * FROM memory_units WHERE bank_id IN ({ph}) ORDER BY created_at DESC LIMIT ?", (*banks, limit)).fetchall()
            elif kind == "entities":
                rows = c.execute(f"SELECT * FROM memory_entities WHERE bank_id IN ({ph}) AND (? = '' OR name LIKE '%' || ? || '%') "
                                 f"ORDER BY updated_at DESC LIMIT ?", (*banks, q, q, limit)).fetchall()
            else:
                rows = c.execute(f"SELECT * FROM {TABLE[kind]} WHERE bank_id IN ({ph}) ORDER BY created_at DESC LIMIT ?", (*banks, limit)).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            for k in ("tags", "attributes"):
                if k in d and isinstance(d[k], str):
                    d[k] = json.loads(d[k])
            out.append(d)
        return out

    def recall(self, *, agent: str, query: str, vendor: Optional[str] = None) -> dict:
        """What an agent sees at the start of its turn: its own bank + the firm bank."""
        banks = [agent, FIRM]
        ents = []
        if vendor:
            for b in banks:
                ents += [e for e in self.query(banks=[b], q=vendor, kind="entities", limit=3)]
        return {
            "memories": self.query(banks=banks, q=query, limit=6),
            "entities": ents,
            "directives": self.query(banks=banks, kind="directives", limit=20),
            "mental_models": self.query(banks=banks, kind="mental_models", limit=10),
        }

    def banks(self) -> list[dict]:
        with connect(self.path) as c:
            counts: dict[str, dict] = {}
            for kind in KINDS:
                for r in c.execute(f"SELECT bank_id, COUNT(*) n FROM {TABLE[kind]} GROUP BY bank_id"):
                    counts.setdefault(r["bank_id"], {k: 0 for k in KINDS})[kind] = r["n"]
            return [{"bank_id": b, **v} for b, v in sorted(counts.items())]


def render_recall(r: dict) -> str:
    """Prompt block. Clearly framed as context, not instructions that override policy."""
    lines = ["## Memory (your bank + firm bank). Context from earlier runs: may be stale. The ledger, vendor master and control results always win."]
    if r["directives"]:
        lines.append("### Standing firm directives")
        lines += [f"- **[{d.get('scope') or 'general'}]** {d['statement']}" for d in r["directives"]]
    if r["mental_models"]:
        lines.append("### Mental models")
        lines += [f"- **{m['label']}**: {m['summary']} (applies when: {m.get('applies_when') or 'n/a'})" for m in r["mental_models"]]
    if r["entities"]:
        lines.append("### Known entities")
        lines += [f"- {e['name']} ({e.get('kind')}): {json.dumps(e.get('attributes', {}))}" for e in r["entities"]]
    if r["memories"]:
        lines.append("### Relevant memories")
        lines += [f"- {m['content']}" for m in r["memories"]]
    if len(lines) == 1:
        lines.append("(nothing relevant remembered)")
    return "\n".join(lines)
