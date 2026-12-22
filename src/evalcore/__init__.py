"""criterialoop (`evalcore`): Reproducible experimental harness for AI agent research."""

from evalcore.schemas import (
    CheckOutcome,
    ConditionSpec,
    DimensionScore,
    FreezeLock,
    GateResults,
    GradeResult,
    JudgeItemResult,
    JudgeResult,
    MatrixRow,
    ModelSpec,
    ProbeOutcome,
    RunManifest,
    ScoreCard,
    TokenUsage,
    TraceSummary,
    TurnManifest,
)

__version__ = "0.3.0"

__all__ = [
    "CheckOutcome",
    "ConditionSpec",
    "DimensionScore",
    "FreezeLock",
    "GateResults",
    "GradeResult",
    "JudgeItemResult",
    "JudgeResult",
    "MatrixRow",
    "ModelSpec",
    "ProbeOutcome",
    "RunManifest",
    "ScoreCard",
    "TokenUsage",
    "TraceSummary",
    "TurnManifest",
    "__version__",
]
