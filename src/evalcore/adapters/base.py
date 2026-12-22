"""Pluggable AgentAdapter interface, normalized events, and host auth locking."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from evalcore.injectors.base import InjectionRecord
from evalcore.schemas import MatrixRow, TokenUsage


@contextmanager
def provider_auth_lock(lock_dir: Path, provider: str) -> Iterator[None]:
    """Serialize host access to a provider's OAuth volume to prevent refresh-token races."""
    import fcntl

    lock_dir.mkdir(parents=True, exist_ok=True)
    lock_path = lock_dir / f".auth-{provider}.lock"
    with lock_path.open("a", encoding="utf-8") as fh:
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)


@dataclass
class NormalizedEvent:
    kind: Literal[
        "system_init",
        "assistant_turn",
        "tool_use",
        "tool_result",
        "text",
        "thinking",
        "result",
        "rate_limit",
        "error",
    ]
    turn_index: int | None = None
    tool_use_id: str | None = None
    tool_name: str | None = None
    tool_input: dict[str, Any] = field(default_factory=dict)
    content: str = ""
    is_error: bool = False
    model: str | None = None
    visible_skills: list[str] = field(default_factory=list)
    visible_tools: list[str] = field(default_factory=list)
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass
class SessionTelemetry:
    actual_models: list[str] = field(default_factory=list)
    tokens: TokenUsage | None = None
    terminal_subtype: str | None = None
    provider_cost_usd: float | None = None
    session_id: str | None = None
    is_error: bool = False
    result_message: str | None = None


@dataclass
class AdapterRunContext:
    run_id: str
    row: MatrixRow
    control_dir: Path
    workspace_dir: Path
    capture_dir: Path
    prompt_text: str
    effort: str = "medium"
    injection: InjectionRecord = field(default_factory=InjectionRecord)
    persist_session_dir: Path | None = None
    resume_session_id: str | None = None
    max_turns: int = 45
    model: str = ""
    extra_env: dict[str, str] = field(default_factory=dict)


class AgentAdapter(ABC):
    provider: str = "base"
    default_auth_volume: str = "evalcore-auth"
    credential_file: str = ""

    @abstractmethod
    def check_auth_volume(
        self, image: str, volume: str, *, lock_dir: Path | None = None
    ) -> tuple[bool, dict[str, Any]]:
        """Check whether the provider's dedicated Docker auth volume is signed in."""

    @abstractmethod
    def login_volume(
        self, image: str, volume: str, *, lock_dir: Path | None = None
    ) -> None:
        """Run interactive login inside a container mounted ONLY to the provider's auth volume."""

    @abstractmethod
    def build_auth_wrapper(self, *, persist_session: bool = False) -> str:
        """Return bash script for `/control/run-wrapper.sh` enforcing ephemeral HOME and one-way credential input."""

    @abstractmethod
    def prepare_control(self, ctx: AdapterRunContext, assets_dir: Path) -> None:
        """Write settings, mcp.json, hooks, wrapper, and prompt into `ctx.control_dir`."""

    @abstractmethod
    def build_command(self, ctx: AdapterRunContext) -> list[str]:
        """Build the CLI invocation command executed inside the container."""

    @abstractmethod
    def docker_env(self, ctx: AdapterRunContext) -> dict[str, str]:
        """Return container environment variables enforcing isolation."""

    @abstractmethod
    def auth_mount_spec(self, volume: str) -> str:
        """Return Docker `-v` mount string for the provider's auth volume."""

    @abstractmethod
    def parse_telemetry(self, session_jsonl: Path) -> SessionTelemetry:
        """Extract models, token usage, session_id, terminal subtype, and error status."""

    @abstractmethod
    def normalize_events(self, session_jsonl: Path) -> list[NormalizedEvent]:
        """Convert provider-specific JSONL stream into unified NormalizedEvent sequence."""

    @abstractmethod
    def detect_quota_rejection(
        self, session_jsonl: Path, stderr_text: str
    ) -> tuple[bool, int]:
        """Return `(rejected, retry_after_seconds)` if provider quota/rate limit hit."""

    @abstractmethod
    def detect_auth_failure(
        self, session_jsonl: Path, stderr_text: str
    ) -> str | None:
        """Return failure reason if authentication failed/expired, else None."""


def ephemeral_wrapper(env: str, directory: str, filename: str) -> str:
    """Read just the provider credential from stdin, never sync a candidate-writable volume."""
    return f"""#!/usr/bin/env bash
set -euo pipefail
umask 077
export HOME="$(mktemp -d)"
export {env}="{directory}"
export GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1
mkdir -p "${{{env}}}"
if [ -s "${{{env}}}/{filename}" ]; then
  cat >/dev/null
else
  cat > "${{{env}}}/{filename}"
fi
exec "$@" < /control/prompt.txt
"""
