"""One numeric contribution per requirement, independent of test count."""

import re
from collections import defaultdict
from fractions import Fraction

from evalcore.judge import validate_choice
from evalcore.schemas import DimensionScore, GradeResult, JudgeItemResult, JudgeResult


def groups(cases: list[dict], jev_ids: set[str]) -> dict[str, list[str]]:
    """Dashes are gate-only. A named group can span both SDD phases."""
    grouped = defaultdict(list)
    seen = set()
    for case in cases:
        cid = case["id"]
        name = case.get("requirement", cid)
        if cid in seen or not isinstance(name, str) or not re.fullmatch(r"[a-zA-Z0-9_-]+", name):
            raise ValueError("Invalid or duplicate requirement check")
        seen.add(cid)
        if name == "-":
            if not case.get("critical", True):
                raise ValueError("Unscored checks must be mandatory")
            continue
        grouped[name].append(cid)
    if not grouped.keys() - jev_ids:
        raise ValueError("At least one independently scored local requirement is required")
    return dict(grouped)


def jev_fraction(item: JudgeItemResult) -> Fraction:
    """Only for submissions. The calibration gate always checks each pass."""
    if [p.pass_number for p in item.passes] != [1, 2]:
        raise ValueError("Expected both Jev passes")
    a, b = item.passes
    probabilities = [
        validate_choice({"pass", "fail"}, p.choice, p.probabilities, p.confidence) for p in (a, b)
    ]
    if a.choice == b.choice and min(probabilities) >= 0.80:
        return Fraction(int(a.choice == "pass"))
    return sum(Fraction(str(p.probabilities["pass"])) for p in (a, b)) / 2


def score_requirements(
    cases: list[dict], grade: GradeResult, judge: JudgeResult | None, jev_points: float
) -> tuple[list[DimensionScore], Fraction]:
    if not grade or not cases or grade.status != "graded":
        raise ValueError("Incomplete requirement evidence")
    checks = {c.id: c.passed for c in grade.checks}
    if (
        len(checks) != len(grade.checks)
        or checks.keys() != {c["id"] for c in cases}
        or any(c.passed is None or c.score_fraction is not None for c in grade.checks)
    ):
        raise ValueError("Invalid local evidence")
    if jev_points != (1.5 if judge is not None else 0):
        raise ValueError("Jev evidence differs from the scoring plan")
    fractions = {}
    if judge is not None:
        if (
            not judge.complete
            or not judge.items
            or judge.visual_items
            or judge.run_id != grade.run_id
        ):
            raise ValueError("Missing or mismatched Jev evidence")
        for item in judge.items:
            if item.item_id in fractions or item.source != "jev" or item.score_fraction is not None:
                raise ValueError("Invalid Jev scoring item")
            fractions[item.item_id] = jev_fraction(item)
    grouped = groups(cases, set(fractions))
    local = sorted(grouped.keys() - fractions.keys())
    total = Fraction(0)
    dimensions = []
    for name in [*local, *fractions]:
        linked = grouped.get(name, [])
        valid = all(checks[cid] for cid in linked)
        if name in fractions:
            weight = Fraction(jev_points) / len(fractions)
            value = fractions[name] if valid else Fraction(0)
            source = "jev" if valid else "jev_blocked"
            if not valid and fractions[name] == 1:
                source = "jev_conflict"
        else:
            weight = Fraction(10 - jev_points) / len(local)
            value = Fraction(int(valid))
            source = "local"
        total += value * weight
        dimensions.append(
            DimensionScore(
                dimension=f"{source}/{name}",
                weight=float(weight),
                earned=float(value * weight),
                fraction=float(value),
                evidence_count=len(linked) + int(name in fractions),
            )
        )
    return dimensions, total
