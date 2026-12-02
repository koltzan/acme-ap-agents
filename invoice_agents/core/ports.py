"""Abstractions the core depends on (dependency inversion).

Agents and the orchestrator depend on these small interfaces, never on a concrete bank, UI or log sink.
Concrete adapters live elsewhere: `infra.bank.mock_payment`, the CLI's live renderer, the API's event stream.
The LLM interface lives with its providers in `invoice_agents.llm.base`.
"""
from __future__ import annotations

from typing import Protocol


class PaymentGateway(Protocol):
    """Moves money. Returns {"status": "success"} or an error payload; may raise."""

    def __call__(self, payee: str, amount: float) -> dict: ...


class EventListener(Protocol):
    """Receives every run event as it happens (CLI live view, tests)."""

    def __call__(self, event: dict) -> None: ...
