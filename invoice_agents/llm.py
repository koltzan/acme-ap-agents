"""LLM gateway.

Two providers behind one `LLM` protocol: xAI Grok (OpenAI-compatible endpoint) and Anthropic Claude (official SDK).
The model name picks the provider, so agents can even mix them. Tests inject a scripted fake.

An LLM is required: the agents reason with it on every turn. If it is unreachable or no key is configured, the
agent's turn fails and the orchestrator parks the case in the human queue. Nothing falls back to rules.
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass
from typing import Any, Callable, Optional, Protocol, Type, TypeVar

from pydantic import BaseModel, ValidationError

from .config import SETTINGS
from .logging_utils import get_logger

log = get_logger("llm")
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


def _schema_hint(schema: Type[BaseModel]) -> str:
    return json.dumps(schema.model_json_schema(), indent=None)


def _extract_json(text: str) -> str:
    text = text.strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[1].rsplit("```", 1)[0]
    start, end = text.find("{"), text.rfind("}")
    return text[start : end + 1] if start != -1 and end != -1 else text


class GrokLLM:
    """xAI Grok via the OpenAI-compatible chat completions API."""

    def __init__(self, api_key: str, model: str, base_url: str):
        from openai import OpenAI

        self.client = OpenAI(api_key=api_key, base_url=base_url, timeout=60.0, max_retries=2)
        self.model = model
        self.available = True
        self.calls: list[LLMCall] = []

    # -- low level -------------------------------------------------------------------------------
    def _complete(self, *, agent: str, purpose: str, messages: list[dict], tools: Optional[list[dict]] = None, json_mode: bool = False):
        kwargs: dict[str, Any] = {"model": self.model, "messages": messages, "temperature": 0}
        if tools:
            kwargs["tools"] = tools
            kwargs["tool_choice"] = "auto"
        if json_mode:
            kwargs["response_format"] = {"type": "json_object"}
        t0 = time.perf_counter()
        try:
            resp = self.client.chat.completions.create(**kwargs)
        except Exception as exc:  # network, auth, rate limit: surface but never crash the pipeline
            self.calls.append(LLMCall(agent, purpose, int((time.perf_counter() - t0) * 1000), False, error=str(exc)[:200]))
            log.warning("llm_call_failed", agent=agent, purpose=purpose, error=str(exc)[:200])
            raise LLMUnavailable(str(exc)) from exc
        usage = getattr(resp, "usage", None)
        self.calls.append(
            LLMCall(agent, purpose, int((time.perf_counter() - t0) * 1000), True,
                    getattr(usage, "prompt_tokens", 0) or 0, getattr(usage, "completion_tokens", 0) or 0)
        )
        return resp.choices[0].message

    # -- structured output with self-correction --------------------------------------------------
    def structured(self, *, agent: str, system: str, user: str, schema: Type[T], max_attempts: int = 3, images: Optional[list[str]] = None) -> T:
        """images: base64 PNGs (e.g. rendered PDF pages) sent alongside the text for Grok's vision."""
        content: Any = user
        if images:
            content = [{"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b}"}} for b in images] + [{"type": "text", "text": user}]
        messages = [
            {"role": "system", "content": f"{system}\n\nRespond with a single JSON object matching this JSON Schema:\n{_schema_hint(schema)}"},
            {"role": "user", "content": content},
        ]
        last_err = ""
        for attempt in range(1, max_attempts + 1):
            msg = self._complete(agent=agent, purpose=f"structured:{schema.__name__}:try{attempt}", messages=messages, json_mode=True)
            content = msg.content or ""
            try:
                return schema.model_validate_json(_extract_json(content))
            except ValidationError as exc:
                last_err = str(exc)
                log.info("llm_self_correct", agent=agent, attempt=attempt, error=last_err[:300])
                messages += [
                    {"role": "assistant", "content": content},
                    {"role": "user", "content": f"Your JSON failed validation:\n{last_err}\nReturn a corrected JSON object only."},
                ]
        raise LLMUnavailable(f"{agent}: could not produce valid {schema.__name__}: {last_err[:200]}")

    # -- tool-use loop ---------------------------------------------------------------------------
    def run_tools(self, *, agent: str, system: str, user: str, tools: list[Tool], schema: Type[T], max_steps: int = 6) -> T:
        by_name = {t.name: t for t in tools}
        messages: list[dict] = [
            {"role": "system", "content": f"{system}\n\nUse the tools to gather evidence. When finished, reply with ONLY a JSON object matching:\n{_schema_hint(schema)}"},
            {"role": "user", "content": user},
        ]
        for step in range(max_steps):
            msg = self._complete(agent=agent, purpose=f"tools:step{step}", messages=messages, tools=[t.spec() for t in tools])
            if not msg.tool_calls:
                try:
                    return schema.model_validate_json(_extract_json(msg.content or ""))
                except ValidationError as exc:
                    messages += [{"role": "assistant", "content": msg.content or ""},
                                 {"role": "user", "content": f"Invalid JSON for the final answer: {exc}. Reply with the corrected JSON only."}]
                    continue
            messages.append({"role": "assistant", "content": msg.content or "", "tool_calls": [tc.model_dump() for tc in msg.tool_calls]})
            for tc in msg.tool_calls:
                tool = by_name.get(tc.function.name)
                try:
                    args = json.loads(tc.function.arguments or "{}")
                    result = tool.fn(**args) if tool else {"error": f"unknown tool {tc.function.name}"}
                except Exception as exc:  # tool errors are reported back to the model, not raised
                    result = {"error": str(exc)}
                log.info("tool_call", agent=agent, tool=tc.function.name, args=tc.function.arguments)
                messages.append({"role": "tool", "tool_call_id": tc.id, "content": json.dumps(result, default=str)})
        raise LLMUnavailable(f"{agent}: tool loop exceeded {max_steps} steps")


class ClaudeLLM:
    """Anthropic Claude via the official SDK. Same contract as GrokLLM: JSON-validated structured output with
    self-correction, a manual tool-use loop, and image inputs (rendered PDF pages)."""

    BETAS = ["server-side-fallback-2026-07-01"]   # on a policy refusal the API re-runs the request on a fallback model

    def __init__(self, api_key: str, model: str, base_url: str):
        import anthropic

        self._anthropic = anthropic
        self.client = anthropic.Anthropic(api_key=api_key, base_url=base_url, timeout=120.0, max_retries=2)
        self.model = model
        self.available = True
        self.calls: list[LLMCall] = []

    def _create(self, *, agent: str, purpose: str, system: str, messages: list, tools: Optional[list] = None):
        kw: dict[str, Any] = {"model": self.model, "max_tokens": 16000, "system": system, "messages": messages,
                              "output_config": {"effort": "medium"}, "betas": self.BETAS, "fallbacks": "default"}
        if tools:
            kw["tools"] = tools
        t0 = time.perf_counter()
        a = self._anthropic
        try:
            resp = self.client.beta.messages.create(**kw)
        except (a.AuthenticationError, a.PermissionDeniedError, a.NotFoundError, a.BadRequestError) as exc:
            self._fail(agent, purpose, t0, exc)
            raise LLMUnavailable(f"Claude rejected the request: {getattr(exc, 'message', exc)}") from exc
        except (a.RateLimitError, a.APIStatusError, a.APIConnectionError) as exc:
            self._fail(agent, purpose, t0, exc)
            raise LLMUnavailable(f"Claude unavailable: {str(exc)[:160]}") from exc
        u = resp.usage
        self.calls.append(LLMCall(agent, purpose, int((time.perf_counter() - t0) * 1000), True, u.input_tokens or 0, u.output_tokens or 0))
        if resp.stop_reason == "refusal":
            raise LLMUnavailable(f"Claude declined ({getattr(resp.stop_details, 'category', None)})")
        if resp.stop_reason == "max_tokens":
            raise LLMUnavailable("Claude hit max_tokens")
        return resp

    def _fail(self, agent, purpose, t0, exc):
        self.calls.append(LLMCall(agent, purpose, int((time.perf_counter() - t0) * 1000), False, error=str(exc)[:200]))
        log.warning("llm_call_failed", agent=agent, purpose=purpose, error=str(exc)[:200])

    @staticmethod
    def _text(resp) -> str:
        return "".join(b.text for b in resp.content if b.type == "text")

    def structured(self, *, agent: str, system: str, user: str, schema: Type[T], max_attempts: int = 3, images: Optional[list[str]] = None) -> T:
        sys_prompt = f"{system}\n\nRespond with a single JSON object matching this JSON Schema, and nothing else:\n{_schema_hint(schema)}"
        content: list[dict] = [{"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": b}} for b in images or []]
        content.append({"type": "text", "text": user})
        messages: list[dict] = [{"role": "user", "content": content}]
        last_err = ""
        for attempt in range(1, max_attempts + 1):
            resp = self._create(agent=agent, purpose=f"structured:{schema.__name__}:try{attempt}", system=sys_prompt, messages=messages)
            text = self._text(resp)
            try:
                return schema.model_validate_json(_extract_json(text))
            except ValidationError as exc:
                last_err = str(exc)
                log.info("llm_self_correct", agent=agent, attempt=attempt, error=last_err[:300])
                messages += [{"role": "assistant", "content": resp.content},
                             {"role": "user", "content": f"Your JSON failed validation:\n{last_err}\nReturn a corrected JSON object only."}]
        raise LLMUnavailable(f"{agent}: could not produce valid {schema.__name__}: {last_err[:200]}")

    def run_tools(self, *, agent: str, system: str, user: str, tools: list[Tool], schema: Type[T], max_steps: int = 6) -> T:
        by_name = {t.name: t for t in tools}
        specs = [{"name": t.name, "description": t.description, "input_schema": {"type": "object", **t.parameters}} for t in tools]
        sys_prompt = (f"{system}\n\nUse the tools to gather evidence. When finished, reply with ONLY a JSON object matching:\n{_schema_hint(schema)}")
        messages: list[dict] = [{"role": "user", "content": user}]
        for step in range(max_steps):
            resp = self._create(agent=agent, purpose=f"tools:step{step}", system=sys_prompt, messages=messages, tools=specs)
            uses = [b for b in resp.content if b.type == "tool_use"]
            if resp.stop_reason != "tool_use" or not uses:
                try:
                    return schema.model_validate_json(_extract_json(self._text(resp)))
                except ValidationError as exc:
                    messages += [{"role": "assistant", "content": resp.content},
                                 {"role": "user", "content": f"Invalid JSON for the final answer: {exc}. Reply with the corrected JSON only."}]
                    continue
            messages.append({"role": "assistant", "content": resp.content})
            results = []
            for b in uses:   # every tool_result goes back in ONE user message
                tool = by_name.get(b.name)
                try:
                    out, is_err = (tool.fn(**(b.input or {})), False) if tool else ({"error": f"unknown tool {b.name}"}, True)
                except Exception as exc:
                    out, is_err = {"error": str(exc)}, True
                log.info("tool_call", agent=agent, tool=b.name, args=json.dumps(b.input, default=str)[:300])
                results.append({"type": "tool_result", "tool_use_id": b.id, "content": json.dumps(out, default=str), "is_error": is_err})
            messages.append({"role": "user", "content": results})
        raise LLMUnavailable(f"{agent}: tool loop exceeded {max_steps} steps")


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


def provider_of(model: str) -> str:
    return "anthropic" if model.startswith("claude") else "xai"


def make_llm(model: Optional[str] = None) -> LLM:
    """The model picks the provider: claude-* -> Anthropic, grok-* -> xAI. Missing key -> OfflineLLM (cases go to a human)."""
    model = model or SETTINGS.xai_model
    if provider_of(model) == "anthropic":
        return ClaudeLLM(SETTINGS.anthropic_api_key, model, SETTINGS.anthropic_base_url) if SETTINGS.anthropic_api_key else OfflineLLM()
    return GrokLLM(SETTINGS.xai_api_key, model, SETTINGS.xai_base_url) if SETTINGS.xai_api_key else OfflineLLM()
