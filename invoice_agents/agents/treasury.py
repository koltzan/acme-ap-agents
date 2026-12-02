"""Treasury: the system's payment executor. No LLM. Pays only through the payment gate, to the vendor master record."""
from __future__ import annotations

import uuid

from invoice_agents.agents.base import AgentRole, TurnContext, money
from invoice_agents.agents.registry import register
from invoice_agents.controls.payment_gate import payment_gate
from invoice_agents.domain.models import PaymentResult, Severity
from invoice_agents.orchestration.baton import AgentTurn, CaseFile, WikiEntry
from invoice_agents.orchestration.outcomes import record_outcome


@register
class Treasury(AgentRole):
    name = "treasury"
    fallback_intents = ("hold", "closed")
    reads_memory = False
    reads_wiki = False
    always_writes_wiki = True   # records every outcome in the vendor's dossier

    def run(self, tc: TurnContext) -> AgentTurn:
        case, repo = tc.case, tc.services.repo
        amount = case.ctx.amount_due_usd if case.ctx else None
        already = any((p["paid_usd"] or 0) > 0 for p in repo.find_by_hash(case.extraction.content_hash))
        payee = (case.ctx.vendor_record or {}).get("name") if case.ctx else None   # the master record, never the printed name
        ok, blockers = payment_gate(decision=case.decision, ceiling=case.ceiling, audit_signed=case.audit_signed, amount_due=amount,
                                    blocking_errors=len(case.report.errors) if case.report else 1, already_paid_hash=already,
                                    payee_on_file=bool(payee))
        final = case.decision or "escalated"
        if final == "approved" and not ok:
            final = "escalated"   # an approval that fails a gate is never paid: it goes to a human with the reasons
        paid = 0.0
        if final == "approved":
            final, paid = self._pay(tc, payee, amount)
        elif final == "escalated":
            why = "; ".join(blockers) if case.decision == "approved" else case.reasoning
            case.payment = PaymentResult(status="on_hold", message=f"Held for a human approver. {why}".strip())
        else:
            case.payment = PaymentResult(status="not_paid", message="Rejected. No funds moved; reasoning recorded.")

        record_outcome(repo, tc.services.memory, case, final, paid)
        h = tc.default("hold") if final == "escalated" else tc.default("closed")
        h.message = case.payment.message
        return AgentTurn(summary=case.payment.message, handoff=h, wiki=self._dossier_entry(case, payee, final, amount, paid),
                         detail={"final": final, "gate_ok": ok, "blockers": blockers})

    @staticmethod
    def _pay(tc: TurnContext, payee: str, amount: float) -> tuple[str, float]:
        """Idempotent payment: claim -> bank call -> settle (or release the claim). Returns (final decision, amount paid)."""
        case, repo, inv = tc.case, tc.services.repo, tc.case.extraction.invoice
        key = f"{case.extraction.content_hash}:{inv.revision or 'orig'}"
        if not repo.claim_payment(key=key, invoice_number=inv.invoice_number, vendor=payee, amount_usd=round(amount, 2), run_id=tc.baton.run_id):
            case.payment = PaymentResult(status="on_hold", message="Payment already claimed for this invoice; not paying twice. Held for a human.")
            return "escalated", 0.0
        try:
            resp = tc.services.payments(payee, round(amount, 2))   # a real bank API would also receive `key` as its idempotency key
        except Exception as exc:
            resp = {"status": "error", "error": str(exc)[:200]}
        if resp.get("status") != "success":
            repo.release_claim(key)
            case.payment = PaymentResult(status="failed", message=f"Bank API returned {resp}; held for a human.")
            return "escalated", 0.0
        ref, paid = f"PAY-{uuid.uuid4().hex[:8].upper()}", round(amount, 2)
        repo.settle_payment(key=key, reference=ref, invoice_number=inv.invoice_number, vendor=payee, amount_usd=paid)
        case.payment = PaymentResult(status="paid", amount_usd=paid, reference=ref, message=f"Paid {money(paid)} to {payee} (vendor master record)")
        return "approved", paid

    @staticmethod
    def _dossier_entry(case: CaseFile, payee, final: str, amount, paid: float):
        inv = case.extraction.invoice
        if not inv.vendor:
            return None
        flags = sorted({f.code for f in case.report.findings if f.severity != Severity.INFO}) if case.report else []
        return WikiEntry(section="vendors", title=payee or inv.vendor,
                         entry=f"**{inv.invoice_number}** ({case.source_file}): **{final}**, payable {money(amount)}"
                               f"{', paid ' + money(paid) if paid else ''}. Flags: {', '.join(flags) or 'none'}.")
