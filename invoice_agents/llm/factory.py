"""Picks a provider from the model name. Adding a provider = one module + one branch here; agents never change."""
from __future__ import annotations

from typing import Optional

from invoice_agents.core.config import SETTINGS
from invoice_agents.llm.base import LLM
from invoice_agents.llm.claude import ClaudeLLM
from invoice_agents.llm.grok import GrokLLM
from invoice_agents.llm.offline import OfflineLLM


def provider_of(model: str) -> str:
    return "anthropic" if model.startswith("claude") else "xai"


def make_llm(model: Optional[str] = None) -> LLM:
    """The model picks the provider: claude-* -> Anthropic, grok-* -> xAI. Missing key -> OfflineLLM (cases go to a human)."""
    model = model or SETTINGS.xai_model
    if provider_of(model) == "anthropic":
        return ClaudeLLM(SETTINGS.anthropic_api_key, model, SETTINGS.anthropic_base_url) if SETTINGS.anthropic_api_key else OfflineLLM()
    return GrokLLM(SETTINGS.xai_api_key, model, SETTINGS.xai_base_url) if SETTINGS.xai_api_key else OfflineLLM()
