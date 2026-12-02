"""Memory and wiki I/O around an agent's turn: what it recalls before acting, and what it may write after.

The write rules themselves (own bank only, append-only wiki sections) are enforced inside MemoryStore and Wiki;
this module only decides *what* to read for a case and records what an agent chose to keep.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from invoice_agents.knowledge.memory import MemoryStore, render_recall
from invoice_agents.knowledge.wiki import Wiki, render_wiki_context, slugify
from invoice_agents.orchestration.baton import CaseFile, WikiEntry

MAX_FACTS_PER_TURN = 2
MAX_FACT_CHARS = 600


@dataclass
class Recall:
    block: str = ""
    count: int = 0
    memories: list[str] = field(default_factory=list)
    entities: list[str] = field(default_factory=list)


class KnowledgeBroker:
    def __init__(self, memory: MemoryStore, wiki: Wiki):
        self.memory, self.wiki = memory, wiki

    # -- before the turn ---------------------------------------------------------------------------
    def recall(self, agent: str, case: CaseFile) -> Recall:
        inv = case.extraction.invoice if case.extraction else None
        q = " ".join(filter(None, [inv.vendor if inv else Path(case.source_file).stem, *(li.item for li in (inv.line_items if inv else []))]))
        rec = self.memory.recall(agent=agent, query=q, vendor=inv.vendor if inv else None)
        return Recall(block=render_recall(rec), count=sum(len(v) for v in rec.values()),
                      memories=[m["content"] for m in rec["memories"]][:6], entities=[e["name"] for e in rec["entities"]])

    def wiki_pages(self, case: CaseFile, limit: int = 3) -> list[dict]:
        """Vendor dossier first (if any), then the best full-text matches for this case."""
        inv = case.extraction.invoice if case.extraction else None
        out, seen = [], set()
        if inv and inv.vendor:
            p = self.wiki.get(f"vendors/{slugify(inv.vendor)}")
            if p:
                out.append(p)
                seen.add(p["slug"])
        terms = [inv.vendor or "", *(li.item for li in inv.line_items)] if inv else [Path(case.source_file).stem]
        if case.report:
            terms += [f.code.replace("_", " ") for f in case.report.findings if f.severity.value != "info"]
        for hit in self.wiki.search(" ".join(terms), limit=limit + 1):
            if hit["slug"] not in seen and len(out) < limit:
                page = self.wiki.get(hit["slug"])
                if page:
                    out.append(page)
                    seen.add(hit["slug"])
        return out

    @staticmethod
    def render_wiki(pages: list[dict]) -> str:
        return render_wiki_context(pages)

    # -- after the turn ----------------------------------------------------------------------------
    def retain(self, agent: str, case: CaseFile, facts: list[str], run_id: str) -> list[str]:
        """An agent keeps at most two facts per turn, in its own bank only."""
        inv = case.extraction.invoice if case.extraction else None
        tag = f"vendor:{inv.vendor}" if inv and inv.vendor else "vendor:unknown"
        kept = []
        for fact in facts[:MAX_FACTS_PER_TURN]:
            fact = fact[:MAX_FACT_CHARS]
            self.memory.write(actor=agent, bank_id=agent, kind="memory_units", payload={"content": fact, "tags": [tag, run_id], "source": f"run:{run_id}"})
            kept.append(fact)
        return kept

    def append_wiki(self, agent: str, entry: WikiEntry, run_id: str) -> Optional[str]:
        """Raises WikiPermissionError / ValueError if the entry breaks the wiki's write rules."""
        return self.wiki.agent_append(agent=agent, section=entry.section, title=entry.title, entry=entry.entry, run_id=run_id)
