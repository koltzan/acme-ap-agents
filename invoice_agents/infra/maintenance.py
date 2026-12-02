"""Resetting state for a fresh replay of the inbox."""
from __future__ import annotations

from pathlib import Path

from invoice_agents.infra.db import connect
from invoice_agents.knowledge.wiki import Wiki


def reset_state(db_path: Path, wiki: Wiki, *, ledger: bool = True, memory: bool = False, runs: bool = False, agent_wiki: bool = False) -> None:
    """ledger: processed invoices, payments AND payment claims. memory: learned facts and entities (firm directives and
    mental models stay). runs: the run log. agent_wiki: agent-written vendors/precedents pages (human playbooks stay).

    A replay must reset everything it depends on: if the ledger is cleared but memory or the wiki still remember the
    previous replay, agents "recall" payments the system of record says never happened."""
    with connect(db_path) as c:
        if ledger:
            for t in ("processed_invoices", "payments", "payment_claims"):
                c.execute(f"DELETE FROM {t}")
        if memory:
            for t in ("memory_units", "memory_fts", "memory_entities"):
                c.execute(f"DELETE FROM {t}")
        if runs:
            c.execute("DELETE FROM runs")
            c.execute("DELETE FROM run_events")
    if agent_wiki:
        wiki.reset_agent_content()
