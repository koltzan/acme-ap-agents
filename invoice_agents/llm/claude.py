"""Anthropic Claude provider (official SDK)."""
from __future__ import annotations

import json
import time
from typing import Any, Optional, Type

from pydantic import ValidationError

from invoice_agents.core.observability import get_logger
from invoice_agents.llm.base import T, LLMCall, LLMUnavailable, Tool, extract_json, schema_hint

log = get_logger("llm")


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
        sys_prompt = f"{system}\n\nRespond with a single JSON object matching this JSON Schema, and nothing else:\n{schema_hint(schema)}"
        content: list[dict] = [{"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": b}} for b in images or []]
        content.append({"type": "text", "text": user})
        messages: list[dict] = [{"role": "user", "content": content}]
        last_err = ""
        for attempt in range(1, max_attempts + 1):
            resp = self._create(agent=agent, purpose=f"structured:{schema.__name__}:try{attempt}", system=sys_prompt, messages=messages)
            text = self._text(resp)
            try:
                return schema.model_validate_json(extract_json(text))
            except ValidationError as exc:
                last_err = str(exc)
                log.info("llm_self_correct", agent=agent, attempt=attempt, error=last_err[:300])
                messages += [{"role": "assistant", "content": resp.content},
                             {"role": "user", "content": f"Your JSON failed validation:\n{last_err}\nReturn a corrected JSON object only."}]
        raise LLMUnavailable(f"{agent}: could not produce valid {schema.__name__}: {last_err[:200]}")

    def run_tools(self, *, agent: str, system: str, user: str, tools: list[Tool], schema: Type[T], max_steps: int = 6) -> T:
        by_name = {t.name: t for t in tools}
        specs = [{"name": t.name, "description": t.description, "input_schema": {"type": "object", **t.parameters}} for t in tools]
        sys_prompt = (f"{system}\n\nUse the tools to gather evidence. When finished, reply with ONLY a JSON object matching:\n{schema_hint(schema)}")
        messages: list[dict] = [{"role": "user", "content": user}]
        for step in range(max_steps):
            resp = self._create(agent=agent, purpose=f"tools:step{step}", system=sys_prompt, messages=messages, tools=specs)
            uses = [b for b in resp.content if b.type == "tool_use"]
            if resp.stop_reason != "tool_use" or not uses:
                try:
                    return schema.model_validate_json(extract_json(self._text(resp)))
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
