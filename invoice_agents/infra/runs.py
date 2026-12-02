"""Run log: every run and every event in it (baton passes, notes, guard decisions, memory, LLM calls)."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from invoice_agents.core.config import SETTINGS
from invoice_agents.infra.db import connect

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (run_id TEXT PRIMARY KEY, source_file TEXT, status TEXT, decision TEXT, invoice_number TEXT, vendor TEXT,
    amount_usd REAL, hops INTEGER, llm_model TEXT, graph_version INTEGER, started_at TEXT, finished_at TEXT, duration_ms INTEGER,
    batch_id TEXT, result TEXT);
CREATE INDEX IF NOT EXISTS ix_runs_started ON runs(started_at);
CREATE TABLE IF NOT EXISTS run_events (run_id TEXT, seq INTEGER, ts TEXT, type TEXT, agent TEXT, data TEXT, PRIMARY KEY (run_id, seq));
"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


class RunStore:
    def __init__(self, path: Optional[Path] = None):
        self.path = Path(path or SETTINGS.db_path)
        self._seq: dict[str, int] = {}
        with connect(self.path) as c:
            c.executescript(SCHEMA)

    def start(self, run_id: str, *, source_file: str, llm_model: str, graph_version: int, batch_id: Optional[str]) -> None:
        with connect(self.path) as c:
            c.execute("INSERT OR IGNORE INTO runs (run_id, source_file, status, llm_model, graph_version, started_at, batch_id, hops) VALUES (?,?,?,?,?,?,?,0)",
                      (run_id, source_file, "queued", llm_model, graph_version, _now(), batch_id))

    def mark_running(self, run_id: str, *, graph_version: int) -> None:
        with connect(self.path) as c:
            c.execute("UPDATE runs SET status='running', graph_version=?, started_at=? WHERE run_id=?", (graph_version, _now(), run_id))

    def event(self, run_id: str, type: str, agent: Optional[str] = None, **data: Any) -> dict:
        seq = self._seq.get(run_id, 0) + 1
        self._seq[run_id] = seq
        ev = {"run_id": run_id, "seq": seq, "ts": _now(), "type": type, "agent": agent, "data": data}
        with connect(self.path) as c:
            c.execute("INSERT INTO run_events VALUES (?,?,?,?,?,?)", (run_id, seq, ev["ts"], type, agent, json.dumps(data, default=str)))
        return ev

    def finish(self, run_id: str, *, status: str, decision: Optional[str], invoice_number, vendor, amount_usd, hops: int, duration_ms: int, result: dict) -> None:
        with connect(self.path) as c:
            c.execute("UPDATE runs SET status=?, decision=?, invoice_number=?, vendor=?, amount_usd=?, hops=?, finished_at=?, duration_ms=?, result=? WHERE run_id=?",
                      (status, decision, invoice_number, vendor, amount_usd, hops, _now(), duration_ms, json.dumps(result, default=str), run_id))
        self._seq.pop(run_id, None)

    def list(self, limit: int = 200) -> list[dict]:
        with connect(self.path) as c:
            return [dict(r) for r in c.execute(
                "SELECT run_id, source_file, status, decision, invoice_number, vendor, amount_usd, hops, llm_model, graph_version, started_at, "
                "finished_at, duration_ms, batch_id FROM runs ORDER BY started_at DESC LIMIT ?", (limit,))]

    def get(self, run_id: str) -> Optional[dict]:
        with connect(self.path) as c:
            r = c.execute("SELECT * FROM runs WHERE run_id = ?", (run_id,)).fetchone()
            if not r:
                return None
            d = dict(r)
            d["result"] = json.loads(d["result"]) if d["result"] else None
            return d

    def events(self, run_id: str, after: int = 0) -> list[dict]:
        with connect(self.path) as c:
            return [dict(r) | {"data": json.loads(r["data"])} for r in
                    c.execute("SELECT * FROM run_events WHERE run_id = ? AND seq > ? ORDER BY seq", (run_id, after))]
