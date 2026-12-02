"""Null provider: used when no API key is configured."""
from __future__ import annotations

from typing import Any

from invoice_agents.llm.base import LLMCall, LLMUnavailable


class OfflineLLM:
    """Stand-in used when no API key is configured. Every call raises, so cases go to the human queue."""

    available = False
    model = "offline-rules"

    def __init__(self):
        self.calls: list[LLMCall] = []

    def structured(self, **_: Any):
        raise LLMUnavailable("offline mode")

    def run_tools(self, **_: Any):
        raise LLMUnavailable("offline mode")
