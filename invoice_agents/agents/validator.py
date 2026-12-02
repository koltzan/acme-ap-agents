"""Validator: runs the deterministic controls, then investigates what they can't see with tools, and answers questions."""
from __future__ import annotations

from typing import Optional

from pydantic import BaseModel, Field

from invoice_agents.agents.base import AgentRole, TurnContext, findings_text, invoice_brief
from invoice_agents.agents.registry import register
from invoice_agents.controls.validation import ANALYST_SYSTEM, AnalystFinding, ValidationAgent
from invoice_agents.domain.models import Finding, Severity, ValidationReport
from invoice_agents.knowledge.memory import FIRM
from invoice_agents.llm import Tool
from invoice_agents.orchestration.baton import AgentTurn, Handoff, WikiEntry

WIKI_ENTRY_HELP = "Optional: append durable knowledge to the shared wiki ('vendors' or 'precedents')"


class ValidatorOut(BaseModel):
    additional_findings: list[AnalystFinding] = Field(default_factory=list)
    summary: str
    handoff: Handoff
    remember: list[str] = Field(default_factory=list, description="0-2 durable facts about this vendor worth remembering")
    wiki_entry: Optional[WikiEntry] = Field(default=None, description=WIKI_ENTRY_HELP)


class ValidatorAnswer(BaseModel):
    answer: str
    additional_findings: list[AnalystFinding] = Field(default_factory=list)
    handoff: Handoff
    remember: list[str] = Field(default_factory=list)
    wiki_entry: Optional[WikiEntry] = Field(default=None, description=WIKI_ENTRY_HELP)


@register
class Validator(AgentRole):
    name = "validator"
    fallback_intents = ("validated",)

    def run(self, tc: TurnContext) -> AgentTurn:
        agent = ValidationAgent(tc.services.repo, tc.llm, tc.services.policy)
        questions = [n for n in tc.inbox if n.intent == "question"]
        if questions and tc.case.report:
            return self._answer(tc, agent, questions[-1])
        return self._validate(tc, agent)

    # -- first pass: controls, then the analyst ---------------------------------------------------
    def _validate(self, tc: TurnContext, agent: ValidationAgent) -> AgentTurn:
        case = tc.case
        findings, vctx = agent.rules.run(case.extraction, case.raw_text)
        case.report = ValidationReport(findings=findings, total_usd=vctx.total_usd, fraud_score=len(vctx.fraud_signals),
                                       summary=agent._rule_summary(findings, vctx))
        case.ctx = vctx
        out = tc.llm.run_tools(
            agent=tc.node.id, system=ANALYST_SYSTEM, tools=self._tools(tc, agent), schema=ValidatorOut,
            user=(f"{tc.prompt_context()}\n\n{invoice_brief(case)}\n\nOriginal document:\n<<<\n{case.raw_text[:6000]}\n>>>\n\n"
                  f"Deterministic control results (inventory, arithmetic, vendor master, duplicates, dates, FX, fraud signals):\n{findings_text(case)}\n\n"
                  "Investigate what the controls can't see, summarise for the approver, and choose a hand-off. If an arithmetic finding is really an "
                  "extraction mistake (the document's own numbers are fine), hand back to intake with the exact problem."))
        self._add_findings(tc, out.additional_findings)
        case.report.summary = out.summary
        out.handoff.message = out.handoff.message or out.summary
        return AgentTurn(summary=out.summary, handoff=out.handoff, remember=out.remember[:2], wiki=out.wiki_entry,
                         detail={"errors": len(case.report.errors), "warnings": len(case.report.warnings), "fraud_score": case.report.fraud_score})

    # -- follow-up: answer the approver's question ------------------------------------------------
    def _answer(self, tc: TurnContext, agent: ValidationAgent, q) -> AgentTurn:
        case = tc.case
        out = tc.llm.run_tools(
            agent=tc.node.id, system=ANALYST_SYSTEM, tools=self._tools(tc, agent), schema=ValidatorAnswer,
            user=(f"{tc.prompt_context()}\n\n{invoice_brief(case)}\nFindings:\n{findings_text(case)}\n\n"
                  f"The approver asks (note #{q.id}): {q.body}\nInvestigate with your tools and answer with evidence, then hand the baton back."))
        self._add_findings(tc, out.additional_findings)
        out.handoff.message = out.answer
        return AgentTurn(summary=f"Answered the approver: {out.answer}", handoff=out.handoff, remember=out.remember[:2], wiki=out.wiki_entry,
                         detail={"in_reply_to": q.id})

    @staticmethod
    def _tools(tc: TurnContext, agent: ValidationAgent) -> list[Tool]:
        """Only the skills the directive graph grants this node."""
        mem, wiki = tc.services.memory, tc.services.wiki
        tools = [t for t in agent.tools() if t.name in tc.node.skills]
        if "recall_memory" in tc.node.skills:
            tools.append(Tool("recall_memory", "Search your memory bank and the firm bank.",
                              {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]},
                              lambda query: mem.query(banks=[tc.node.id, FIRM], q=query, limit=5)))
        if "wiki_search" in tc.node.skills:
            tools.append(Tool("wiki_search", "Full-text search of the shared AP wiki (playbooks, concepts, vendor dossiers, precedents).",
                              {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]},
                              lambda query: wiki.search(query, limit=5)))
        if "wiki_read" in tc.node.skills:
            tools.append(Tool("wiki_read", "Read one wiki page by slug, e.g. 'vendors/widgets-inc' or 'playbooks/revised-invoices'.",
                              {"type": "object", "properties": {"slug": {"type": "string"}}, "required": ["slug"]},
                              lambda slug: wiki.get(slug) or {"found": False}))
        return tools

    @staticmethod
    def _add_findings(tc: TurnContext, found: list[AnalystFinding]) -> None:
        for af in found:
            sev = Severity.INFO if af.severity.lower().startswith("i") else Severity.WARNING   # the LLM can never block on its own
            tc.case.report.findings.append(Finding(code=f"analyst_{af.code.removeprefix('analyst_')}", severity=sev, check="llm_analyst",
                                                   message=af.message))
