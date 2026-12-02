"""LLM provider API keys: which key a model uses, a safe hint for display, and live verification with the provider."""
from __future__ import annotations

from typing import Optional

from fastapi import HTTPException

from invoice_agents.core.config import SETTINGS
from invoice_agents.llm import provider_of


def key_hint(key: str) -> Optional[str]:
    return f"{key[:4]}…{key[-4:]}" if key and len(key) > 10 else ("set" if key else None)


def key_for(model: str) -> str:
    return SETTINGS.anthropic_api_key if provider_of(model) == "anthropic" else SETTINGS.xai_api_key


def check_key(key: str, provider: str = "xai") -> list[str]:
    """Ask the provider which models this key can use. Raises HTTPException with a readable reason on failure."""
    if provider == "anthropic":
        import anthropic
        try:
            models = anthropic.Anthropic(api_key=key, base_url=SETTINGS.anthropic_base_url, timeout=15.0, max_retries=0).models.list()
            return sorted(m.id for m in models)
        except (anthropic.AuthenticationError, anthropic.PermissionDeniedError):
            raise HTTPException(400, "Anthropic rejected this key.")
        except anthropic.APIConnectionError:
            raise HTTPException(502, "Couldn't reach api.anthropic.com to verify the key.")
    from openai import APIConnectionError, AuthenticationError, OpenAI, PermissionDeniedError
    try:
        models = OpenAI(api_key=key, base_url=SETTINGS.xai_base_url, timeout=15.0, max_retries=0).models.list().data
    except (AuthenticationError, PermissionDeniedError):
        raise HTTPException(400, "xAI rejected this key.")
    except APIConnectionError:
        raise HTTPException(502, "Couldn't reach api.x.ai to verify the key.")
    return sorted(m.id for m in models if m.id.startswith("grok") and "imagine" not in m.id)
