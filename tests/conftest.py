from __future__ import annotations

import sys
from collections import defaultdict, deque
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from invoice_agents.infra.db import init_db  # noqa: E402
from invoice_agents.llm import LLMCall, OfflineLLM  # noqa: E402
from invoice_agents.orchestration.orchestrator import Orchestrator  # noqa: E402

INVOICES = ROOT / "data" / "invoices"


class ScriptedLLM:
    """Deterministic fake for the LLM protocol: returns queued payloads per agent id."""

    available = True
    model = "scripted-fake"

    def __init__(self, script: dict[str, list[dict]]):
        self.queues = defaultdict(deque, {k: deque(v) for k, v in script.items()})
        self.calls: list[LLMCall] = []
        self.prompts: list[tuple[str, str]] = []

    def _next(self, agent, schema, user):
        self.prompts.append((agent, user))
        self.calls.append(LLMCall(agent, schema.__name__, 1, True))
        if not self.queues[agent]:
            from invoice_agents.llm import LLMUnavailable
            raise LLMUnavailable(f"no scripted response for {agent}")
        return schema.model_validate(self.queues[agent].popleft())

    def structured(self, *, agent, system, user, schema, max_attempts=3, images=None):
        return self._next(agent, schema, user)

    def run_tools(self, *, agent, system, user, tools, schema, max_steps=6):
        return self._next(agent, schema, user)


@pytest.fixture
def db(tmp_path) -> Path:
    p = tmp_path / "test.db"
    init_db(p, reset=True)
    return p


@pytest.fixture
def paid():
    return []


@pytest.fixture
def offline(db, paid) -> Orchestrator:
    return Orchestrator(db_path=db, llm=OfflineLLM(), pay_fn=lambda v, a: paid.append((v, a)) or {"status": "success"})


def scripted(db, script, paid=None) -> Orchestrator:
    paid = paid if paid is not None else []
    return Orchestrator(db_path=db, llm=ScriptedLLM(script), pay_fn=lambda v, a: paid.append((v, a)) or {"status": "success"})
