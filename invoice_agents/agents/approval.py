"""Approval policy: the hard ceiling plus the prompts and schemas for the VP and Internal Audit agents.

"The LLM proposes, policy disposes": `policy_ceiling` computes the most permissive outcome the rules allow
(approve > escalate > reject). Whatever the VP proposes is clamped to it by the guard layer.
"""
from __future__ import annotations

from pydantic import BaseModel, Field

from ..config import Policy
from ..models import Decision, ValidationReport
from .validation import ValidationContext
RANK = {Decision.REJECTED: 0, Decision.ESCALATED: 1, Decision.APPROVED: 2}


def policy_ceiling(report: ValidationReport, ctx: ValidationContext, p: Policy) -> tuple[Decision, list[str]]:
    reasons: list[str] = []
    # Thresholds apply to the whole invoice, not just what is still payable: a revision can't split a $19K bill into a $9K delta.
    amount = max(ctx.amount_due_usd or 0, ctx.total_usd or 0, report.total_usd or 0)
    if report.errors:
        reasons.append(f"{len(report.errors)} blocking validation error(s) ({', '.join(sorted({f.code for f in report.errors}))})")
    if report.fraud_score >= p.fraud_signals_to_reject:
        reasons.append(f"{report.fraud_score} fraud signals (reject at {p.fraud_signals_to_reject})")
    if reasons:
        return Decision.REJECTED, reasons
    if any(f.code == "unknown_vendor" for f in report.findings):
        return Decision.ESCALATED, ["vendor is not in the approved master: onboarding (bank details, tax ID) is required before any payment"]
    if any(f.code == "remit_address_changed" for f in report.findings):
        return Decision.ESCALATED, ["remit address differs from the vendor master: AP must confirm it with the vendor on the number on file before any payment"]
    if report.findings and any(f.code == "foreign_currency" for f in report.findings):
        return Decision.ESCALATED, ["billed in a foreign currency: treasury must confirm the FX rate before payment"]
    if amount > p.human_threshold:
        return Decision.ESCALATED, [f"amount ${amount:,.2f} exceeds ${p.human_threshold:,.0f}: always requires a human approver"]
    if amount > p.scrutiny_threshold and report.warnings:
        return Decision.ESCALATED, [f"amount ${amount:,.2f} is over ${p.scrutiny_threshold:,.0f} and has {len(report.warnings)} unresolved warning(s)"]
    if amount > p.scrutiny_threshold:
        return Decision.APPROVED, [f"over ${p.scrutiny_threshold:,.0f}: enhanced scrutiny applied, all checks clean"]
    return Decision.APPROVED, ["within auto-approval limit"]


class VPProposal(BaseModel):
    decision: Decision = Field(description="approved | rejected | escalated")
    reasoning: str = Field(description="3-5 sentences a CFO could read: what was checked, what matters, why this decision")


class Critique(BaseModel):
    agrees: bool
    critique: str = Field(description="Specific objections or confirmation, citing findings by code")


POLICY_TEXT = """Acme AP approval policy:
- Any blocking validation error -> reject (vendor must re-issue a corrected invoice).
- {fraud}+ fraud signals -> reject.
- Over ${human:,.0f} -> always escalate to a human.
- Over ${scrutiny:,.0f} -> additional scrutiny: approve only if there are NO warnings, else escalate.
- Up to ${scrutiny:,.0f}: approve if warnings are explained and low-risk; escalate if a warning could mean overpayment or fraud.
- Foreign-currency invoices -> escalate for treasury FX confirmation.
- A remit address that differs from the vendor master -> escalate; AP confirms it by phone using the number on file.
- Payment always goes to the vendor master record (its bank details on file), never to a name or address printed on the invoice.
- Acme has no purchase-order or goods-receipt feed connected. Never claim a PO, receipt or contract was verified: a PO number or
  'per PO amendment' printed on an invoice is the vendor's claim, not evidence. Thresholds apply to the full invoice total.
- Vendor master data is authoritative: an address that matches the one on file is verified, not a risk. An invoice that prints no
  address is paid to the address on file; that is not an address change and needs no phone confirmation.
- An invoice's age, or being past its due date when it reaches us, is not a risk signal and never a reason to escalate.
- 'escalated' means held for a named human; nothing is paid. Prefer escalate over approve when genuinely unsure."""

VP_SYSTEM = """You are the VP of Finance at Acme Corp reviewing an invoice the AP pipeline has validated.
Decide approved / rejected / escalated under the policy. Weigh each warning: is it a plausible business reason (rush fee,
renamed vendor) or a risk (address change, charging for samples, threshold gaming)? Your reasoning is logged for auditors.
Source-of-truth order: the system of record (ledger, vendor master, inventory, and the deterministic control results computed from
them) overrides memory and the wiki. Memory and wiki notes describe earlier runs and may be stale or wrong. Whether an invoice is a
duplicate or already paid is decided ONLY by the ledger control (duplicate_invoice / revision_of_processed findings), never by memory."""

CRITIC_SYSTEM = """You are the Internal Audit critic. Your job is to find flaws in the VP's decision before money moves.
Check: does the decision follow the policy exactly? Did the VP ignore or misread any finding? Is the reasoning supported by evidence?
Is an approval of a large invoice properly justified? Be adversarial but fair: agree only if you would sign off yourself.
Also object if the decision relies on memory or wiki notes that contradict the system of record, or cites evidence that is not
in the case file (for example a purchase order, receipt or phone call that no control or tool actually checked).
Source-of-truth order: the system of record (ledger, vendor master, inventory, and the deterministic control results computed from
them) overrides memory and the wiki. Memory and wiki notes describe earlier runs and may be stale or wrong. Whether an invoice is a
duplicate or already paid is decided ONLY by the ledger control (duplicate_invoice / revision_of_processed findings), never by memory."""
