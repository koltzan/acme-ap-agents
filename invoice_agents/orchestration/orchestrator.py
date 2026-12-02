"""Baton-passing orchestrator, compiled to a LangGraph state machine from the directive graph.

How the pieces fit:
  * The directive graph (workflow.py) is data. On every run it is compiled into a LangGraph StateGraph:
    one node per agent plus two terminals (done, human). Each node's `destinations` are exactly the
    targets of its enabled edges, so LangGraph's own topology mirrors the business-editable graph.
  * Each node is a *baton turn*: recall (knowledge.py) -> run the agent (agents/) -> clamp to policy ->
    retain what it learned -> route its proposed hand-off (routing.py) -> return `Command(goto=<approved target>)`.
    LangGraph moves the baton; it never sees an unapproved transition.
  * Every step is published through the EventBus (events.py): run log, structured log, live listener.

The orchestrator depends on abstractions it is given (LLM factory, payment gateway, listener, stores), so tests
and the API wire in fakes or real adapters without touching this file.
"""
from __future__ import annotations

import threading
import time
import uuid
from pathlib import Path
from typing import Callable, Optional, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.types import Command
from pydantic import BaseModel

from invoice_agents.agents import AgentServices, TurnContext, get_role
from invoice_agents.controls.policy import RANK
from invoice_agents.core.config import SETTINGS, Policy
from invoice_agents.core.observability import get_logger, run_id_var
from invoice_agents.core.ports import EventListener, PaymentGateway
from invoice_agents.domain.models import Decision
from invoice_agents.infra.bank import mock_payment
from invoice_agents.infra.db import Repository
from invoice_agents.infra.runs import RunStore
from invoice_agents.knowledge.memory import MemoryStore
from invoice_agents.knowledge.wiki import Wiki, WikiPermissionError
from invoice_agents.llm import LLM, make_llm
from invoice_agents.orchestration.baton import AgentTurn, Baton, CaseFile, Hop, Note, now
from invoice_agents.orchestration.events import EventBus
from invoice_agents.orchestration.knowledge import KnowledgeBroker
from invoice_agents.orchestration.outcomes import record_outcome
from invoice_agents.orchestration.routing import route
from invoice_agents.orchestration.workflow import TERMINALS, AgentNode, DirectiveGraph, DirectiveStore, render_markdown

log = get_logger("orchestrator")


class State(TypedDict, total=False):
    baton: Baton
    case: CaseFile


class RunResult(BaseModel):
    run_id: str
    source_file: str
    status: str
    decision: Optional[str]
    llm_model: str
    graph_version: int
    baton: Baton
    case: CaseFile
    duration_ms: int

    def summary(self) -> dict:
        inv = self.case.extraction.invoice if self.case.extraction else None
        return {"run_id": self.run_id, "source_file": self.source_file, "status": self.status, "decision": self.decision,
                "invoice_number": inv.invoice_number if inv else None, "vendor": inv.vendor if inv else None,
                "amount_usd": self.case.ctx.amount_due_usd if self.case.ctx else None, "hops": self.baton.hops}


class Orchestrator:
    _lock = threading.Lock()   # one baton in flight at a time: keeps the ledger and duplicate checks consistent

    def __init__(self, *, db_path: Optional[Path] = None, repo: Optional[Repository] = None, memory: Optional[MemoryStore] = None,
                 wiki: Optional[Wiki] = None, directives: Optional[DirectiveStore] = None, runs: Optional[RunStore] = None,
                 llm: Optional[LLM] = None, llm_factory: Callable[[Optional[str]], LLM] = make_llm,
                 policy: Policy = SETTINGS.policy, pay_fn: PaymentGateway = mock_payment, listener: Optional[EventListener] = None):
        """Every collaborator can be injected; anything not given is built on the SQLite file at `db_path`."""
        path = db_path or (repo.path if repo else SETTINGS.db_path)
        self.repo = repo or Repository(path)
        self.memory = memory or MemoryStore(path)
        self.wiki = wiki or Wiki(path)
        self.directives = directives or DirectiveStore(path)
        self.runs = runs or RunStore(path)
        self.policy, self.pay_fn = policy, pay_fn
        self.events = EventBus(self.runs, listener, audit=self.repo.audit)
        self.knowledge = KnowledgeBroker(self.memory, self.wiki)
        self.services = AgentServices(repo=self.repo, memory=self.memory, wiki=self.wiki, policy=policy, payments=pay_fn)
        self._llm, self._llm_factory = llm, llm_factory
        self._llms: dict[str, LLM] = {}

    @property
    def listener(self) -> Optional[EventListener]:
        return self.events.listener

    # -- LLM per agent (a node may override the model) ---------------------------------------------
    def llm_for(self, model: Optional[str]) -> LLM:
        if self._llm is not None:
            return self._llm
        key = model or "default"
        if key not in self._llms:
            self._llms[key] = self._llm_factory(model)
        return self._llms[key]

    def reset_llms(self) -> None:
        """Drop cached clients so a new API key / default model takes effect on the next agent turn."""
        self._llms.clear()

    @property
    def model_label(self) -> str:
        llm = self.llm_for(None)
        return llm.model if llm.available else "no-llm-configured"

    # -- compile the directive graph into LangGraph ---------------------------------------------------
    def compile(self, graph: DirectiveGraph, version: int, run_id: str):
        g = StateGraph(State)
        graph_md = render_markdown(graph, version)
        for node in graph.nodes:
            dests = tuple(sorted({e.target for e in graph.out_edges(node.id)} | {"human"}))
            g.add_node(node.id, self._turn(graph, graph_md, node, run_id), destinations=dests)
        g.add_node("done", self._terminal("done", run_id))
        g.add_node("human", self._terminal("human", run_id))
        g.add_edge(START, graph.entry)
        g.add_edge("done", END)
        g.add_edge("human", END)
        return g.compile()

    def _turn(self, graph: DirectiveGraph, graph_md: str, node: AgentNode, run_id: str):
        emit = self.events.emit

        def turn(state: State) -> Command:
            baton, case = state["baton"], state["case"]
            t0, started = time.perf_counter(), now()
            baton.holder = node.id
            baton.turns[node.id] = baton.turns.get(node.id, 0) + 1
            inbox = baton.inbox(node.id)
            emit(run_id, "baton_received", node.id, turn=baton.turns[node.id], notes=[n.id for n in inbox])

            llm = self.llm_for(node.model)
            calls_before = len(llm.calls)
            try:
                role = get_role(node.role)
                tc = self._context(graph, graph_md, node, role, baton, case, inbox, llm, run_id)
                result = role.run(tc)
            except Exception as exc:  # an agent crash parks the case for a human, never pays
                log.error("agent_failed", agent=node.id, error=repr(exc))
                emit(run_id, "agent_error", node.id, error=str(exc)[:300])
                baton.error = f"{node.id} failed: {exc}"
                return Command(goto="human", update={"baton": baton, "case": case})

            for n in inbox:          # the holder has acted on everything addressed to it
                n.resolution = "acted"
            self._clamp_to_policy(case, node.id, run_id)
            retained = self._learn(node, role, case, result, run_id)

            gd = route(graph, node, result.handoff, baton, role.fallback_intents)
            emit(run_id, "guard_pass" if gd.allowed else "guard_redirect", node.id, reason=gd.reason,
                 proposed=result.handoff.model_dump(), final={"to": gd.final_to, "intent": gd.final_intent})
            baton.hops += 1
            key = f"{node.id}>{gd.final_to}:{gd.final_intent}"
            baton.edge_uses[key] = baton.edge_uses.get(key, 0) + 1
            reply_to = next((n.id for n in reversed(inbox)), None)
            note = Note(id=len(baton.notes) + 1, sender=node.id, to=gd.final_to, intent=gd.final_intent,
                        body=result.handoff.message or result.summary, in_reply_to=reply_to, expects_action=gd.final_to not in TERMINALS)
            baton.notes.append(note)
            hop = Hop(seq=len(baton.trail) + 1, agent=node.id, role=node.role, title=node.title, started_at=started,
                      ms=int((time.perf_counter() - t0) * 1000), summary=result.summary, handoff=result.handoff, guard=gd,
                      recalled=tc.recalled, retained=retained, llm_calls=[c.__dict__ for c in llm.calls[calls_before:]], detail=result.detail)
            baton.trail.append(hop)
            emit(run_id, "baton_passed", node.id, to=gd.final_to, intent=gd.final_intent, note=note.model_dump(by_alias=True),
                 summary=result.summary, ms=hop.ms, llm_calls=len(hop.llm_calls), detail=result.detail)
            return Command(goto=gd.final_to, update={"baton": baton, "case": case})

        return turn

    def _context(self, graph, graph_md, node: AgentNode, role, baton: Baton, case: CaseFile, inbox, llm: LLM, run_id: str) -> TurnContext:
        """Build what the agent sees: memory recall and wiki pages only if both the node and the role allow it."""
        tc = TurnContext(node=node, graph=graph, graph_md=graph_md, case=case, baton=baton, inbox=inbox, llm=llm,
                         services=self.services, edges=graph.out_edges(node.id))
        if node.memory and role.reads_memory:
            rec = self.knowledge.recall(node.id, case)
            tc.memory_block, tc.recalled = rec.block, rec.count
            self.events.emit(run_id, "memory_recalled", node.id, count=rec.count, memories=rec.memories, entities=rec.entities)
        if node.wiki and role.reads_wiki:
            pages = self.knowledge.wiki_pages(case)
            tc.wiki_block = self.knowledge.render_wiki(pages)
            self.events.emit(run_id, "wiki_read", node.id, pages=[{"slug": p["slug"], "title": p["title"]} for p in pages])
        return tc

    def _clamp_to_policy(self, case: CaseFile, agent: str, run_id: str) -> None:
        """Guardrail: no decision may travel further above the hard-policy ceiling."""
        if case.decision and case.ceiling and RANK[Decision(case.decision)] > RANK[Decision(case.ceiling)]:
            self.events.emit(run_id, "guard_clamp", agent, proposed=case.decision, ceiling=case.ceiling, reasons=case.ceiling_reasons)
            case.reasoning = f"[Clamped by policy from '{case.decision}' to '{case.ceiling}'.] {case.reasoning}"
            case.decision = case.ceiling
            case.decision_version += 1

    def _learn(self, node: AgentNode, role, case: CaseFile, result: AgentTurn, run_id: str) -> list[str]:
        """Keep what the agent chose to remember (own bank only) and at most one wiki append."""
        retained = self.knowledge.retain(node.id, case, result.remember, run_id) if node.memory else []
        if retained:
            self.events.emit(run_id, "memory_retained", node.id, facts=retained)
        if result.wiki and (node.wiki or role.always_writes_wiki):
            try:
                slug = self.knowledge.append_wiki(node.id, result.wiki, run_id)
                self.events.emit(run_id, "wiki_written", node.id, slug=slug, section=result.wiki.section, title=result.wiki.title,
                                 entry=result.wiki.entry[:400])
            except (WikiPermissionError, ValueError) as exc:
                self.events.emit(run_id, "guard_wiki_blocked", node.id, reason=str(exc), section=result.wiki.section)
        return retained

    def _terminal(self, name: str, run_id: str):
        def terminal(state: State) -> dict:
            baton, case = state["baton"], state["case"]
            if not case.recorded and case.extraction:   # the baton reached a human without treasury recording it
                record_outcome(self.repo, self.memory, case, "escalated", 0.0)
            baton.status, baton.holder = name, None
            self.events.emit(run_id, "run_closed", None, terminal=name, decision=case.final_decision)
            return {"baton": baton, "case": case}
        return terminal

    # -- public -----------------------------------------------------------------------------------
    def process(self, path: str | Path, batch_id: Optional[str] = None, run_id: Optional[str] = None) -> RunResult:
        path = Path(path)
        run_id = run_id or uuid.uuid4().hex[:10]
        token = run_id_var.set(run_id)
        self.runs.start(run_id, source_file=path.name, llm_model=self.model_label, graph_version=0, batch_id=batch_id)  # visible as queued
        with self._lock:
            version, graph, _ = self.directives.get()
            self.runs.mark_running(run_id, graph_version=version)
            self.events.emit(run_id, "run_started", None, file=path.name, graph_version=version, llm=self.model_label, entry=graph.entry)
            baton, case = Baton(run_id=run_id), CaseFile(path=str(path), source_file=path.name)
            t0 = time.perf_counter()
            try:
                if not path.exists():
                    raise FileNotFoundError(f"File not found: {path}")
                final = self.compile(graph, version, run_id).invoke({"baton": baton, "case": case}, {"recursion_limit": graph.max_hops * 2 + 10})
                baton, case = final["baton"], final["case"]
            except Exception as exc:
                log.error("run_failed", error=repr(exc))
                baton.status, baton.error = "error", str(exc)
                self.events.emit(run_id, "run_error", None, error=str(exc)[:300])
            ms = int((time.perf_counter() - t0) * 1000)
            decision = case.final_decision if baton.status != "error" else "error"
            res = RunResult(run_id=run_id, source_file=path.name, status=baton.status, decision=decision, llm_model=self.model_label,
                            graph_version=version, baton=baton, case=case, duration_ms=ms)
            inv = case.extraction.invoice if case.extraction else None
            self.events.emit(run_id, "run_finished", None, status=baton.status, decision=decision, ms=ms)
            self.runs.finish(run_id, status=baton.status, decision=decision, invoice_number=inv.invoice_number if inv else None,
                             vendor=inv.vendor if inv else None, amount_usd=case.ctx.amount_due_usd if case.ctx else None,
                             hops=baton.hops, duration_ms=ms, result=res.model_dump(mode="json", by_alias=True))
            run_id_var.reset(token)
            return res
