"""One place that publishes run events: the run's event log (UI), the structured JSON log, the append-only audit
trail (decision-relevant events only), and an optional live listener (the CLI)."""
from __future__ import annotations

from typing import Callable, Optional

from invoice_agents.core.observability import get_logger
from invoice_agents.core.ports import EventListener
from invoice_agents.infra.runs import RunStore

log = get_logger("orchestrator")

# What an auditor needs to reconstruct a decision: every hand-off, every guardrail intervention, failures and the close.
AUDITED = {"run_started", "baton_passed", "guard_redirect", "guard_clamp", "guard_wiki_blocked", "agent_error", "run_error", "run_closed"}
AuditSink = Callable[..., None]


class EventBus:
    def __init__(self, runs: RunStore, listener: Optional[EventListener] = None, audit: Optional[AuditSink] = None):
        self.runs, self.listener, self.audit = runs, listener, audit

    def emit(self, run_id: str, type: str, agent: Optional[str] = None, **data) -> dict:
        ev = self.runs.event(run_id, type, agent, **data)
        log.info(type, agent=agent, **{k: v for k, v in data.items() if isinstance(v, (str, int, float, bool))})
        if self.audit and type in AUDITED:
            self.audit(run_id=run_id, invoice_number=data.get("invoice_number"), stage=agent or "system", event=type, detail=data)
        if self.listener:
            self.listener(ev)
        return ev
