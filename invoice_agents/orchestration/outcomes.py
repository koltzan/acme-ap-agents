"""Recording a case's final outcome in the system of record (ledger) and the firm's memory."""
from __future__ import annotations

from invoice_agents.domain.models import Severity
from invoice_agents.infra.db import Repository
from invoice_agents.knowledge.memory import FIRM, SYSTEM, MemoryStore
from invoice_agents.orchestration.baton import CaseFile


def _money(x: float) -> str:
    return f"${x:,.2f}"


def record_outcome(repo: Repository, memory: MemoryStore, case: CaseFile, final: str, paid: float) -> None:
    """Ledger + firm memory, exactly once per case. Called by treasury, or by the human terminal if the baton
    never reached treasury."""
    if case.recorded:
        return
    inv = case.extraction.invoice if case.extraction else None
    case.final_decision, case.recorded = final, True
    if inv is None:
        return
    vendor = ((case.ctx.vendor_record or {}).get("name") if case.ctx else None) or inv.vendor   # the ledger keys on the master name
    repo.record_invoice(invoice_number=inv.invoice_number, vendor=vendor, revision=inv.revision, content_hash=case.extraction.content_hash,
                        total_usd=case.report.total_usd if case.report else None, decision=final, paid_usd=paid, source_file=case.source_file)
    if vendor:
        flags = sorted({f.code for f in (case.report.findings if case.report else []) if f.severity != Severity.INFO})
        memory.upsert_entity(actor=SYSTEM, bank_id=FIRM, name=vendor, kind="vendor",
                             merge={"invoice_count": 1, "paid_total": paid, "last_decision": final, "last_invoice": inv.invoice_number, "flags": flags})
        memory.write(actor=SYSTEM, bank_id=FIRM, kind="memory_units",
                     payload={"content": f"{vendor} {inv.invoice_number} ({case.source_file}): {final}"
                                         f"{', paid ' + _money(paid) if paid else ''}. {(case.reasoning or '')[:240]}",
                              "tags": [f"vendor:{vendor}", final] + flags[:5], "source": "treasury"})
