"""Role implementations: what each agent does while it holds the baton.

Each role gets a TurnContext (its directive, the rendered directive graph, its memory recall, the notes
addressed to it, the hand-offs it is allowed to make) and returns an AgentTurn: a summary, a *proposed*
hand-off and up to two facts to remember. Intake, Validator, VP and Audit reason with Grok and choose their own
hand-off; deterministic controls are tools they use, not decision-makers. Treasury is the system's payment
executor. Nothing here can move money or skip a gate: that is `guards.py`.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Callable, Optional

from pydantic import BaseModel, Field

from .agents.approval import CRITIC_SYSTEM, POLICY_TEXT, VP_SYSTEM, policy_ceiling
from .agents.ingestion import IngestionAgent
from .agents.validation import ANALYST_SYSTEM, AnalystFinding, ValidationAgent
from .baton import AgentTurn, Baton, CaseFile, Handoff, Note, WikiEntry
from .config import Policy
from .db import Repository
from .guards import payment_gate
from .llm import LLM, Tool
from .logging_utils import get_logger
from .memory import FIRM, SYSTEM, MemoryStore
from .wiki import Wiki
from .models import CritiqueRound, Decision, Finding, PaymentResult, Severity
from .workflow import AgentNode, DirectiveGraph, Edge

log = get_logger("roles")


DATE_NOTE = ("Use it to read dates correctly (an invoice dated earlier this year is not future-dated). Invoices can reach AP long "
             "after issue: age or being past due is never a risk signal or a reason to escalate by itself. The date controls "
             "(due before issue, very short terms, terms mismatch) already judge the dates that matter.")


@dataclass
class TurnContext:
    node: AgentNode
    graph: DirectiveGraph
    graph_md: str
    case: CaseFile
    baton: Baton
    inbox: list[Note]
    memory_block: str
    llm: LLM
    repo: Repository
    memory: MemoryStore
    wiki: Wiki
    wiki_block: str
    policy: Policy
    pay_fn: Callable[[str, float], dict]
    edges: list[Edge] = field(default_factory=list)

    def prompt_context(self) -> str:
        notes = "\n".join(f"- [#{n.id} from {n.sender}, intent {n.intent}] {n.body}" for n in self.inbox) or "(none)"
        allowed = "\n".join(f"- to=\"{e.target}\" intent=\"{e.label}\": {e.description}" for e in self.edges) or "(none)"
        return (f"Today's date: {date.today().isoformat()}. {DATE_NOTE}\n\n## Your standing directive ({self.node.title})\n{self.node.instruction}\n\n{self.graph_md}\n\n{self.memory_block}\n\n{self.wiki_block}\n\n"
                f"## Notes handed to you with the baton\n{notes}\n\n## Hand-offs you may make (pick exactly one)\n{allowed}")

    def document_only_context(self) -> str:
        """Intake reads the document, nothing else: memory/wiki about OTHER invoices must not leak into extraction."""
        notes = "\n".join(f"- [#{n.id} from {n.sender}] {n.body}" for n in self.inbox) or "(none)"
        return f"Today's date: {date.today().isoformat()}\n\n## Your standing directive ({self.node.title})\n{self.node.instruction}\n\n## Notes handed to you with the baton\n{notes}"

    def default(self, *intents: str) -> Handoff:
        for want in intents:
            for e in self.edges:
                if e.label == want:
                    return Handoff(to=e.target, intent=e.label, message="")
        e = self.edges[0] if self.edges else None
        return Handoff(to=e.target if e else "human", intent=e.label if e else "hold", message="")


def _invoice_brief(case: CaseFile) -> str:
    inv = case.extraction.invoice
    return f"Invoice: {inv.model_dump_json()}\nAmount payable (USD): {case.ctx.amount_due_usd if case.ctx else None}"


def _findings_text(case: CaseFile) -> str:
    if not case.report:
        return "(not validated)"
    return "\n".join(f"- [{f.severity.value}] {f.code}: {f.message}" for f in case.report.findings) or "- none"


def _money(x) -> str:
    return "n/a" if x is None else f"${x:,.2f}"


# ---------------------------------------------------------------------------------------------------
# Intake
# ---------------------------------------------------------------------------------------------------
def run_intake(tc: TurnContext) -> AgentTurn:
    hint = "\n".join(n.body for n in tc.inbox)
    before = tc.case.extraction
    ex, raw = IngestionAgent(tc.llm).run(Path(tc.case.path), context=tc.document_only_context(), hint=hint)
    tc.case.extraction, tc.case.raw_text = ex, raw
    inv = ex.invoice
    changed = ""
    if before is not None:
        changed = " Re-read on request: " + ("values changed." if before.content_hash != ex.content_hash else "document says the same thing; the discrepancy is the vendor's.")
    summary = (f"Extracted {inv.invoice_number or 'no number'} from {inv.vendor or 'unknown vendor'}: {len(inv.line_items)} line(s), "
               f"total {_money(inv.total)} {inv.currency} via {ex.method} ({ex.attempts} attempt(s)).{changed}")
    h = tc.default("extracted")
    h.message = summary + (" Self-check: " + " | ".join(ex.corrections) if ex.corrections else "")
    return AgentTurn(summary=summary, handoff=h, detail={"method": ex.method, "attempts": ex.attempts, "corrections": ex.corrections})


# ---------------------------------------------------------------------------------------------------
# Validator
# ---------------------------------------------------------------------------------------------------
class ValidatorOut(BaseModel):
    additional_findings: list[AnalystFinding] = Field(default_factory=list)
    summary: str
    handoff: Handoff
    remember: list[str] = Field(default_factory=list, description="0-2 durable facts about this vendor worth remembering")
    wiki_entry: Optional[WikiEntry] = Field(default=None, description="Optional: append durable knowledge to the shared wiki ('vendors' or 'precedents')")


class ValidatorAnswer(BaseModel):
    answer: str
    additional_findings: list[AnalystFinding] = Field(default_factory=list)
    handoff: Handoff
    remember: list[str] = Field(default_factory=list)
    wiki_entry: Optional[WikiEntry] = Field(default=None, description="Optional: append durable knowledge to the shared wiki ('vendors' or 'precedents')")


def _validator_tools(tc: TurnContext, agent: ValidationAgent) -> list[Tool]:
    tools = [t for t in agent.tools() if t.name in tc.node.skills]
    if "recall_memory" in tc.node.skills:
        tools.append(Tool("recall_memory", "Search your memory bank and the firm bank.",
                          {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]},
                          lambda query: tc.memory.query(banks=[tc.node.id, FIRM], q=query, limit=5)))
    if "wiki_search" in tc.node.skills:
        tools.append(Tool("wiki_search", "Full-text search of the shared AP wiki (playbooks, concepts, vendor dossiers, precedents).",
                          {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]},
                          lambda query: tc.wiki.search(query, limit=5)))
    if "wiki_read" in tc.node.skills:
        tools.append(Tool("wiki_read", "Read one wiki page by slug, e.g. 'vendors/widgets-inc' or 'playbooks/revised-invoices'.",
                          {"type": "object", "properties": {"slug": {"type": "string"}}, "required": ["slug"]},
                          lambda slug: tc.wiki.get(slug) or {"found": False}))
    return tools


def _add_findings(tc: TurnContext, found: list[AnalystFinding]) -> None:
    for af in found:
        sev = Severity.INFO if af.severity.lower().startswith("i") else Severity.WARNING   # LLM can never block on its own
        tc.case.report.findings.append(Finding(code=f"analyst_{af.code.removeprefix('analyst_')}", severity=sev, check="llm_analyst", message=af.message))


def run_validator(tc: TurnContext) -> AgentTurn:
    case = tc.case
    agent = ValidationAgent(tc.repo, tc.llm, tc.policy)
    questions = [n for n in tc.inbox if n.intent == "question"]

    if questions and case.report:  # answer the approver
        q = questions[-1]
        out = tc.llm.run_tools(agent=tc.node.id, system=ANALYST_SYSTEM, tools=_validator_tools(tc, agent), schema=ValidatorAnswer,
                               user=f"{tc.prompt_context()}\n\n{_invoice_brief(case)}\nFindings:\n{_findings_text(case)}\n\n"
                                    f"The approver asks (note #{q.id}): {q.body}\nInvestigate with your tools and answer with evidence, then hand the baton back.")
        _add_findings(tc, out.additional_findings)
        out.handoff.message = out.answer
        return AgentTurn(summary=f"Answered the approver: {out.answer}", handoff=out.handoff, remember=out.remember[:2], wiki=out.wiki_entry,
                         detail={"in_reply_to": q.id})

    findings, vctx = agent.rules.run(case.extraction, case.raw_text)
    from .models import ValidationReport
    case.report = ValidationReport(findings=findings, total_usd=vctx.total_usd, fraud_score=len(vctx.fraud_signals),
                                   summary=agent._rule_summary(findings, vctx))
    case.ctx = vctx
    out = tc.llm.run_tools(
        agent=tc.node.id, system=ANALYST_SYSTEM, tools=_validator_tools(tc, agent), schema=ValidatorOut,
        user=(f"{tc.prompt_context()}\n\n{_invoice_brief(case)}\n\nOriginal document:\n<<<\n{case.raw_text[:6000]}\n>>>\n\n"
              f"Deterministic control results (inventory, arithmetic, vendor master, duplicates, dates, FX, fraud signals):\n{_findings_text(case)}\n\n"
              "Investigate what the controls can't see, summarise for the approver, and choose a hand-off. If an arithmetic finding is really an "
              "extraction mistake (the document's own numbers are fine), hand back to intake with the exact problem."))
    _add_findings(tc, out.additional_findings)
    case.report.summary = out.summary
    out.handoff.message = out.handoff.message or out.summary
    return AgentTurn(summary=out.summary, handoff=out.handoff, remember=out.remember[:2], wiki=out.wiki_entry,
                     detail={"errors": len(case.report.errors), "warnings": len(case.report.warnings), "fraud_score": case.report.fraud_score})


# ---------------------------------------------------------------------------------------------------
# Approver (VP)
# ---------------------------------------------------------------------------------------------------
class VPOut(BaseModel):
    decision: Decision
    reasoning: str = Field(description="3-5 sentences a CFO could read")
    handoff: Handoff
    remember: list[str] = Field(default_factory=list, description="0-2 durable lessons about this vendor or situation")
    wiki_entry: Optional[WikiEntry] = Field(default=None, description="Optional: append durable knowledge to the shared wiki ('vendors' or 'precedents')")


def run_approver(tc: TurnContext) -> AgentTurn:
    case, p = tc.case, tc.policy
    ceiling, reasons = policy_ceiling(case.report, case.ctx, p)
    case.ceiling, case.ceiling_reasons = ceiling.value, reasons
    policy = POLICY_TEXT.format(fraud=p.fraud_signals_to_reject, human=p.human_threshold, scrutiny=p.scrutiny_threshold)
    prior = f"\nYour previous decision: {case.decision} - {case.reasoning}" if case.decision else ""
    out = tc.llm.structured(
        agent=tc.node.id, system=VP_SYSTEM, schema=VPOut,
        user=(f"{tc.prompt_context()}\n\n{policy}\n\n{_invoice_brief(case)}\nFraud signals: {case.ctx.fraud_signals}\n"
              f"Validator summary: {case.report.summary}\nFindings:\n{_findings_text(case)}\n\n"
              f"Hard-policy ceiling (system, not negotiable): {ceiling.value} ({'; '.join(reasons)}){prior}\n\n"
              "Decide, then hand off: send the decision to audit for sign-off, or ask the validator ONE question if a single "
              "fact would change your decision."))
    _set_decision(case, out.decision.value, out.reasoning)   # provisional even when asking a question
    return AgentTurn(summary=f"{out.decision.value}: {out.reasoning}", handoff=out.handoff, remember=out.remember[:2], wiki=out.wiki_entry,
                     detail={"decision": out.decision.value, "ceiling": ceiling.value})


def _set_decision(case: CaseFile, decision: str, reasoning: str) -> None:
    case.decision, case.reasoning = decision, reasoning
    case.decision_version += 1


# ---------------------------------------------------------------------------------------------------
# Internal Audit
# ---------------------------------------------------------------------------------------------------
class AuditOut(BaseModel):
    agrees: bool
    critique: str = Field(description="Specific objections or confirmation, citing findings by code")
    handoff: Handoff
    remember: list[str] = Field(default_factory=list)
    wiki_entry: Optional[WikiEntry] = Field(default=None, description="Optional: append durable knowledge to the shared wiki ('vendors' or 'precedents')")


def run_auditor(tc: TurnContext) -> AgentTurn:
    case = tc.case
    out = tc.llm.structured(
        agent=tc.node.id, system=CRITIC_SYSTEM, schema=AuditOut,
        user=(f"{tc.prompt_context()}\n\n{_invoice_brief(case)}\nFindings:\n{_findings_text(case)}\n"
              f"Hard-policy ceiling: {case.ceiling} ({'; '.join(case.ceiling_reasons)})\n\n"
              f"VP decision: {case.decision}\nVP reasoning: {case.reasoning}\n\n"
              "If you agree, sign off and hand the baton to treasury. If not, hand it back to the VP with your objection."))
    turn = _audit_result(tc, out.agrees, out.critique, out.handoff, out.remember)
    turn.wiki = out.wiki_entry
    return turn


def _audit_result(tc: TurnContext, agrees: bool, critique: str, h: Handoff, remember: list[str]) -> AgentTurn:
    case = tc.case
    case.audit_rounds.append(CritiqueRound(round=len(case.audit_rounds) + 1, proposal=Decision(case.decision or "escalated"),
                                           reasoning=case.reasoning, critic_agrees=agrees, critique=critique))
    if agrees:
        case.audit_signed_version = case.decision_version
    h.message = h.message or critique
    return AgentTurn(summary=("Signed off: " if agrees else "Objected: ") + critique, handoff=h, remember=remember[:2],
                     detail={"agrees": agrees, "round": len(case.audit_rounds)})


# ---------------------------------------------------------------------------------------------------
# Treasury (deterministic)
# ---------------------------------------------------------------------------------------------------
def run_treasury(tc: TurnContext) -> AgentTurn:
    case = tc.case
    inv = case.extraction.invoice
    amount = case.ctx.amount_due_usd if case.ctx else None
    already = any((p["paid_usd"] or 0) > 0 for p in tc.repo.find_by_hash(case.extraction.content_hash))
    payee = (case.ctx.vendor_record or {}).get("name") if case.ctx else None   # the master record, never the printed name
    ok, blockers = payment_gate(decision=case.decision, ceiling=case.ceiling, audit_signed=case.audit_signed, amount_due=amount,
                                blocking_errors=len(case.report.errors) if case.report else 1, already_paid_hash=already,
                                payee_on_file=bool(payee))
    final = case.decision or "escalated"
    if final == "approved" and not ok:
        final = "escalated"   # approval that fails a gate is never paid: it goes to a human with the reasons
    paid = 0.0
    if final == "approved":
        key = f"{case.extraction.content_hash}:{inv.revision or 'orig'}"
        if not tc.repo.claim_payment(key=key, invoice_number=inv.invoice_number, vendor=payee, amount_usd=round(amount, 2), run_id=tc.baton.run_id):
            final = "escalated"   # another run already paid (or is paying) this exact invoice
            case.payment = PaymentResult(status="on_hold", message="Payment already claimed for this invoice; not paying twice. Held for a human.")
        else:
            try:
                resp = tc.pay_fn(payee, round(amount, 2))   # a real bank API would also receive `key` as its idempotency key
            except Exception as exc:
                resp = {"status": "error", "error": str(exc)[:200]}
            if resp.get("status") == "success":
                ref = f"PAY-{uuid.uuid4().hex[:8].upper()}"
                paid = round(amount, 2)
                tc.repo.settle_payment(key=key, reference=ref, invoice_number=inv.invoice_number, vendor=payee, amount_usd=paid)
                case.payment = PaymentResult(status="paid", amount_usd=paid, reference=ref, message=f"Paid {_money(paid)} to {payee} (vendor master record)")
            else:
                tc.repo.release_claim(key)
                final = "escalated"
                case.payment = PaymentResult(status="failed", message=f"Bank API returned {resp}; held for a human.")
    elif final == "escalated":
        why = "; ".join(blockers) if case.decision == "approved" else case.reasoning
        case.payment = PaymentResult(status="on_hold", message=f"Held for a human approver. {why}".strip())
    else:
        case.payment = PaymentResult(status="not_paid", message="Rejected. No funds moved; reasoning recorded.")
    record_outcome(tc.repo, tc.memory, case, final, paid)
    h = tc.default("hold") if final == "escalated" else tc.default("closed")
    h.message = case.payment.message
    wiki = None
    if inv.vendor:
        flags = sorted({f.code for f in case.report.findings if f.severity != Severity.INFO}) if case.report else []
        wiki = WikiEntry(section="vendors", title=payee or inv.vendor,
                         entry=f"**{inv.invoice_number}** ({case.source_file}): **{final}**, payable {_money(amount)}"
                               f"{', paid ' + _money(paid) if paid else ''}. Flags: {', '.join(flags) or 'none'}.")
    return AgentTurn(summary=case.payment.message, handoff=h, wiki=wiki, detail={"final": final, "gate_ok": ok, "blockers": blockers})


def record_outcome(repo: Repository, hs: MemoryStore, case: CaseFile, final: str, paid: float) -> None:
    """Ledger + firm memory. Called by treasury, or by the human terminal if the baton never reached treasury."""
    if case.recorded:
        return
    inv = case.extraction.invoice if case.extraction else None
    case.final_decision, case.recorded = final, True
    if inv is None:
        return
    vendor = ((case.ctx.vendor_record or {}).get("name") if case.ctx else None) or inv.vendor   # ledger keys on the master name
    repo.record_invoice(invoice_number=inv.invoice_number, vendor=vendor, revision=inv.revision, content_hash=case.extraction.content_hash,
                        total_usd=case.report.total_usd if case.report else None, decision=final, paid_usd=paid, source_file=case.source_file)
    if vendor:
        flags = sorted({f.code for f in (case.report.findings if case.report else []) if f.severity != Severity.INFO})
        hs.upsert_entity(actor=SYSTEM, bank_id=FIRM, name=vendor, kind="vendor",
                         merge={"invoice_count": 1, "paid_total": paid, "last_decision": final, "last_invoice": inv.invoice_number, "flags": flags})
        hs.write(actor=SYSTEM, bank_id=FIRM, kind="memory_units",
                 payload={"content": f"{vendor} {inv.invoice_number} ({case.source_file}): {final}"
                                     f"{', paid ' + _money(paid) if paid else ''}. {(case.reasoning or '')[:240]}",
                          "tags": [f"vendor:{vendor}", final] + flags[:5], "source": "treasury"})


ROLE_IMPL = {"intake": run_intake, "validator": run_validator, "approver": run_approver, "auditor": run_auditor, "treasury": run_treasury}
