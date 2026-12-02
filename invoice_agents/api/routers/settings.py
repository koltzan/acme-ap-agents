"""Settings: provider API keys and the default model. Keys are verified, saved to the gitignored .env and never echoed."""
from __future__ import annotations

from typing import Annotated, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from invoice_agents.api import provider_keys
from invoice_agents.api.deps import MODELS, get_orchestrator, local_only
from invoice_agents.core import config
from invoice_agents.core.config import SETTINGS
from invoice_agents.llm import provider_of
from invoice_agents.orchestration.orchestrator import Orchestrator

router = APIRouter(prefix="/api/settings")


class SettingsIn(BaseModel):
    xai_api_key: Optional[str] = None         # None = leave unchanged, "" = remove
    anthropic_api_key: Optional[str] = None
    model: Optional[str] = None
    provider: Optional[str] = None            # for /test: which key to check


@router.get("")
def get_settings():
    return {"xai_key_set": bool(SETTINGS.xai_api_key), "xai_key_hint": provider_keys.key_hint(SETTINGS.xai_api_key),
            "anthropic_key_set": bool(SETTINGS.anthropic_api_key), "anthropic_key_hint": provider_keys.key_hint(SETTINGS.anthropic_api_key),
            "model": SETTINGS.xai_model, "provider": provider_of(SETTINGS.xai_model), "models": MODELS}


@router.post("/test")
def test_settings(body: SettingsIn):
    provider = body.provider or ("anthropic" if body.anthropic_api_key else "xai")
    saved = SETTINGS.anthropic_api_key if provider == "anthropic" else SETTINGS.xai_api_key
    key = ((body.anthropic_api_key if provider == "anthropic" else body.xai_api_key) or "").strip() or saved
    if not key:
        raise HTTPException(400, "No key to test.")
    return {"ok": True, "provider": provider, "models": provider_keys.check_key(key, provider)}


@router.put("", dependencies=[Depends(local_only)])
def put_settings(body: SettingsIn, o: Annotated[Orchestrator, Depends(get_orchestrator)]):
    """Saves to .env (gitignored, 0600) and applies immediately: the next agent turn uses the new key/model."""
    env: dict[str, str] = {}
    if body.xai_api_key is not None:
        key = body.xai_api_key.strip()
        if key:
            if not key.startswith("xai-"):
                raise HTTPException(422, "xAI keys start with 'xai-'.")
            provider_keys.check_key(key)
        SETTINGS.xai_api_key = key
        env["XAI_API_KEY"] = key
    if body.anthropic_api_key is not None:
        key = body.anthropic_api_key.strip()
        if key:
            if key.startswith("sk-ant-oat"):
                raise HTTPException(422, "That's a Claude Code / claude.ai OAuth token. Apps can't use subscription logins; create an API key at console.anthropic.com.")
            if not key.startswith("sk-ant-api"):
                raise HTTPException(422, "Anthropic API keys start with 'sk-ant-api'.")
            provider_keys.check_key(key, "anthropic")
        SETTINGS.anthropic_api_key = key
        env["ANTHROPIC_API_KEY"] = key
    if body.model:
        if body.model not in MODELS:
            raise HTTPException(422, f"Model must be one of {MODELS}.")
        SETTINGS.xai_model = body.model
        env["XAI_MODEL"] = body.model
    if env:
        config.update_env_file(env)
        o.reset_llms()
    return get_settings()
