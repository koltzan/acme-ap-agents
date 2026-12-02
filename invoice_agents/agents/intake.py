"""Intake: reads the document (LLM + vision on PDFs, cross-checked against exact parsers) into the case file."""
from __future__ import annotations

from pathlib import Path

from invoice_agents.agents.base import AgentRole, TurnContext, money
from invoice_agents.agents.registry import register
from invoice_agents.documents.extraction import IngestionAgent
from invoice_agents.orchestration.baton import AgentTurn


@register
class Intake(AgentRole):
    name = "intake"
    fallback_intents = ("extracted",)
    reads_memory = False   # sees only the document: facts about other invoices must not leak into extraction
    reads_wiki = False

    def run(self, tc: TurnContext) -> AgentTurn:
        hint = "\n".join(n.body for n in tc.inbox)
        before = tc.case.extraction
        ex, raw = IngestionAgent(tc.llm).run(Path(tc.case.path), context=tc.document_only_context(), hint=hint)
        tc.case.extraction, tc.case.raw_text = ex, raw
        inv = ex.invoice
        changed = ""
        if before is not None:
            changed = " Re-read on request: " + ("values changed." if before.content_hash != ex.content_hash
                                                  else "document says the same thing; the discrepancy is the vendor's.")
        summary = (f"Extracted {inv.invoice_number or 'no number'} from {inv.vendor or 'unknown vendor'}: {len(inv.line_items)} line(s), "
                   f"total {money(inv.total)} {inv.currency} via {ex.method} ({ex.attempts} attempt(s)).{changed}")
        h = tc.default("extracted")
        h.message = summary + (" Self-check: " + " | ".join(ex.corrections) if ex.corrections else "")
        return AgentTurn(summary=summary, handoff=h, detail={"method": ex.method, "attempts": ex.attempts, "corrections": ex.corrections})
