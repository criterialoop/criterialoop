"""AERA/APA/NCME & ETS-aligned Gated Product Scoring, Process Scoring, pass@1 & pass^k."""

from __future__ import annotations

import math
from collections import defaultdict
from statistics import mean
from typing import Any

from evalcore.schemas import (
    DimensionScore,
    GradeResult,
    JudgeResult,
    RunManifest,
    ScoreCard,
    TraceSummary,
)


def _dimensions(local, prod_cfg, task_weights_override, grade, judge):
    if local:
        if not grade or not grade.checks or len({c.id for c in grade.checks}) != len(grade.checks):
            raise ValueError("Missing or duplicate local checks")
        if any(c.passed is None or c.score_fraction is not None for c in grade.checks):
            raise ValueError("Expected one binary decision per local check")
        counts = defaultdict(int)
        for check in grade.checks:
            counts[check.dimension] += 1
        weights = {
            key: prod_cfg["scale_max"] * count / len(grade.checks) for key, count in counts.items()
        }
    else:
        weights = dict(task_weights_override or prod_cfg["default_weights"])
    if abs(sum(weights.values()) - float(prod_cfg["scale_max"])) > 1e-6:
        raise ValueError(f"Dimension weights must sum to {prod_cfg['scale_max']}, got {weights}")

    dim_fractions: dict[str, list[float]] = defaultdict(list)

    if grade is not None:
        for chk in grade.checks:
            if chk.score_fraction is not None:
                dim_fractions[chk.dimension].append(max(0.0, min(1.0, chk.score_fraction)))
            elif chk.passed is not None:
                dim_fractions[chk.dimension].append(1.0 if chk.passed else 0.0)

    if not local and judge is not None:
        for item in (*judge.items, *judge.visual_items):
            if item.score_fraction is None:
                continue
            target_dim = (
                "code_output_maintainability"
                if item.dimension == "visual_design"
                else item.dimension
            )
            dim_fractions[target_dim].append(max(0.0, min(1.0, item.score_fraction)))

    dimensions: list[DimensionScore] = []
    any_missing_weighted = False
    raw_total = 0.0

    for dim_name, weight in weights.items():
        if weight <= 0.0:
            dimensions.append(
                DimensionScore(
                    dimension=dim_name, weight=0.0, earned=0.0, fraction=None, evidence_count=0
                )
            )
            continue
        vals = dim_fractions.get(dim_name, [])
        if not vals:
            any_missing_weighted = True
            dimensions.append(
                DimensionScore(
                    dimension=dim_name, weight=weight, earned=None, fraction=None, evidence_count=0
                )
            )
        else:
            frac = sum(vals) / len(vals)
            earned = round(weight * frac, 3)
            raw_total += earned
            dimensions.append(
                DimensionScore(
                    dimension=dim_name,
                    weight=weight,
                    earned=earned,
                    fraction=round(frac, 4),
                    evidence_count=len(vals),
                )
            )

    return dimensions, raw_total, any_missing_weighted


def compute_scorecard(
    manifest: RunManifest,
    grade: GradeResult | None,
    trace: TraceSummary | None,
    judge: JudgeResult | None,
    rubric: dict[str, Any],
    task_weights_override: dict[str, float] | None = None,
    *,
    requirements: list[dict] | None = None,
) -> ScoreCard:
    """Compute gated 0-10 Product Score, separate 0-10 Process Score, and Mechanism Attribution."""
    prod_cfg = rubric["product_scoring"]
    proc_cfg = rubric["process_scoring"]
    cut_score = float(prod_cfg["pass_cut_score"])
    gate_cap = float(prod_cfg["gate_failure_score_cap"])
    local = prod_cfg.get("method") == "local_checks"
    if prod_cfg.get("method") == "requirements":
        from evalcore.requirements import score_requirements

        dimensions, raw_total = score_requirements(
            requirements, grade, judge, prod_cfg["jev_points"]
        )
        any_missing_weighted = False
    else:
        dimensions, raw_total, any_missing_weighted = _dimensions(
            local, prod_cfg, task_weights_override, grade, judge
        )

    gates = (
        grade.gates
        if grade is not None
        else GradeResult(run_id=manifest.run_id, task_id=manifest.row.task_id).gates
    )
    raw_product: float | None = None
    product_score: float | None = None
    gate_capped = False
    passed: bool | None = None

    if grade is not None and not any_missing_weighted:
        if local:
            raw_total = (
                float(prod_cfg["scale_max"])
                * sum(c.passed for c in grade.checks)
                / len(grade.checks)
            )
        raw_product = float(round(min(float(prod_cfg["scale_max"]), raw_total), 2))
        if gates.any_failed:
            product_score = min(raw_product, gate_cap)
            gate_capped = raw_product > gate_cap
            passed = False
        elif gates.all_passed:
            product_score = raw_product
            passed = (
                raw_total if local or prod_cfg.get("method") == "requirements" else product_score
            ) >= cut_score
        else:
            product_score = raw_product
            passed = None
    elif grade is not None and gates.any_failed:
        passed = False

    process_score: float | None = None
    deductions: dict[str, float] = {}
    if trace is not None:
        score = float(proc_cfg["base_score"])
        tax = proc_cfg["error_taxonomy"]
        disc = proc_cfg["discipline_penalties"]

        rec_count = trace.error_counts_by_class.get("recoverable_agent_error", 0)
        if rec_count:
            d = min(
                float(tax["recoverable_agent_error"]["max_penalty_cap"]),
                rec_count * float(tax["recoverable_agent_error"]["penalty"]),
            )
            deductions["recoverable_agent_error"] = round(d, 2)
            score -= d

        rep_count = trace.error_counts_by_class.get("repeated_or_unverified_error", 0)
        if rep_count:
            d = min(
                float(tax["repeated_or_unverified_error"]["max_penalty_cap"]),
                rep_count * float(tax["repeated_or_unverified_error"]["penalty"]),
            )
            deductions["repeated_or_unverified_error"] = round(d, 2)
            score -= d

        if trace.total_edit_calls > 0 and trace.read_steps_before_first_edit == 0:
            d = float(disc["zero_exploration_before_first_edit"])
            deductions["zero_exploration_before_first_edit"] = round(d, 2)
            score -= d

        if trace.total_edit_calls > 0 and not trace.self_verified_after_last_edit:
            d = float(disc["no_verification_after_last_edit"])
            deductions["no_verification_after_last_edit"] = round(d, 2)
            score -= d

        if manifest.status in ("budget_exhausted", "timeout"):
            d = float(disc["budget_exhausted_or_timeout"])
            deductions["budget_exhausted_or_timeout"] = round(d, 2)
            score -= d

        process_score = round(max(0.0, score), 2)

    adherence_rate: float | None = None
    applied_n = 0
    applicable_n = 0
    if trace is not None and trace.probe_outcomes:
        applicable = [p for p in trace.probe_outcomes if p.state != "not_applicable"]
        applicable_n = len(applicable)
        applied_n = sum(1 for p in applicable if p.state == "applied")
        if applicable_n > 0:
            adherence_rate = round(applied_n / applicable_n, 4)

    mech_exp = trace.mechanism_exposure if trace else "none"
    skill_exp = trace.skill_exposure if trace else "none"

    if (
        manifest.status not in {"completed", "timeout", "budget_exhausted"}
        or grade is None
        or grade.status == "grader_error"
        or None in gates.model_dump().values()
        or (not local and judge is not None and not judge.complete)
    ):
        product_score = raw_product = passed = None
        gate_capped = False
    elif manifest.status in {"timeout", "budget_exhausted"}:
        passed = False

    return ScoreCard(
        run_id=manifest.run_id,
        study_id=manifest.study_id,
        task_id=manifest.row.task_id,
        archetype=manifest.row.archetype,
        condition=manifest.row.condition,
        provider=manifest.provider,
        model=manifest.row.model,
        repeat=manifest.row.repeat,
        effort=manifest.row.effort,
        execution_mode=manifest.execution_mode,
        status=manifest.status,
        gates=gates,
        raw_product_score=raw_product,
        product_score=product_score,
        gate_capped=gate_capped,
        passed=passed,
        dimensions=dimensions,
        process_score=process_score,
        process_deductions=deductions,
        agent_seconds=manifest.agent_seconds,
        grader_seconds=manifest.grader_seconds,
        tokens=manifest.tokens,
        api_equivalent_cost_usd=manifest.api_equivalent_cost_usd,
        mechanism_type=trace.mechanism_type if trace else "skill",
        mechanism_exposure=mech_exp,
        skill_exposure=skill_exp,
        adherence_rate=adherence_rate,
        adherence_applied=applied_n,
        adherence_applicable=applicable_n,
        infra_error_count=trace.error_counts_by_class.get("infra_sandbox", 0) if trace else 0,
        agent_error_count=(
            trace.error_counts_by_class.get("recoverable_agent_error", 0)
            + trace.error_counts_by_class.get("repeated_or_unverified_error", 0)
        )
        if trace
        else 0,
        read_steps_before_first_edit=trace.read_steps_before_first_edit if trace else 0,
        rework_churn_ratio=trace.rework_churn_ratio if trace else 0.0,
        self_verified_after_last_edit=trace.self_verified_after_last_edit if trace else False,
    )


def _eligible(card: ScoreCard) -> bool:
    return card.status in {"completed", "timeout", "budget_exhausted"} and card.passed is not None


def _cell(card: ScoreCard) -> tuple[str, ...]:
    return (
        card.study_id,
        card.task_id,
        card.condition,
        card.provider,
        card.model,
        card.execution_mode,
        card.effort,
    )


def compute_pass_at_1(cards: list[ScoreCard]) -> float | None:
    observed = [c for c in cards if _eligible(c)]
    if not observed:
        return None
    return round(sum(c.passed and c.status == "completed" for c in observed) / len(observed), 4)


def compute_pass_pow_k(cards: list[ScoreCard], k: int = 4) -> dict[str, Any]:
    """Count exact k/k separately from the combination estimator for n >= k."""
    if k < 1:
        raise ValueError("k must be positive")
    groups = defaultdict(dict)
    for c in cards:
        group = groups[_cell(c)]
        if c.repeat in group or c.repeat < 1:
            raise ValueError("Invalid or duplicate repetition")
        group[c.repeat] = c
    complete = consistent = 0
    estimates = []
    for group in groups.values():
        observed = [c for c in group.values() if _eligible(c)]
        n = len(observed)
        successes = sum(c.passed and c.status == "completed" for c in observed)
        if n == k and set(group) == set(range(1, k + 1)):
            complete += 1
            consistent += successes == k
        if n >= k:
            estimates.append(math.comb(successes, k) / math.comb(n, k))
    return {
        "k": k,
        "consistent_cells": consistent,
        "total_cells": complete,
        "incomplete_cells": len(groups) - complete,
        "cell_consistency_rate": round(consistent / complete, 4) if complete else None,
        "unbiased_pass_pow_k": round(mean(estimates), 4) if estimates else None,
    }


def check_calibration_gate(
    cards: list[ScoreCard], calibration_cfg: dict[str, Any] | None = None
) -> dict[str, Any]:
    """Legacy score-only summary. Use check-calibration CLI for verified pilot decisions."""
    cfg = calibration_cfg or {}
    low = float(cfg.get("target_a_score_min", 3.5))
    high = float(cfg.get("target_a_score_max", 8.0))
    ceiling = float(cfg.get("ceiling_reject_threshold", 9.0))
    groups = defaultdict(list)
    for card in cards:
        groups[_cell(card)].append(card)
    reports = []
    for key, group in sorted(groups.items()):
        scores = [c.product_score for c in group if _eligible(c) and c.product_score is not None]
        avg = mean(scores) if scores else None
        repeats = {c.repeat for c in group}
        if (
            len(scores) != len(group)
            or repeats != set(range(1, len(group) + 1))
            or len(group) < int(cfg.get("minimum_repeats", 2))
        ):
            decision = "PENDING"
        elif avg >= ceiling:
            decision = "CEILING_REJECT"
        elif avg < low or not any(c.passed for c in group):
            decision = "FLOOR_WARN"
        elif avg > high:
            decision = "HIGH_WARN"
        elif len(set(scores)) == 1 or all(c.gate_capped for c in group):
            decision = "REVIEW_DISTRIBUTION"
        else:
            decision = "CALIBRATED"
        reports.append(
            {
                **dict(
                    zip(
                        (
                            "study_id",
                            "task_id",
                            "condition",
                            "provider",
                            "model",
                            "execution_mode",
                            "effort",
                        ),
                        key,
                    )
                ),
                "n": len(group),
                "avg_product_score": round(avg, 3) if avg is not None else None,
                "pass_at_1": compute_pass_at_1(group),
                "decision": decision,
                "gate_capped": sum(c.gate_capped for c in group),
            }
        )
    return {
        "ok": bool(reports) and all(t["decision"] == "CALIBRATED" for t in reports),
        "target_band": [low, high],
        "ceiling_reject_threshold": ceiling,
        "tasks": reports,
    }
