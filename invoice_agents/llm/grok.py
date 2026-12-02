"""xAI Grok provider (OpenAI-compatible chat completions API)."""
from __future__ import annotations

import json
import time
from typing import Any, Optional, Type

from pydantic import ValidationError

from invoice_agents.core.observability import get_logger
from invoice_agents.llm.base import T, LLMCall, LLMUnavailable, Tool, extract_json, schema_hint

log = get_logger("llm")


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
            {"role": "system", "content": f"{system}\n\nRespond with a single JSON object matching this JSON Schema:\n{schema_hint(schema)}"},
            {"role": "user", "content": content},
        ]
        last_err = ""
        for attempt in range(1, max_attempts + 1):
            msg = self._complete(agent=agent, purpose=f"structured:{schema.__name__}:try{attempt}", messages=messages, json_mode=True)
            content = msg.content or ""
            try:
                return schema.model_validate_json(extract_json(content))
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
            {"role": "system", "content": f"{system}\n\nUse the tools to gather evidence. When finished, reply with ONLY a JSON object matching:\n{schema_hint(schema)}"},
            {"role": "user", "content": user},
        ]
        for step in range(max_steps):
            msg = self._complete(agent=agent, purpose=f"tools:step{step}", messages=messages, tools=[t.spec() for t in tools])
            if not msg.tool_calls:
                try:
                    return schema.model_validate_json(extract_json(msg.content or ""))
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
