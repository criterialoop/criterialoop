"""Registry for ConditionInjector plugins."""

from __future__ import annotations

from typing import Any

from evalcore.injectors.base import ConditionInjector
from evalcore.injectors.builtin import (
    CompositeInjector,
    ContextRulesInjector,
    HookInjector,
    McpInjector,
    NoopInjector,
    SkillInjector,
)

INJECTOR_REGISTRY: dict[str, ConditionInjector] = {}


def register_injector(injector: ConditionInjector) -> None:
    INJECTOR_REGISTRY[injector.kind] = injector


def get_injector(kind: str) -> ConditionInjector:
    if kind not in INJECTOR_REGISTRY:
        raise KeyError(
            f"Unknown ConditionInjector '{kind}'. Registered: {sorted(INJECTOR_REGISTRY)}"
        )
    return INJECTOR_REGISTRY[kind]


def build_injector(condition_spec: dict[str, Any]) -> ConditionInjector:
    kind = str((condition_spec or {}).get("injector") or "none")
    return get_injector(kind)


def list_injectors() -> list[str]:
    return sorted(INJECTOR_REGISTRY)


for _inj in (
    NoopInjector(),
    SkillInjector(),
    ContextRulesInjector(),
    HookInjector(),
    McpInjector(),
    CompositeInjector(),
):
    register_injector(_inj)
