"""Pluggable ProbeAnalyzer interface for Exposure -> Adherence -> Delta measurement."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from evalcore.adapters.base import NormalizedEvent
from evalcore.schemas import ExposureLevel, ProbeOutcome, RunManifest


@dataclass
class ProbeContext:
    manifest: RunManifest
    events: list[NormalizedEvent]
    hook_events: list[dict[str, Any]]
    transcript_text: str
    patch_text: str
    deliverables_dir: Path
    trace_meta: dict[str, Any] = field(default_factory=dict)
    probes_path: Path | None = None


@dataclass
class MechanismExposureResult:
    mechanism_type: str = "skill"
    level: ExposureLevel = "none"
    targets_triggered: list[str] = field(default_factory=list)
    wrong_triggered: list[str] = field(default_factory=list)
    deep_artifacts: list[str] = field(default_factory=list)
    extra: dict[str, Any] = field(default_factory=dict)


class ProbeAnalyzer(ABC):
    mechanism_type: str = "generic"

    @abstractmethod
    def analyze_exposure(self, ctx: ProbeContext) -> MechanismExposureResult:
        """Determine mechanism exposure level from trace, hooks, and injection metadata."""

    @abstractmethod
    def evaluate_probes(self, ctx: ProbeContext) -> list[ProbeOutcome]:
        """Evaluate behavioral adherence probes across ALL experimental conditions."""
