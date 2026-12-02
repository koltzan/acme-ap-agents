"""Internal Audit: challenges the VP's exact decision; signs off (to treasury) or objects (back to the VP)."""
from __future__ import annotations

from typing import Optional

from pydantic import BaseModel, Field

from invoice_agents.agents.base import AgentRole, TurnContext, findings_text, invoice_brief
from invoice_agents.agents.registry import register
from invoice_agents.controls.policy import CRITIC_SYSTEM
from invoice_agents.domain.models import CritiqueRound, Decision
from invoice_agents.orchestration.baton import AgentTurn, Handoff, WikiEntry


class AuditOut(BaseModel):
    agrees: bool
    critique: str = Field(description="Specific objections or confirmation, citing findings by code")
    handoff: Handoff
    remember: list[str] = Field(default_factory=list)
    wiki_entry: Optional[WikiEntry] = Field(default=None, description="Optional: append durable knowledge to the shared wiki ('vendors' or 'precedents')")


@register
class Auditor(AgentRole):
    name = "auditor"
    fallback_intents = ("signed_off",)

    def run(self, tc: TurnContext) -> AgentTurn:
        case = tc.case
        out = tc.llm.structured(
            agent=tc.node.id, system=CRITIC_SYSTEM, schema=AuditOut,
            user=(f"{tc.prompt_context()}\n\n{invoice_brief(case)}\nFindings:\n{findings_text(case)}\n"
                  f"Hard-policy ceiling: {case.ceiling} ({'; '.join(case.ceiling_reasons)})\n\n"
                  f"VP decision: {case.decision}\nVP reasoning: {case.reasoning}\n\n"
                  "If you agree, sign off and hand the baton to treasury. If not, hand it back to the VP with your objection."))
        case.audit_rounds.append(CritiqueRound(round=len(case.audit_rounds) + 1, proposal=Decision(case.decision or "escalated"),
                                               reasoning=case.reasoning, critic_agrees=out.agrees, critique=out.critique))
        if out.agrees:
            case.audit_signed_version = case.decision_version   # the sign-off covers this exact decision version only
        out.handoff.message = out.handoff.message or out.critique
        return AgentTurn(summary=("Signed off: " if out.agrees else "Objected: ") + out.critique, handoff=out.handoff,
                         remember=out.remember[:2], wiki=out.wiki_entry, detail={"agrees": out.agrees, "round": len(case.audit_rounds)})
