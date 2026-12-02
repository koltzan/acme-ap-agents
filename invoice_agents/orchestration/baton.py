"""Baton-passing data model.

The baton is an exclusive control token. Exactly one agent holds it; only the holder may act, write to
the case file and send a note. When it is done it *proposes* a hand-off (to, intent, message). The guard
layer approves or redirects that proposal, and LangGraph moves the baton to the approved node.

Notes are the agents' communication channel (from / to / body /
in_reply_to / expects_action / resolution). A note travels with the baton, and the receiver sees every
unresolved note addressed to it at the start of its turn.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Optional

from pydantic import BaseModel, ConfigDict, Field

from invoice_agents.controls.validation import ValidationContext
from invoice_agents.domain.models import CritiqueRound, ExtractionResult, PaymentResult, ValidationReport


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


class Handoff(BaseModel):
    to: str = Field(description="id of the agent (or 'done' / 'human') to pass the baton to")
    intent: str = Field(description="edge label, e.g. 'validated', 're_extract', 'review', 'objection', 'question'")
    message: str = Field(description="note for the receiver: what you did, what they should look at")


class Note(BaseModel):
    model_config = ConfigDict(populate_by_name=True)
    id: int
    sender: str = Field(alias="from")
    to: str
    intent: str
    body: str
    in_reply_to: Optional[int] = None
    expects_action: bool = True
    resolution: Optional[str] = None      # acted | closed
    ts: str = Field(default_factory=now)


class GuardDecision(BaseModel):
    allowed: bool
    reason: str
    proposed: Optional[Handoff] = None
    final_to: str
    final_intent: str


class Hop(BaseModel):
    seq: int
    agent: str
    role: str
    title: str
    started_at: str
    ms: int = 0
    summary: str = ""
    handoff: Optional[Handoff] = None
    guard: Optional[GuardDecision] = None
    recalled: int = 0
    retained: list[str] = Field(default_factory=list)
    llm_calls: list[dict] = Field(default_factory=list)
    detail: dict[str, Any] = Field(default_factory=dict)


class CaseFile(BaseModel):
    """Everything agents know about the invoice. Only the baton holder writes to it."""
    path: str
    source_file: str
    raw_text: str = ""
    extraction: Optional[ExtractionResult] = None
    report: Optional[ValidationReport] = None
    ctx: Optional[ValidationContext] = None
    decision: Optional[str] = None            # approver's current decision
    reasoning: str = ""
    decision_version: int = 0                 # bumps each time the approver revises
    ceiling: Optional[str] = None
    ceiling_reasons: list[str] = Field(default_factory=list)
    audit_rounds: list[CritiqueRound] = Field(default_factory=list)
    audit_signed_version: int = -1            # decision_version the auditor signed off
    payment: Optional[PaymentResult] = None
    final_decision: Optional[str] = None
    recorded: bool = False

    @property
    def audit_signed(self) -> bool:
        return self.audit_signed_version == self.decision_version and self.decision is not None


class Baton(BaseModel):
    run_id: str
    holder: Optional[str] = None
    hops: int = 0
    trail: list[Hop] = Field(default_factory=list)
    notes: list[Note] = Field(default_factory=list)
    turns: dict[str, int] = Field(default_factory=dict)
    edge_uses: dict[str, int] = Field(default_factory=dict)
    status: str = "running"                   # running | done | human | error
    error: Optional[str] = None

    def inbox(self, agent: str) -> list[Note]:
        return [n for n in self.notes if n.to == agent and n.resolution is None]


class WikiEntry(BaseModel):
    section: str = Field(description="'vendors' (title = the vendor's name) or 'precedents' (title = a short name for the situation)")
    title: str
    entry: str = Field(description="markdown to append: durable, useful knowledge for future invoices (not a run log)")


class AgentTurn(BaseModel):
    """What a role implementation returns to the orchestrator."""
    summary: str
    handoff: Handoff
    remember: list[str] = Field(default_factory=list)
    wiki: Optional[WikiEntry] = None
    detail: dict[str, Any] = Field(default_factory=dict)
