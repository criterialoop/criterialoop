"""Pluggable ConditionInjector interface for skills, rules/memory, hooks, and MCP."""

from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from evalcore.schemas import MatrixRow


class InjectionContext(BaseModel):
    model_config = {"arbitrary_types_allowed": True}

    root: Path
    row: MatrixRow
    condition_spec: dict[str, Any] = Field(default_factory=dict)
    provider: str = "claude"


class InjectionRecord(BaseModel):
    injected_workspace_paths: list[str] = Field(default_factory=list)
    cleanup_before_diff: list[str] = Field(default_factory=list)
    baseline_commit_paths: list[str] = Field(default_factory=list)
    system_prompt_files: list[str] = Field(default_factory=list)  # relative to /control
    prompt_prefix: str = ""
    prompt_suffix: str = ""
    extra_allowed_tools: list[str] = Field(default_factory=list)
    extra_denied_tools: list[str] = Field(default_factory=list)
    extra_hooks: dict[str, list[dict[str, Any]]] = Field(default_factory=dict)
    mcp_servers: dict[str, Any] = Field(default_factory=dict)
    codex_config_overrides: list[str] = Field(default_factory=list)
    preload_sha256: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)

    def merge(self, other: InjectionRecord) -> InjectionRecord:
        merged_hooks: dict[str, list[dict[str, Any]]] = {
            k: list(v) for k, v in self.extra_hooks.items()
        }
        for event_name, entries in other.extra_hooks.items():
            merged_hooks.setdefault(event_name, []).extend(entries)

        merged_prefixes = [p for p in (self.prompt_prefix, other.prompt_prefix) if p.strip()]
        merged_suffixes = [s for s in (self.prompt_suffix, other.prompt_suffix) if s.strip()]

        return InjectionRecord(
            injected_workspace_paths=list(
                dict.fromkeys([*self.injected_workspace_paths, *other.injected_workspace_paths])
            ),
            cleanup_before_diff=list(
                dict.fromkeys([*self.cleanup_before_diff, *other.cleanup_before_diff])
            ),
            baseline_commit_paths=list(
                dict.fromkeys([*self.baseline_commit_paths, *other.baseline_commit_paths])
            ),
            system_prompt_files=list(
                dict.fromkeys([*self.system_prompt_files, *other.system_prompt_files])
            ),
            prompt_prefix="\n\n".join(merged_prefixes),
            prompt_suffix="\n\n".join(merged_suffixes),
            extra_allowed_tools=list(
                dict.fromkeys([*self.extra_allowed_tools, *other.extra_allowed_tools])
            ),
            extra_denied_tools=list(
                dict.fromkeys([*self.extra_denied_tools, *other.extra_denied_tools])
            ),
            extra_hooks=merged_hooks,
            mcp_servers={**self.mcp_servers, **other.mcp_servers},
            codex_config_overrides=[*self.codex_config_overrides, *other.codex_config_overrides],
            preload_sha256=other.preload_sha256 or self.preload_sha256,
            metadata={**self.metadata, **other.metadata},
        )


class ConditionInjector(ABC):
    kind: str = "base"

    @abstractmethod
    def inject(
        self, workspace: Path, control: Path, ctx: InjectionContext
    ) -> InjectionRecord:
        """Mount condition artifacts into `workspace` and/or `control` cleanly."""
