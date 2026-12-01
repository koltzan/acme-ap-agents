"""Baton-passing orchestrator, compiled to a LangGraph state machine from the directive graph.

How the pieces fit:
  * The directive graph (workflow.py) is data. On every run we compile it into a LangGraph StateGraph:
    one node per agent + two terminals (done, human). Each node's `destinations` are exactly the
    targets of its enabled edges, so LangGraph's own topology mirrors the business-editable graph.
  * Each node is a *baton turn*: recall memory -> run the role -> propose a hand-off -> guard -> return
    `Command(goto=<approved target>)`. LangGraph moves the baton; it never sees an unapproved transition.
  * The guard layer (guards.py) sits between "the agent proposes" and "LangGraph executes". It enforces
    the edge whitelist, per-edge budgets, per-agent turn budgets, the run's hop budget, the policy-ceiling
    clamp and (inside treasury) the payment gate. Redirects are logged as events, never silent.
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

from .agents.approval import RANK
from .agents.payment import mock_payment
from .baton import Baton, CaseFile, GuardDecision, Handoff, Hop, Note, now
from .config import SETTINGS, Policy
from .db import Repository
from .guards import check_handoff
from .llm import LLM, make_llm
from .logging_utils import get_logger, run_id_var
from .memory import MemoryStore, render_recall
from .wiki import Wiki, WikiPermissionError, render_wiki_context, slugify
from .models import Decision
from .roles import ROLE_IMPL, TurnContext, record_outcome
from .runs import RunStore
from .workflow import TERMINALS, DirectiveGraph, DirectiveStore, render_markdown

log = get_logger("orchestrator")
Listener = Callable[[dict], None]
FALLBACK_INTENTS = {"intake": ["extracted"], "validator": ["validated"], "approver": ["review"], "auditor": ["signed_off"],
                    "treasury": ["hold", "closed"]}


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

    def __init__(self, *, repo: Optional[Repository] = None, llm: Optional[LLM] = None,
                 policy: Policy = SETTINGS.policy, pay_fn=mock_payment, listener: Optional[Listener] = None,
                 db_path: Optional[Path] = None):
        path = db_path or (repo.path if repo else SETTINGS.db_path)
        self.repo = repo or Repository(path)
        self.memory = MemoryStore(path)
        self.wiki = Wiki(path)
        self.directives = DirectiveStore(path)
        self.runs = RunStore(path)
        self._llm = llm
        self._llms: dict[str, LLM] = {}
        self.policy, self.pay_fn, self.listener = policy, pay_fn, listener

    # -- LLM per agent (a node may override the model) ---------------------------------------------
    def llm_for(self, model: Optional[str]) -> LLM:
        if self._llm is not None:
            return self._llm
        key = model or "default"
        if key not in self._llms:
            self._llms[key] = make_llm(model=model)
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
            g.add_node(node.id, self._turn(graph, graph_md, node.id, run_id), destinations=dests)
        g.add_node("done", self._terminal("done", run_id))
        g.add_node("human", self._terminal("human", run_id))
        g.add_edge(START, graph.entry)
        g.add_edge("done", END)
        g.add_edge("human", END)
        return g.compile()

    def _emit(self, run_id: str, type: str, agent: Optional[str] = None, **data) -> None:
        ev = self.runs.event(run_id, type, agent, **data)
        log.info(type, agent=agent, **{k: v for k, v in data.items() if isinstance(v, (str, int, float, bool))})
        if self.listener:
            self.listener(ev)

    def _turn(self, graph: DirectiveGraph, graph_md: str, node_id: str, run_id: str):
        node = graph.node(node_id)

        def turn(state: State) -> Command:
            baton, case = state["baton"], state["case"]
            t0, started = time.perf_counter(), now()
            baton.holder = node_id
            baton.turns[node_id] = baton.turns.get(node_id, 0) + 1
            inbox = baton.inbox(node_id)
            self._emit(run_id, "baton_received", node_id, turn=baton.turns[node_id], notes=[n.id for n in inbox])

            llm = self.llm_for(node.model)
            calls_before = len(llm.calls)
            memory_block, recalled = "", 0
            if node.memory and node.role != "intake":   # intake reads the document only
                inv = case.extraction.invoice if case.extraction else None
                q = " ".join(filter(None, [inv.vendor if inv else Path(case.source_file).stem,
                                           *(li.item for li in (inv.line_items if inv else []))]))
                rec = self.memory.recall(agent=node_id, query=q, vendor=inv.vendor if inv else None)
                recalled = sum(len(v) for v in rec.values())
                memory_block = render_recall(rec)
                self._emit(run_id, "memory_recalled", node_id, count=recalled,
                           memories=[m["content"] for m in rec["memories"]][:6], entities=[e["name"] for e in rec["entities"]])

            wiki_block = ""
            if node.wiki and node.role not in ("treasury", "intake"):
                pages = self._wiki_pages(case)
                wiki_block = render_wiki_context(pages)
                self._emit(run_id, "wiki_read", node_id, pages=[{"slug": p["slug"], "title": p["title"]} for p in pages])

            tc = TurnContext(node=node, graph=graph, graph_md=graph_md, case=case, baton=baton, inbox=inbox, memory_block=memory_block,
                             llm=llm, repo=self.repo, memory=self.memory, wiki=self.wiki, wiki_block=wiki_block, policy=self.policy,
                             pay_fn=self.pay_fn, edges=graph.out_edges(node_id))
            try:
                result = ROLE_IMPL[node.role](tc)
            except Exception as exc:  # an agent crash parks the case for a human, never pays
                log.error("agent_failed", agent=node_id, error=repr(exc))
                self._emit(run_id, "agent_error", node_id, error=str(exc)[:300])
                baton.error = f"{node_id} failed: {exc}"
                return Command(goto="human", update={"baton": baton, "case": case})

            for n in inbox:          # the holder has acted on everything addressed to it
                n.resolution = "acted"

            # Guardrail: clamp any decision to the hard-policy ceiling before it can travel further.
            if case.decision and case.ceiling and RANK[Decision(case.decision)] > RANK[Decision(case.ceiling)]:
                self._emit(run_id, "guard_clamp", node_id, proposed=case.decision, ceiling=case.ceiling, reasons=case.ceiling_reasons)
                case.reasoning = f"[Clamped by policy from '{case.decision}' to '{case.ceiling}'.] {case.reasoning}"
                case.decision = case.ceiling
                case.decision_version += 1

            # Memory: an agent may only retain into its own bank.
            retained = []
            if node.memory:
                inv = case.extraction.invoice if case.extraction else None
                for fact in result.remember[:2]:
                    self.memory.write(actor=node_id, bank_id=node_id, kind="memory_units",
                                         payload={"content": fact[:600], "tags": [f"vendor:{inv.vendor}" if inv and inv.vendor else "vendor:unknown", run_id],
                                                  "source": f"run:{run_id}"})
                    retained.append(fact[:600])
                if retained:
                    self._emit(run_id, "memory_retained", node_id, facts=retained)

            # Wiki: one append per turn, only to agent-writable sections (enforced by Wiki.agent_append).
            if result.wiki and (node.wiki or node.role == "treasury"):
                try:
                    slug = self.wiki.agent_append(agent=node_id, section=result.wiki.section, title=result.wiki.title,
                                                  entry=result.wiki.entry, run_id=run_id)
                    self._emit(run_id, "wiki_written", node_id, slug=slug, section=result.wiki.section, title=result.wiki.title,
                               entry=result.wiki.entry[:400])
                except (WikiPermissionError, ValueError) as exc:
                    self._emit(run_id, "guard_wiki_blocked", node_id, reason=str(exc), section=result.wiki.section)

            gd = self._guard(graph, node, result.handoff, baton)
            self._emit(run_id, "guard_pass" if gd.allowed else "guard_redirect", node_id, reason=gd.reason,
                       proposed=result.handoff.model_dump(), final={"to": gd.final_to, "intent": gd.final_intent})
            baton.hops += 1
            key = f"{node_id}>{gd.final_to}:{gd.final_intent}"
            baton.edge_uses[key] = baton.edge_uses.get(key, 0) + 1
            reply_to = next((n.id for n in reversed(inbox)), None)
            note = Note(id=len(baton.notes) + 1, sender=node_id, to=gd.final_to, intent=gd.final_intent,
                        body=result.handoff.message or result.summary, in_reply_to=reply_to,
                        expects_action=gd.final_to not in TERMINALS)
            baton.notes.append(note)
            hop = Hop(seq=len(baton.trail) + 1, agent=node_id, role=node.role, title=node.title, started_at=started,
                      ms=int((time.perf_counter() - t0) * 1000), summary=result.summary, handoff=result.handoff, guard=gd,
                      recalled=recalled, retained=retained, llm_calls=[c.__dict__ for c in llm.calls[calls_before:]], detail=result.detail)
            baton.trail.append(hop)
            self._emit(run_id, "baton_passed", node_id, to=gd.final_to, intent=gd.final_intent, note=note.model_dump(by_alias=True),
                       summary=result.summary, ms=hop.ms, llm_calls=len(hop.llm_calls), detail=result.detail)
            return Command(goto=gd.final_to, update={"baton": baton, "case": case})

        return turn

    def _wiki_pages(self, case: CaseFile) -> list[dict]:
        """Vendor dossier first (if any), then the best full-text matches for this case."""
        inv = case.extraction.invoice if case.extraction else None
        out, seen = [], set()
        if inv and inv.vendor:
            p = self.wiki.get(f"vendors/{slugify(inv.vendor)}")
            if p:
                out.append(p)
                seen.add(p["slug"])
        terms = [inv.vendor or "", *(li.item for li in inv.line_items)] if inv else [Path(case.source_file).stem]
        if case.report:
            terms += [f.code.replace("_", " ") for f in case.report.findings if f.severity.value != "info"]
        for hit in self.wiki.search(" ".join(terms), limit=4):
            if hit["slug"] not in seen and len(out) < 3:
                page = self.wiki.get(hit["slug"])
                if page:
                    out.append(page)
                    seen.add(hit["slug"])
        return out

    def _guard(self, graph: DirectiveGraph, node, proposed: Handoff, baton: Baton) -> GuardDecision:
        args = dict(hops=baton.hops, edge_uses=baton.edge_uses, turns=baton.turns)
        ok, reason = check_handoff(graph, source=node.id, target=proposed.to, intent=proposed.intent, **args)
        if ok:
            return GuardDecision(allowed=True, reason=reason, proposed=proposed, final_to=proposed.to, final_intent=proposed.intent)
        for intent in FALLBACK_INTENTS.get(node.role, []) + [e.label for e in graph.out_edges(node.id)]:
            for e in graph.out_edges(node.id):
                if e.label == intent and check_handoff(graph, source=node.id, target=e.target, intent=e.label, **args)[0]:
                    return GuardDecision(allowed=False, reason=f"{reason}; redirected along '{e.label}'", proposed=proposed,
                                         final_to=e.target, final_intent=e.label)
        return GuardDecision(allowed=False, reason=f"{reason}; no permitted route left, parking with a human", proposed=proposed,
                             final_to="human", final_intent="hold")

    def _terminal(self, name: str, run_id: str):
        def terminal(state: State) -> dict:
            baton, case = state["baton"], state["case"]
            if not case.recorded and case.extraction:   # baton reached a human without treasury recording it
                record_outcome(self.repo, self.memory, case, "escalated", 0.0)
            baton.status, baton.holder = name, None
            self._emit(run_id, "run_closed", None, terminal=name, decision=case.final_decision)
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
            self._emit(run_id, "run_started", None, file=path.name, graph_version=version, llm=self.model_label, entry=graph.entry)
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
                self._emit(run_id, "run_error", None, error=str(exc)[:300])
            ms = int((time.perf_counter() - t0) * 1000)
            decision = case.final_decision if baton.status != "error" else "error"
            res = RunResult(run_id=run_id, source_file=path.name, status=baton.status, decision=decision, llm_model=self.model_label,
                            graph_version=version, baton=baton, case=case, duration_ms=ms)
            inv = case.extraction.invoice if case.extraction else None
            self._emit(run_id, "run_finished", None, status=baton.status, decision=decision, ms=ms)
            self.runs.finish(run_id, status=baton.status, decision=decision, invoice_number=inv.invoice_number if inv else None,
                             vendor=inv.vendor if inv else None, amount_usd=case.ctx.amount_due_usd if case.ctx else None,
                             hops=baton.hops, duration_ms=ms, result=res.model_dump(mode="json", by_alias=True))
            run_id_var.reset(token)
            return res
