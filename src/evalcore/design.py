"""Prospective design for paired task contrasts. Never select an effect from pilot outcomes."""

from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass
from statistics import mean, variance

from evalcore.approval import history, plan_for, require
from evalcore.evidence import load_result
from evalcore.research import Plan
from evalcore.schemas import GradeResult, ScoreCard

# Under a normal model the relative SD of a sample variance is sqrt(2/(q-1)).
# This pilot screen is a policy choice, not a power target or a universal rule.
PILOT_TASKS = 1 + math.ceil(2 / 0.5**2)
PILOT_REPEATS = 4
MIN_MAIN = 20
MAX_TASKS = 100_000


@dataclass(frozen=True)
class Observation:
    task: str
    arm: str
    profile: tuple[str, str, str]
    repeat: int
    success: bool
    seconds: float | None = None


def profiles(plan):
    return [(p.provider, p.id, p.effort) for p in plan.profiles]


def read_pilot(root, plan):
    """Bind recommendations to the same live report and sealed attempts as approval."""
    from evalcore.runner import verified_runs

    folder = root / "artifacts" / plan.pilot
    if not (folder / "calibration.json").exists():
        require(
            not (folder / "reviews").exists() and not (folder / "calibration-reports").exists(),
            "Recorded pilot report missing",
        )
        return [], None, []
    token, tasks, decisions, *_ = history(root, plan)
    issues = []
    for task, item in tasks.items():
        holds = set(item["holds"]) - {"small_sample"}
        if holds or item["action"] in {"execution", "coverage", "measurement", "pilot"}:
            issues.append(
                f"{task} · {item['label']} ({', '.join(sorted(holds)) or item['action']})"
            )
        elif decisions.get(task) in {"reject", "exclude", "revise", "repeat"}:
            issues.append(f"{task} · {decisions[task]}")
        elif (
            item["review_required"]
            and item["action"] != "sample"
            and decisions.get(task) != "exception"
        ):
            issues.append(f"{task} · {item['label']}")
    rows = []
    for slot, m in verified_runs(root, plan.pilot, complete=True):
        r = m.row
        card = ScoreCard.model_validate_json(load_result(slot, "scorecard", m))
        require(
            r.phase == "calibration"
            and card.study_id == plan.pilot
            and card.passed is not None
            and m.status == card.status
            and all(
                getattr(card, f) == getattr(r, f)
                for f in [
                    "run_id",
                    "task_id",
                    "condition",
                    "model",
                    "effort",
                    "provider",
                    "repeat",
                    "execution_mode",
                ]
            ),
            "Mismatched pilot score",
        )
        success = card.passed
        seconds = None
        if plan.sdd:
            sdd = GradeResult.model_validate_json(
                load_result(slot, "grade", m)
            ).solution_performance["sdd"]
            success = sdd["preserved_success"] and card.human_passed is not False
            if r.condition_spec.get("plan_before_code"):
                require(
                    sdd["pre_code_checkpoint"] is True and len(sdd["carried_files"]) == 3,
                    "SDD checkpoint missing",
                )
            if m.status == "completed":
                seconds = sdd["initial_seconds"] + sdd["change_seconds"]
                require(
                    m.agent_seconds is not None
                    and math.isclose(seconds, m.agent_seconds, abs_tol=0.002),
                    "Inconsistent stage timing",
                )
        if m.status != "completed":
            issues.append(f"{r.run_id} · {m.status}")
        rows.append(
            Observation(
                r.task_id, r.condition, (r.provider, r.model, r.effort), r.repeat, success, seconds
            )
        )
    return rows, token, issues


def costs(plan, q, k, pilot_k=None):
    """Price a complete fresh version, including every arm, its pilot and four anchors per task."""
    totals = plan.workload(q, pilot_k or plan.pilot_repeats, k)
    return {
        "questions": q,
        "repeats": k,
        **totals,
        "fits": totals["runs"] <= plan.max_runs and totals["judge_calls"] <= plan.max_judge_calls,
    }


def estimate(plan, rows, metric):
    """Estimate components separately for each fixed profile. Repetitions are not matched."""
    cells = defaultdict(dict)
    profile_ids = profiles(plan)
    arms = [a.id for a in plan.arms]
    for r in rows:
        require(
            r.task in plan.task_ids
            and r.arm in arms
            and r.profile in profile_ids
            and type(r.repeat) is int
            and 1 <= r.repeat <= plan.pilot_repeats,
            "Unexpected pilot slot",
        )
        group = cells[r.task, r.profile, r.arm]
        require(r.repeat not in group, "Duplicate observation")
        require(type(r.success) is bool, "Unresolved success")
        if metric == "seconds":
            require(
                type(r.seconds) in (int, float) and math.isfinite(r.seconds) and r.seconds > 0,
                "Missing or invalid timing",
            )
        group[r.repeat] = r.seconds if metric == "seconds" else float(r.success) * 100
    require(len(rows) == plan.costs["pilot"], "Missing pilot cells")
    estimates = []
    if plan.pilot_scope == "standard" or len(plan.task_ids) < 2 or plan.pilot_repeats < 2:
        return estimates
    for profile in profile_ids:
        diffs = []
        noise = []
        for task in plan.task_ids:
            a, b = [list(cells[task, profile, key].values()) for key in arms[:2]]
            diffs.append(mean(a) - mean(b))
            noise.append(variance(a) + variance(b))
        within = mean(noise)
        between = max(0.0, variance(diffs) - within / plan.pilot_repeats)
        estimates.append({"profile": list(profile), "within": within, "between": between})
    return estimates


def power(q, sd2, effect, alpha):
    """Two-sided paired t model on independent question differences."""
    import numpy as np
    from scipy.stats import ncf, t

    # T² has a noncentral F distribution. This avoids cancellation/NaN
    # in the extreme left tail of a positively shifted noncentral t.
    critical = t.ppf(1 - alpha / 2, q - 1)
    value = 1 - ncf.cdf(critical**2, 1, q - 1, q * effect**2 / sd2)
    require(np.all(np.isfinite(value) & (value >= 0) & (value <= 1)), "Invalid computed power")
    return value


def candidates(plan, estimates, effect, target, stress=1.0):
    """Vectorized integer search. Power is required separately in every named profile."""
    import numpy as np

    ks = np.arange(2, plan.design.max_repeats + 1)
    variances = np.array([e["between"] + e["within"] / ks for e in estimates]) * stress
    worst = variances.max(axis=0)
    alpha = plan.design.alpha / len(estimates)
    lo = np.full_like(ks, max(MIN_MAIN, len(plan.task_ids)) - 1)
    hi = np.full_like(ks, MAX_TASKS)
    while np.any(hi - lo > 1):
        mid = (hi + lo) // 2
        enough = power(mid, worst, effect, alpha) >= target
        active = hi - lo > 1
        hi = np.where(active & enough, mid, hi)
        lo = np.where(active & ~enough, mid, lo)
    actual = power(hi, worst, effect, alpha)
    result = []
    for i, k in enumerate(ks):
        if not math.isfinite(actual[i]) or actual[i] < target:
            continue
        row = costs(plan, int(hi[i]), int(k))
        row.update(power=float(actual[i]), limiting_profile=int(variances[:, i].argmax()))
        result.append(row)
    return sorted(result, key=lambda r: (r["runs"], r["judge_calls"], r["repeats"]))


def affordable(plan, estimates, effect, stress=1.0):
    """Best power under both fresh-version limits. Never drop calibrated tasks."""
    import numpy as np

    ks = np.arange(2, plan.design.max_repeats + 1)
    per_task = (ks + plan.pilot_repeats) * len(plan.arms) * len(plan.profiles)
    qs = plan.max_runs // per_task
    if plan.judge:
        qs = np.minimum(qs, plan.max_judge_calls // (2 * per_task + 8))
    ok = qs >= max(len(plan.task_ids), MIN_MAIN)
    if not any(ok):
        return None
    ks, qs = ks[ok], qs[ok]
    sd2 = np.max([e["between"] + e["within"] / ks for e in estimates], axis=0) * stress
    p = power(qs, sd2, effect, plan.design.alpha / len(estimates))
    best = int(p.argmax())
    return {**costs(plan, int(qs[best]), int(ks[best])), "power": float(p[best])}


def project(plan, estimates, effect, target, stress=1.0):
    choices = candidates(plan, estimates, effect, target, stress)
    eligible = [r for r in choices if r["fits"]]
    selected = eligible[0] if eligible else next(iter(choices), None)
    return {
        "effect": effect,
        "power_target": target,
        "variance_multiplier": stress,
        "required": selected,
        "alternatives": choices,
        "affordable": None if eligible else affordable(plan, estimates, effect, stress),
    }


def design(plan: Plan, rows, *, metric=None, effect=None, target=None, issues=(), token=None):
    metric = metric or ("seconds" if plan.sdd else "success")
    require(
        metric == "success" or (metric == "seconds" and plan.sdd), "Invalid outcome for this design"
    )
    if effect is None:
        effect = (
            plan.design.minimum_seconds if metric == "seconds" else (plan.minimum_gain_pp or None)
        )
    require(
        effect is None
        or (math.isfinite(effect) and 0 < effect and (metric == "seconds" or effect < 100)),
        "Choose a positive relevant difference",
    )
    target = plan.design.power if target is None else target
    require(math.isfinite(target) and 0.5 <= target <= 0.99, "Power target must be 0.50–0.99")
    families = {plan.design.families.get(t, t) for t in plan.task_ids}
    q = len(plan.task_ids)
    minimum = max(PILOT_TASKS, q)
    repeats = max(PILOT_REPEATS, plan.pilot_repeats)
    pilot = costs(plan.model_copy(update={"pilot_scope": "full"}), minimum, 0, repeats)
    pilot["repeats"] = repeats
    report = {
        "topic": plan.topic,
        "pilot_id": plan.pilot,
        "report_id": token,
        "profiles": len(plan.profiles),
        "arms": len(plan.arms),
        "contrast": [a.id for a in plan.arms[:2]],
        "metric": metric,
        "sdd": plan.sdd,
        "effect": effect,
        "target": target,
        "alpha": plan.design.alpha,
        "max_runs": plan.max_runs,
        "max_judge_calls": plan.max_judge_calls,
        "current": costs(plan, q, plan.main_repeats),
        "pilot_k": plan.pilot_repeats,
        "observed": len(rows),
        "independent": len(families),
        "pilot_screen": pilot,
        "reasons": list(issues),
        "estimates": [],
        "projection": None,
    }

    def stop(status, text):
        report["status"] = status
        report["reasons"].append(text)
        return report

    if len(families) != q:
        return stop(
            "review",
            "Aynı vakadan türetilen sorular var. Her aileden bağımsız bir örnek seçip yeniden kalibre edin.",
        )
    if issues:
        return stop(
            "review",
            "Önce kalibrasyon uyarılarını çözün. İncelenmemiş veriden güç hesabı yapılmadı.",
        )
    if not rows:
        return stop("waiting", "Doğrulanmış kalibrasyon yok. Önce mevcut pilotu sınayın.")
    if plan.pilot_scope == "standard":
        return stop(
            "extend",
            "Standart pilot eşleşmemiş yöntemler içerir. Güç tahmini için tam kapsamlı pilot gerekir.",
        )
    estimates = estimate(plan, rows, metric)
    if q < PILOT_TASKS or plan.pilot_repeats < PILOT_REPEATS:
        return stop(
            "extend",
            "Pilot küçük. Soru farklarıyla aynı sorudaki rastlantısal değişimi güvenilir biçimde ayırmak için pilotu genişletin.",
        )
    if any(e["within"] <= 0 for e in estimates):
        return stop(
            "review",
            "En az bir profilde tekrarlar hiç değişmiyor. Ölçümü ve uç değerleri kontrol edin.",
        )
    report["estimates"] = estimates
    if effect is None:
        return stop("threshold", "Kararı değiştirecek en küçük farkı belirleyin.")
    report["projection"] = project(plan, estimates, effect, target)
    if q >= MIN_MAIN:
        report["current_power"] = float(
            power(
                q,
                max(e["between"] + e["within"] / plan.main_repeats for e in estimates),
                effect,
                plan.design.alpha / len(estimates),
            )
        )
    report["sensitivity"] = project(plan, estimates, effect, target, 1.5)["required"]
    chosen = report["projection"]["required"]
    if not chosen:
        return stop("range", "Arama sınırında hedef güce ulaşılamadı.")
    limiting = estimates[chosen["limiting_profile"]]
    share = limiting["between"] / (limiting["between"] + limiting["within"] / chosen["repeats"])
    report["reasons"].append(
        f"Sınırlayıcı profilde tahmini değişkenliğin %{share * 100:.0f} kadarı soru farklarından geliyor."
    )
    report["reasons"].append(
        "Yeni sorular bu bileşenin ortalamaya etkisini azaltır. Tekrarlar aynı sorudaki oynaklığı azaltır."
    )
    report["reasons"].append(
        f"{chosen['questions']} bağımsız soru ve kol başına {chosen['repeats']} ana tekrar. Yeni sürümde pilot dahil {chosen['runs']} koşu ve {chosen['judge_calls']} hakem isteği."
    )
    if not chosen["fits"]:
        return stop("budget", "Hedef için plan sınırlarını aşmak gerekiyor. Bütçe artırılmadı.")
    return stop("estimate", "Hedefe ulaşan seçeneklerden toplam koşusu en az olan plan seçildi.")


def load_design(root, **settings):
    plan = plan_for(root)
    rows, token, issues = read_pilot(root, plan)
    return plan, design(plan, rows, token=token, issues=issues, **settings)
