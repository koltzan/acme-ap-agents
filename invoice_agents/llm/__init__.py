"""LLM gateway: one `LLM` protocol, one module per provider, and a factory that picks by model name."""
from invoice_agents.llm.base import LLM, LLMCall, LLMUnavailable, Tool
from invoice_agents.llm.claude import ClaudeLLM
from invoice_agents.llm.factory import make_llm, provider_of
from invoice_agents.llm.grok import GrokLLM
from invoice_agents.llm.offline import OfflineLLM

__all__ = ["LLM", "LLMCall", "LLMUnavailable", "Tool", "ClaudeLLM", "GrokLLM", "OfflineLLM", "make_llm", "provider_of"]
