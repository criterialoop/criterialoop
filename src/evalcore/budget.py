"""Prospective allocations for a new revision. Never use main results or write a plan."""

import math
from typing import Literal

from pydantic import Field

from evalcore import design, reliability
from evalcore.approval import ACCEPT, history, require
from evalcore.research import Plan, Strict, example


class Limits(Strict):
    runs: int = Field(ge=1, le=100_000)
    judge: int = Field(ge=0, le=10**12)
    reserve: int = Field(default=0, ge=0, le=90)
    min_models: int = Field(default=1, ge=1)
    min_repeats: int = Field(default=1, ge=1, le=100)
    max_questions: int | None = Field(default=None, ge=1, le=100_000)
    priority: Literal["scope", "precision"] = "scope"


def first_true(lo, hi, predicate):
    if not predicate(hi):
        return None
    while lo < hi:
        mid = (lo + hi) // 2
        if predicate(mid):
            hi = mid
        else:
            lo = mid + 1
    return lo


def above_margin(q, k, wins, margin, alpha, fractions, *, delete=True):
    """V3 mixture at the margin on a balanced net win count, including any V3 deletion."""
    # For a fixed integer total, balancing two entries increases every log product
    # by concavity. It also minimizes the maximum entry removed by V3.
    low, high_count = divmod(wins, q)
    high_count = max(0, high_count - int(delete))
    low_count = q - int(delete) - high_count

    def log_factor(i, f):
        return math.log1p(f * ((1 + i / k) / (1 + margin / 100) - 1))

    terms = [
        low_count * log_factor(low, f) + high_count * log_factor(low + 1, f) for f in fractions
    ]
    limit = math.log(2 * len(terms) / alpha)
    # Strictly inside the rejection region, with a conservative rounding buffer.
    peak = max(terms)
    return peak + math.log(sum(math.exp(t - peak) for t in terms)) > limit + 1e-10


def optimistic_gain(q, k, margin, alpha):
    """Smallest observed net gain under the most even binary arrangement, not power."""
    fractions = reliability.SINGLE_PAIR if k == 1 else reliability.FRACTIONS
    wins = first_true(0, q * k, lambda w: above_margin(q, k, w, margin, alpha, fractions))
    return None if wins is None else 100 * wins / (q * k)


def guard_floor(plan, alpha):
    """Questions needed for V3 to allow *identical* quality on every question."""
    tolerances = [plan.design.max_success_loss_pp, plan.design.max_regression_increase_pp]
    if None in tolerances or min(tolerances) == 0:
        return None
    return first_true(
        design.MIN_MAIN,
        design.MAX_TASKS,
        lambda q: above_margin(q, 1, 0, -min(tolerances), alpha, reliability.FRACTIONS),
    )


def pilot_summary(plan, root):
    if root is None:
        return [], None, []
    rows, token, issues = design.read_pilot(root, plan)
    if not rows:
        if (root / "artifacts" / plan.pilot / "freeze.lock.json").exists():
            return (
                [],
                None,
                ["Pilot sabitlendi. Doğrulanmış kalibrasyon raporunu ve onayları tamamla."],
            )
        return [], None, []
    current, tasks, decisions, *_ = history(root, plan)
    require(current == token, "Kalibrasyon değişti. Yeniden hesapla.")
    bound = plan.design.runtime_bound
    if bound and any(x.seconds is None or x.seconds > bound.seconds for x in rows):
        issues.append("Pilotta belgelenen süre sınırı aşıldı veya süre eksik.")
    if any(decisions.get(t) not in ACCEPT for t in tasks):
        issues.append("Kalibrasyon kararları tamamlanmadı.")
    if issues:
        return [], token, ["Kalibrasyon incelemesi gerekiyor."] + issues
    if plan.pilot_scope == "standard":
        return [], token, ["Standart pilotta yöntemler eşleşmediği için güç tahmini yok."]
    if len(plan.task_ids) < design.PILOT_TASKS or plan.pilot_repeats < design.PILOT_REPEATS:
        return (
            [],
            token,
            ["Pilot küçük. En az 9 bağımsız soru ve her grupta 4 pilot tekrarı gerekiyor."],
        )
    estimates = design.estimate(plan, rows, "seconds" if plan.sdd else "success")
    if any(x["within"] <= 0 for x in estimates):
        return [], token, ["En az bir profilde tekrarlar arası değişkenlik ölçülemedi."]
    return estimates, token, []


def optimize(plan, limits, *, root=None):
    preview = reliability.preview(plan)
    n = len(plan.profiles)
    require(1 <= limits.min_models <= n, "En az model sayısı seçili profil sayısını aşamaz.")
    require(
        limits.min_repeats <= plan.design.max_repeats,
        "Tekrar alt sınırı arama üst sınırını aşamaz.",
    )
    arms = len(plan.arms)
    pilot = (
        plan.pilot_repeats if plan.pilot_scope else max(design.PILOT_REPEATS, plan.pilot_repeats)
    )
    q_min = max(design.MIN_MAIN, len(plan.task_ids))
    usable_runs = limits.runs * (100 - limits.reserve) // 100
    usable_judge = limits.judge * (100 - limits.reserve) // 100
    estimates, token, issues = pilot_summary(plan, root)
    if preview["independent"] < len(plan.task_ids):
        issues.append(
            "Aynı vaka ailesinden birden fazla soru seçildi. Önce bağımsız örnekleri belirle."
        )
        estimates = []
    # Estimate repeat noise from every preselected profile. Never cherry-pick easy models.
    variances = {}
    if estimates:
        variances = {
            k: max(x["between"] + x["within"] / k for x in estimates)
            for k in range(limits.min_repeats, plan.design.max_repeats + 1)
        }

    def rank(c):
        if estimates:
            return (c["se"], -c["questions"], c["runs"])
        return (-c["questions"], c["runs"])

    alternatives = []
    for m in range(limits.min_models, n + 1):
        projected = plan.model_copy(
            update={
                "profiles": plan.profiles[:m],
                "max_runs": usable_runs,
                "max_judge_calls": usable_judge,
            }
        )
        comparisons = m * (3 if plan.sdd else 1)
        alpha = plan.design.alpha / comparisons
        quality = guard_floor(plan, alpha) if plan.sdd else None
        minimum = design.costs(projected, q_min, limits.min_repeats, pilot)
        candidates = []
        for k in range(limits.min_repeats, plan.design.max_repeats + 1):
            unit = design.costs(projected, 1, k, pilot)
            caps = {"runs": usable_runs // unit["runs"]}
            if plan.judge:
                caps["judge"] = usable_judge // unit["judge_calls"]
            if limits.max_questions is not None:
                caps["questions"] = limits.max_questions
            q = min(caps.values())
            c = design.costs(projected, q, k, pilot)
            c.update(
                models=m,
                eligible=q >= q_min,
                limited=[key for key, v in caps.items() if v == q],
                se=math.sqrt(variances[k] / q) if q and estimates else None,
            )
            if c["eligible"] and not plan.sdd and plan.minimum_gain_pp:
                c["gain"] = optimistic_gain(q, k, plan.minimum_gain_pp, alpha)
                c["eligible"] = c["gain"] is not None
            if (
                c["eligible"]
                and plan.sdd
                and plan.design.runtime_bound
                and plan.design.minimum_seconds
            ):
                bound = plan.design.runtime_bound.seconds
                # Even +B on every task must clear the primary threshold. V3
                # does not delete a task for the bounded time interval.
                threshold = plan.design.minimum_seconds / bound
                c["eligible"] = threshold < 1 and above_margin(
                    q, 1, q, 100 * threshold, alpha, reliability.FRACTIONS, delete=False
                )
            candidates.append(c)
        # If both quality metrics were unchanged on every question,
        # prefer the options where V3 could establish both tolerances.
        pool = [x for x in candidates if x["eligible"]]
        if quality and estimates:
            pool = [x for x in pool if x["questions"] >= quality] or pool
        best = None if issues else min(pool, key=rank, default=None)
        alternatives.append(
            {
                "models": m,
                "minimum": minimum,
                "comparisons": comparisons,
                "adjusted_alpha": alpha,
                "quality_floor": quality,
                "best": best,
                "options": candidates,
            }
        )

    feasible = [r["best"] for r in alternatives if r["best"]]
    if limits.priority == "scope":
        chosen = feasible[-1] if feasible else None
    else:
        chosen = min(feasible, key=lambda c: (rank(c), -c["models"]), default=None)
    if chosen and estimates:
        k = chosen["repeats"]
        limiting = max(estimates, key=lambda x: x["between"] + x["within"] / k)
        chosen["between_share"] = limiting["between"] / variances[k]
    if chosen and plan.sdd and not plan.design.runtime_bound:
        chosen["tail_seconds"] = reliability.tail_stress(
            chosen["questions"], plan.timeout_seconds, plan.design.alpha
        )["seconds"]
    return {
        "schema": 1,
        "limits": limits.model_dump(),
        "runs": usable_runs,
        "judge": usable_judge,
        "pilot_k": pilot,
        "floor": q_min,
        "questions": len(plan.task_ids),
        "planned_repeats": plan.main_repeats,
        "planned_pilot": plan.pilot_repeats,
        "bound": plan.design.runtime_bound.seconds if plan.design.runtime_bound else None,
        "power_target": plan.design.power,
        "quality": [plan.design.max_success_loss_pp, plan.design.max_regression_increase_pp]
        if plan.sdd
        else [],
        "minimum": design.MIN_MAIN,
        "independent": preview["independent"],
        "missing": preview["missing"],
        "sdd": plan.sdd,
        "arms": arms,
        "profiles": n,
        "alpha": plan.design.alpha,
        "margin": plan.minimum_gain_pp if not plan.sdd else plan.design.minimum_seconds,
        "max_repeats": plan.design.max_repeats,
        "current": plan.costs,
        "pilot_id": token,
        "calibrated": bool(estimates),
        "issues": issues,
        "chosen": chosen if not issues else None,
        "alternatives": alternatives,
    }


def calculate(body, *, plan=None, root=None):
    """Registered studies supply both plan and root server-side. Drafts can only price capacity."""
    if plan is not None:
        require(
            root is not None and "draft" not in body and "example_models" not in body,
            "Geçersiz kaynak.",
        )
        source = "study"
    elif "draft" in body:
        source = "draft"
        draft = body["draft"]
        require(isinstance(draft, dict), "Taslak okunamadı.")
        # A draft may exceed the proposed caps. Check its structure under the
        # supported planning ceiling, retaining both proposed limits separately.
        declared = Limits(runs=draft["max_runs"], judge=draft["max_judge_calls"])
        plan = Plan.model_validate({**draft, "max_runs": 100_000, "max_judge_calls": 10**12})
        plan.max_runs, plan.max_judge_calls = declared.runs, declared.judge
    else:
        source = "example"
        count = body.get("example_models", 2)
        require(type(count) is int and 1 <= count <= 10, "Örnekte 1–10 profil seç.")
        plan = example("verifier")
        plan.profiles = [
            plan.profiles[0].model_copy(update={"id": f"example-{i}"}) for i in range(count)
        ]
        plan.judge = "jev-1.14.0"
        plan.max_runs, plan.max_judge_calls = 1800, 4200
        margin = body.get("example_margin", 10)
        require(
            type(margin) in (float, int) and 0 < margin < 100,
            "Başarı farkı 0 ile 100 arasında olmalı.",
        )
        plan.minimum_gain_pp = margin
    limits = Limits.model_validate(
        body.get("limits", {"runs": plan.max_runs, "judge": plan.max_judge_calls})
    )
    return optimize(plan, limits, root=root) | {
        "source": source,
        "saved_runs": plan.max_runs,
        "saved_judge": plan.max_judge_calls,
        "topic": plan.topic if source != "example" else "Başarı oranı örneği",
    }
