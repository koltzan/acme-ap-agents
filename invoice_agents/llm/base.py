"""LLM gateway contracts shared by every provider.

`LLM` is the one interface agents depend on (dependency inversion): structured output with self-correction,
a tool-use loop, and optional image input. Providers live in their own modules and are picked by `factory.make_llm`.

An LLM is required: the agents reason with it on every turn. If it is unreachable or no key is configured, the
agent's turn fails and the orchestrator parks the case in the human queue. Nothing falls back to rules.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Callable, Optional, Protocol, Type, TypeVar

from pydantic import BaseModel

T = TypeVar("T", bound=BaseModel)


@dataclass
class LLMCall:
    agent: str
    purpose: str
    latency_ms: int
    ok: bool
    prompt_tokens: int = 0
    completion_tokens: int = 0
    error: Optional[str] = None


@dataclass
class Tool:
    name: str
    description: str
    parameters: dict
    fn: Callable[..., Any]

    def spec(self) -> dict:
        return {"type": "function", "function": {"name": self.name, "description": self.description, "parameters": self.parameters}}


class LLM(Protocol):
    available: bool
    model: str
    calls: list[LLMCall]

    def structured(self, *, agent: str, system: str, user: str, schema: Type[T], max_attempts: int = 3, images: Optional[list[str]] = None) -> T: ...

    def run_tools(self, *, agent: str, system: str, user: str, tools: list[Tool], schema: Type[T], max_steps: int = 6) -> T: ...


class LLMUnavailable(RuntimeError):
    pass


def schema_hint(schema: Type[BaseModel]) -> str:
    return json.dumps(schema.model_json_schema(), indent=None)


def extract_json(text: str) -> str:
    text = text.strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[1].rsplit("```", 1)[0]
    start, end = text.find("{"), text.rfind("}")
    return text[start : end + 1] if start != -1 and end != -1 else text
