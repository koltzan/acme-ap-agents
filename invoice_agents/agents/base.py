"""What every agent shares: the turn context it receives, and the contract it implements.

An agent gets a TurnContext (its directive, the rendered directive graph, its memory recall, the notes
addressed to it, the hand-offs it may make, plus the services it can call) and returns an AgentTurn:
a summary, a *proposed* hand-off and up to two facts to remember. Nothing an agent returns can move money or
skip a gate: the orchestrator's guards and the payment gate decide that.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import date
from typing import ClassVar

from invoice_agents.core.config import Policy
from invoice_agents.core.ports import PaymentGateway
from invoice_agents.infra.db import Repository
from invoice_agents.knowledge.memory import MemoryStore
from invoice_agents.knowledge.wiki import Wiki
from invoice_agents.llm import LLM
from invoice_agents.orchestration.baton import AgentTurn, Baton, CaseFile, Handoff, Note
from invoice_agents.orchestration.workflow import AgentNode, DirectiveGraph, Edge

DATE_NOTE = ("Use it to read dates correctly (an invoice dated earlier this year is not future-dated). Invoices can reach AP long "
             "after issue: age or being past due is never a risk signal or a reason to escalate by itself. The date controls "
             "(due before issue, very short terms, terms mismatch) already judge the dates that matter.")


@dataclass(frozen=True)
class AgentServices:
    """Long-lived dependencies, built once by the orchestrator and injected into every turn."""
    repo: Repository
    memory: MemoryStore
    wiki: Wiki
    policy: Policy
    payments: PaymentGateway


@dataclass
class TurnContext:
    """Everything one agent sees during one turn."""
    node: AgentNode
    graph: DirectiveGraph
    graph_md: str
    case: CaseFile
    baton: Baton
    inbox: list[Note]
    llm: LLM
    services: AgentServices
    memory_block: str = ""
    recalled: int = 0          # how many memories were recalled into memory_block
    wiki_block: str = ""
    edges: list[Edge] = field(default_factory=list)

    def prompt_context(self) -> str:
        notes = "\n".join(f"- [#{n.id} from {n.sender}, intent {n.intent}] {n.body}" for n in self.inbox) or "(none)"
        allowed = "\n".join(f"- to=\"{e.target}\" intent=\"{e.label}\": {e.description}" for e in self.edges) or "(none)"
        return (f"Today's date: {date.today().isoformat()}. {DATE_NOTE}\n\n## Your standing directive ({self.node.title})\n{self.node.instruction}\n\n"
                f"{self.graph_md}\n\n{self.memory_block}\n\n{self.wiki_block}\n\n"
                f"## Notes handed to you with the baton\n{notes}\n\n## Hand-offs you may make (pick exactly one)\n{allowed}")

    def document_only_context(self) -> str:
        """Intake reads the document, nothing else: memory/wiki about OTHER invoices must not leak into extraction."""
        notes = "\n".join(f"- [#{n.id} from {n.sender}] {n.body}" for n in self.inbox) or "(none)"
        return f"Today's date: {date.today().isoformat()}\n\n## Your standing directive ({self.node.title})\n{self.node.instruction}\n\n## Notes handed to you with the baton\n{notes}"

    def default(self, *intents: str) -> Handoff:
        """The first allowed hand-off matching one of `intents`, else the first allowed edge, else a human."""
        for want in intents:
            for e in self.edges:
                if e.label == want:
                    return Handoff(to=e.target, intent=e.label, message="")
        e = self.edges[0] if self.edges else None
        return Handoff(to=e.target if e else "human", intent=e.label if e else "hold", message="")


class AgentRole(ABC):
    """The contract every agent implements. Subclasses declare their own needs, so the orchestrator never
    has to special-case a role by name (open/closed: a new role is a new module, registered with @register)."""

    name: ClassVar[str]
    fallback_intents: ClassVar[tuple[str, ...]] = ()   # where the guard reroutes a refused hand-off first
    reads_memory: ClassVar[bool] = True                 # inject memory recall into the prompt (if the node allows memory)
    reads_wiki: ClassVar[bool] = True                   # inject relevant wiki pages (if the node allows the wiki)
    always_writes_wiki: ClassVar[bool] = False          # a system role that records outcomes whatever the node setting

    @abstractmethod
    def run(self, tc: TurnContext) -> AgentTurn:
        """Do this agent's job for one turn and propose a hand-off."""


# -- prompt helpers shared by several agents ----------------------------------------------------------
def invoice_brief(case: CaseFile) -> str:
    inv = case.extraction.invoice
    return f"Invoice: {inv.model_dump_json()}\nAmount payable (USD): {case.ctx.amount_due_usd if case.ctx else None}"


def findings_text(case: CaseFile) -> str:
    if not case.report:
        return "(not validated)"
    return "\n".join(f"- [{f.severity.value}] {f.code}: {f.message}" for f in case.report.findings) or "- none"


def money(x) -> str:
    return "n/a" if x is None else f"${x:,.2f}"
