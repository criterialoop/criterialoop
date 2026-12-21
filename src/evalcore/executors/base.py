"""Pluggable SessionExecutor interface for single-turn, multi-turn, and two-stage runs."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from evalcore.adapters.base import SessionTelemetry
from evalcore.injectors.base import InjectionRecord
from evalcore.schemas import ExecutionMode, MatrixRow, TokenUsage


@dataclass
class TurnSpec:
    index: int
    role: str = "agent"
    prompt: str = ""
    max_turns: int | None = None
    timeout_seconds: int | None = None
    readonly_workspace: bool = False
    persist_session: bool = False
    resume_session_id: str | None = None
    provider: str | None = None
    model: str | None = None
    effort: str | None = None
    injection_override: InjectionRecord | None = None


@dataclass
class StepExecutionOutput:
    exit_code: int
    agent_seconds: float
    timed_out: bool
    docker_image_id: str | None
    prompt_sha256: str
    stderr_text: str
    session_jsonl: Path
    hook_jsonl: Path | None
    telemetry: SessionTelemetry
    handoff_path: Path | None = None


StepRunnerFn = Callable[[TurnSpec, Path], StepExecutionOutput]


@dataclass
class TurnResult:
    turn_index: int
    role: str
    session_id: str | None
    provider: str
    model: str
    exit_code: int
    timed_out: bool
    agent_seconds: float
    telemetry: SessionTelemetry
    stderr_text: str
    capture_dir: Path
    handoff_path: Path | None = None


@dataclass
class SessionRunResult:
    turns: list[TurnResult] = field(default_factory=list)
    combined_session_jsonl: Path = Path("session.jsonl")
    combined_hook_jsonl: Path | None = None
    total_agent_seconds: float = 0.0
    total_tokens: TokenUsage | None = None
    total_cost_usd: float | None = None
    docker_image_id: str | None = None
    prompt_sha256: str = ""
    preload_sha256: str | None = None
    injection_record: InjectionRecord = field(default_factory=InjectionRecord)
    stderr_text: str = ""
    timed_out: bool = False
    exit_code: int = 0
    actual_models: list[str] = field(default_factory=list)
    terminal_subtype: str | None = None
    result_is_error: bool = False
    result_message: str | None = None
    extra: dict[str, Any] = field(default_factory=dict)


class SessionExecutor(ABC):
    mode: ExecutionMode = "single_turn"

    @abstractmethod
    def execute(
        self,
        root: Path,
        row: MatrixRow,
        attempt_dir: Path,
        *,
        step_runner: StepRunnerFn | None = None,
    ) -> SessionRunResult:
        """Execute one complete experimental run according to `self.mode`."""
