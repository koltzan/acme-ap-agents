"""Hand-off routing: approve an agent's proposed hand-off, or redirect it along a permitted edge.

An agent only *proposes* where the baton goes next. `route` checks the proposal against the directive graph and the
run's budgets (via `guards.check_handoff`). A refused proposal is redirected, first along the role's fallback
intents, then any permitted edge, and finally to a human. It is never obeyed and never silently dropped.
"""
from __future__ import annotations

from invoice_agents.orchestration.baton import Baton, GuardDecision, Handoff
from invoice_agents.orchestration.guards import check_handoff
from invoice_agents.orchestration.workflow import AgentNode, DirectiveGraph


def route(graph: DirectiveGraph, node: AgentNode, proposed: Handoff, baton: Baton, fallback_intents: tuple[str, ...] = ()) -> GuardDecision:
    budgets = dict(hops=baton.hops, edge_uses=baton.edge_uses, turns=baton.turns)
    ok, reason = check_handoff(graph, source=node.id, target=proposed.to, intent=proposed.intent, **budgets)
    if ok:
        return GuardDecision(allowed=True, reason=reason, proposed=proposed, final_to=proposed.to, final_intent=proposed.intent)
    edges = graph.out_edges(node.id)
    for intent in [*fallback_intents, *(e.label for e in edges)]:
        for e in edges:
            if e.label == intent and check_handoff(graph, source=node.id, target=e.target, intent=e.label, **budgets)[0]:
                return GuardDecision(allowed=False, reason=f"{reason}; redirected along '{e.label}'", proposed=proposed,
                                     final_to=e.target, final_intent=e.label)
    return GuardDecision(allowed=False, reason=f"{reason}; no permitted route left, parking with a human", proposed=proposed,
                         final_to="human", final_intent="hold")
