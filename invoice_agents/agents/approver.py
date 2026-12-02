"""VP Finance: decides approve / reject / escalate within the hard-policy ceiling, or asks the validator one question."""
from __future__ import annotations

from typing import Optional

from pydantic import BaseModel, Field

from invoice_agents.agents.base import AgentRole, TurnContext, findings_text, invoice_brief
from invoice_agents.agents.registry import register
from invoice_agents.controls.policy import POLICY_TEXT, VP_SYSTEM, policy_ceiling
from invoice_agents.domain.models import Decision
from invoice_agents.orchestration.baton import AgentTurn, CaseFile, Handoff, WikiEntry


class VPOut(BaseModel):
    decision: Decision
    reasoning: str = Field(description="3-5 sentences a CFO could read")
    handoff: Handoff
    remember: list[str] = Field(default_factory=list, description="0-2 durable lessons about this vendor or situation")
    wiki_entry: Optional[WikiEntry] = Field(default=None, description="Optional: append durable knowledge to the shared wiki ('vendors' or 'precedents')")


def set_decision(case: CaseFile, decision: str, reasoning: str) -> None:
    """Every new decision gets a new version, so Audit's sign-off is tied to the exact decision it reviewed."""
    case.decision, case.reasoning = decision, reasoning
    case.decision_version += 1


@register
class Approver(AgentRole):
    name = "approver"
    fallback_intents = ("review",)

    def run(self, tc: TurnContext) -> AgentTurn:
        case, p = tc.case, tc.services.policy
        ceiling, reasons = policy_ceiling(case.report, case.ctx, p)
        case.ceiling, case.ceiling_reasons = ceiling.value, reasons
        policy = POLICY_TEXT.format(fraud=p.fraud_signals_to_reject, human=p.human_threshold, scrutiny=p.scrutiny_threshold)
        prior = f"\nYour previous decision: {case.decision} - {case.reasoning}" if case.decision else ""
        out = tc.llm.structured(
            agent=tc.node.id, system=VP_SYSTEM, schema=VPOut,
            user=(f"{tc.prompt_context()}\n\n{policy}\n\n{invoice_brief(case)}\nFraud signals: {case.ctx.fraud_signals}\n"
                  f"Validator summary: {case.report.summary}\nFindings:\n{findings_text(case)}\n\n"
                  f"Hard-policy ceiling (system, not negotiable): {ceiling.value} ({'; '.join(reasons)}){prior}\n\n"
                  "Decide, then hand off: send the decision to audit for sign-off, or ask the validator ONE question if a single "
                  "fact would change your decision."))
        set_decision(case, out.decision.value, out.reasoning)   # provisional even when asking a question
        return AgentTurn(summary=f"{out.decision.value}: {out.reasoning}", handoff=out.handoff, remember=out.remember[:2], wiki=out.wiki_entry,
                         detail={"decision": out.decision.value, "ceiling": ceiling.value})
