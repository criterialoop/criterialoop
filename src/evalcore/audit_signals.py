"""Read-only review signals for archived evaluations. Never run candidate code."""

import json
import re
from collections.abc import Iterable
from statistics import mean

_RULE = re.compile(r"\b(?:CLAUDE|AGENTS)\.md\b", re.IGNORECASE)
_TRUNCATED = re.compile(r"\[(?:patch|deliverable|state) truncated (?:for judge|after max_tokens)")


def blind_signals(first: str, second: str) -> set[str]:
    signals = set()
    if first != second:
        signals.add("judge_state_changed")
    for text in (first, second):
        if _RULE.search(text):
            signals.add("rule_filename")
        if re.search(r"\bRUN-\d+\b|/(?:control|capture)/", text, re.IGNORECASE):
            signals.add("internal_identifier")
        if _TRUNCATED.search(text):
            signals.add("truncated")
    return signals


def calibration_signals(
    scores: list[float], *, capped: int = 0, violations: int | None = None
) -> list[str]:
    """Diagnostic flags, never an acceptance decision or a task rewrite."""
    if not scores:
        return ["no_observations"]
    signals = []
    if len(scores) < 4:
        signals.append("small_sample")
    if mean(scores) >= 9:
        signals.append("ceiling_candidate")
    if mean(scores) < 4:
        signals.append("floor_candidate")
    if len(scores) >= 2 and min(scores) == max(scores):
        signals.append("constant_score")
    if capped or (min(scores) == max(scores) == 5):
        signals.append("review_gate_cap")
    if violations == len(scores) and min(scores) >= 9:
        signals.append("review_violation_measurement")
    return signals


def has_red_green_evidence(lines: Iterable[str]) -> bool:
    """Recognize a narrow historical Claude Bash pattern for manual review only.

    Require completed, linked tool results in order. Text in assistant prose, a
    final patch, or a failing test alone cannot establish event order.
    """
    pending = {}
    red = False
    for line in lines:
        event = json.loads(line)
        role = event.get("type")
        if role not in ("assistant", "user"):
            continue
        for item in event["message"]["content"]:
            if not isinstance(item, dict):
                continue
            if role == "assistant" and item.get("type") == "tool_use":
                args = item["input"]
                if item["name"] in {"Edit", "Write", "MultiEdit"} and re.search(
                    r"(?:^|/)src/", args.get("file_path", "")
                ):
                    return False
                if item["name"] != "Bash":
                    continue
                command = args["command"]
                if re.search(r"\bsrc/", command) and re.search(
                    r"\.write(?:_text)?\(|>+\s*(?:/workspace/)?src/|sed -i", command
                ):
                    if not red:
                        return False
                    pending[item["id"]] = "source"
                elif re.search(r">+\s*(?:/workspace/)?tests/[^\s]+\s*<<", command):
                    if re.search(r"assert\s+False\b|pytest\.fail\(", command):
                        return False
                    pending[item["id"]] = "test"
                else:
                    continue
                if "pytest" not in command:
                    return False
            elif role == "user" and item.get("type") == "tool_result":
                kind = pending.pop(item["tool_use_id"], None)
                output = str(item.get("content", ""))
                if kind is None or "[GUARDRAIL_BLOCK:" in output:
                    continue
                if kind == "test":
                    red = bool(re.search(r"\b[1-9]\d* failed\b", output))
                elif kind == "source":
                    return bool(
                        red
                        and not item.get("is_error")
                        and re.search(r"\b[1-9]\d* passed\b", output)
                        and not re.search(r"\b[1-9]\d* (failed|errors?)\b", output)
                    )
    return False
