"""AgentAdapter plugin package."""

from evalcore.adapters.base import (
    AdapterRunContext,
    AgentAdapter,
    NormalizedEvent,
    SessionTelemetry,
    provider_auth_lock,
)
from evalcore.adapters.claude import ClaudeAdapter
from evalcore.adapters.codex import CodexAdapter
from evalcore.adapters.gemini import GeminiAdapter
from evalcore.adapters.registry import (
    ADAPTER_REGISTRY,
    get_adapter,
    list_adapters,
    register_adapter,
)

__all__ = [
    "ADAPTER_REGISTRY",
    "AdapterRunContext",
    "AgentAdapter",
    "ClaudeAdapter",
    "CodexAdapter",
    "GeminiAdapter",
    "NormalizedEvent",
    "SessionTelemetry",
    "get_adapter",
    "list_adapters",
    "provider_auth_lock",
    "register_adapter",
]
