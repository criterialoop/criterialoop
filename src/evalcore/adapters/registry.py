"""Registry for AgentAdapter plugins."""

from __future__ import annotations

from evalcore.adapters.base import AgentAdapter
from evalcore.adapters.claude import ClaudeAdapter
from evalcore.adapters.codex import CodexAdapter
from evalcore.adapters.gemini import GeminiAdapter

ADAPTER_REGISTRY: dict[str, AgentAdapter] = {}


def register_adapter(adapter: AgentAdapter) -> None:
    ADAPTER_REGISTRY[adapter.provider] = adapter


def get_adapter(provider: str) -> AgentAdapter:
    if provider not in ADAPTER_REGISTRY:
        raise KeyError(
            f"Unknown AgentAdapter provider '{provider}'. Registered: {sorted(ADAPTER_REGISTRY)}"
        )
    return ADAPTER_REGISTRY[provider]


def list_adapters() -> list[str]:
    return sorted(ADAPTER_REGISTRY)


register_adapter(ClaudeAdapter())
register_adapter(CodexAdapter())
register_adapter(GeminiAdapter())
