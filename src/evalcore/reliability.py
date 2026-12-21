"""Final paired inference on independent questions. Never mix calibration with main runs."""

import json
import math
from collections import Counter, defaultdict
from dataclasses import dataclass
from statistics import fmean, median, stdev

from evalcore.approval import digest, plan_for, read, require
from evalcore.design import MIN_MAIN, profiles
from evalcore.evidence import load_result
from evalcore.research import example
from evalcore.runner import verified_runs
from evalcore.schemas import GradeResult, JudgeResult, ScoreCard, TraceSummary

LABELS = {
    "benefit": "Fayda destekleniyor",
    "harm": "Zarar destekleniyor",
    "equivalent": "Pratik eşdeğerlik destekleniyor",
    "uncertain": "Kanıt yetersiz",
}
TITLES = {
    "time": "Toplam süre",
    "success": "Başarı",
    "preserved": "Tam başarı",
    "regression": "Gerileme",
}
FRACTIONS = (0.05, 0.1, 0.2, 0.4, 0.6, 0.8, 0.95, 0.999)


# Fixed before sampling. More weight on moderate fractions for one binary pair per question.
SINGLE_PAIR = (0.10, 0.20, 0.25, 0.30, 0.35, 0.40, 0.50, 0.75, 0.999)


@dataclass(frozen=True)
class Trial:
    task: str
    profile: tuple[str, str, str]
    arm: str
    repeat: int
    success: bool
    seconds: float | None = None
    regression: bool | None = None
    completed: bool = True
    checkpoint: bool = True


def bounded(values, alpha, fractions=FRACTIONS):
    """Invert two one-sided mixture e-tests on a mean in [-100,100].

    For H0: E[X] <= u, each factor 1-f+f*(1+X)/(1+u) has expectation
    <= 1 for X in [-1,1]. Independence across tasks gives the product bound.
    """
    import numpy as np

    x = np.asarray(values, dtype=float) / 100
    require(len(x) > 0 and np.all(np.isfinite(x) & (abs(x) <= 1)), "Invalid paired rate difference")
    f = np.asarray(fractions)[:, None]
    limit = math.log(2 / alpha)

    def side(sign):
        points, counts = np.unique(1 + sign * x, return_counts=True)

        def wealth(u):
            logs = (np.log(1 - f + f * points / (1 + u)) * counts).sum(axis=1)
            return float(np.logaddexp.reduce(logs)) - math.log(len(f))

        lo, hi = -1.0, 1.0
        for _ in range(51):
            mid = (lo + hi) / 2
            if wealth(mid) >= limit:
                lo = mid
            else:
                hi = mid
        return lo * 100, wealth(0)

    left, up = side(1)
    right, down = side(-1)
    return left, -right, min(1.0, 2 * math.exp(-max(0.0, up, down)))


def interval(values, kind, alpha):
    if kind != "time":
        return bounded(values, alpha)
    from scipy.stats import t

    se = stdev(values) / math.sqrt(len(values))
    if se == 0:
        return None
    avg = fmean(values)
    radius = float(t.isf(alpha / 2, len(values) - 1)) * se
    return avg - radius, avg + radius, float(2 * t.sf(abs(avg / se), len(values) - 1))


def classify(low, high, margin, guard):
    if margin is None or (not guard and margin <= 0):
        return "unset"
    if high < -margin:
        return "harm"
    if guard:
        return "safe" if low > -margin else "uncertain"
    if low > margin:
        return "benefit"
    if low > -margin and high < margin:
        return "equivalent"
    return "uncertain"


def metric(kind, margin, tasks, pairs, alpha, count, eligible, *, single=False, bound=None):
    guard = kind in {"preserved", "regression"}
    result = {
        "kind": kind,
        "title": TITLES[kind],
        "margin": margin,
        "guard": guard,
        "unit": "sn" if kind == "time" else "yüzde puan",
        "direction": "B − A" if kind in {"success", "preserved"} else "A − B",
        "method": "paired-t" if kind == "time" else "bounded-mixture",
        "interval": None,
        "p_adjusted": None,
        "effect": None,
        "verdict": "uncertain",
    }
    if single:
        result["method"] = "bounded-single"
    if bound:
        result.update(method="bounded-time", runtime_bound=bound.model_dump())
    if pairs is None:
        result["reason"] = "Tamamlanmamış koşu var. Bu ölçüt için eksik veriyi sıfır saymadık."
        return result
    diffs = [(b - a if result["direction"] == "B − A" else a - b) for a, b in pairs]
    require(all(math.isfinite(v) for v in diffs), "Non-finite differences")
    avg = fmean(diffs)
    summary = [
        {"task": task, "a": a, "b": b, "effect": d}
        for task, (a, b), d in zip(tasks, pairs, diffs, strict=True)
    ]
    result.update(
        a=fmean(a for a, b in pairs),
        b=fmean(b for a, b in pairs),
        effect=avg,
        tasks=summary,
        positive=sum(d > 0 for d in diffs),
        negative=sum(d < 0 for d in diffs),
        ties=diffs.count(0),
    )
    if len(diffs) > 1:
        leaves = [avg + (avg - v) / (len(diffs) - 1) for v in diffs]
        influence = max(range(len(diffs)), key=lambda i: abs(leaves[i] - avg))
        result["sensitivity"] = {
            "low": min(leaves),
            "high": max(leaves),
            "task": tasks[influence],
            "without": leaves[influence],
            "flips": min(leaves) < 0 < max(leaves),
        }
    if not eligible:
        result["reason"] = (
            "Bağımsız soru koşulu karşılanmadı. Yalnız gözlenen ortalamaları gösteriyoruz."
        )
        return result
    if bound:
        # If both arm durations lie in [0,T], the question difference lies in [-T,T].
        lo, hi, p = bounded([v / bound.seconds * 100 for v in diffs], alpha / count)
        bounds = (lo / 100 * bound.seconds, hi / 100 * bound.seconds, p)
    elif single:
        bounds = bounded(diffs, alpha / count, SINGLE_PAIR)
    else:
        bounds = interval(diffs, kind, alpha / count)
    if bounds is None:
        result["reason"] = "Bütün sorularda süre farkı aynı. Değişkenlik tahmin edilemedi."
        return result
    low, high, p = bounds
    require(all(math.isfinite(v) for v in bounds) and low <= high and 0 <= p <= 1, "Invalid bounds")
    verdict = classify(low, high, margin, guard)
    result.update(interval=[low, high], p_adjusted=min(1.0, p * count), verdict=verdict)
    result["reason"] = {
        "unset": "Karar için gerekli eşik planda tanımlanmamış.",
        "harm": "Aralığın tamamı kabul edilebilir kaybın ötesinde.",
        "safe": "Aralığın alt ucu izin verilen kayıp sınırının üzerinde.",
        "benefit": "Aralığın tamamı anlamlı kazanç eşiğinin üzerinde.",
        "equivalent": "Aralığın tamamı önceden belirlenen iki eşik arasında.",
        "uncertain": (
            "İzin verilenden daha büyük bir kayıp olasılığı dışlanamıyor."
            if guard
            else "Aralık birden fazla pratik sonuçla uyumlu. Kesin bir yön seçemiyoruz."
        ),
    }[verdict]
    return result


def tail_stress(q, timeout, alpha):
    # Upper frequency compatible with seeing zero events in q independent draws.
    # This is a hypothetical sensitivity policy, never a fitted tail distribution.
    frequency = -math.expm1(math.log(alpha) / q)
    return {"frequency": frequency, "seconds": timeout * frequency, "timeout": timeout}


def repeated_timings(groups, tasks, arms, profile):
    # Do not infer dependence from identical binary scores or rounded timings.
    signatures = Counter()
    for task in tasks:
        signature = tuple(
            tuple(sorted(r.seconds for r in groups[profile, task, arm].values()))
            for arm in arms[:2]
        )
        if any(t != round(t, 3) for times in signature for t in times):
            signatures[signature] += 1
    return (
        sum(n for n in signatures.values() if n > 1)
        if sum(n > 1 for n in signatures.values()) >= 2
        else 0
    )


def stress_test(m, timeout, alpha, comparisons):
    """Veto fragile conclusions. Keep original estimates and nominal intervals visible."""
    if not m["interval"]:
        return
    values = [item["effect"] for item in m["tasks"]]
    low, high = m["interval"]
    baseline = m["verdict"]
    m["nominal_verdict"] = baseline
    if m.get("method") == "bounded-time":
        return
    if m["kind"] == "time":
        stress = tail_stress(len(values), timeout, alpha)
        low -= stress["seconds"]
        high += stress["seconds"]
        stress.update(range=[low, high], median=median(values))
        m["tail"] = stress
        reason = (
            "Bir çağrı süresi kadar seyrek bir gecikme veya kazanç, süre kararını değiştirebilir."
        )
    elif baseline in {"benefit", "harm", "safe", "equivalent"}:
        # For each fixed q-1 the mixture bounds are coordinatewise monotone.
        # Removing a maximum minimizes the lower end, a minimum maximizes the upper.
        fractions = SINGLE_PAIR if m.get("method") == "bounded-single" else FRACTIONS
        reduced = sorted(values)
        if baseline != "harm":
            low = min(low, bounded(reduced[:-1], alpha / comparisons, fractions)[0])
        if baseline in {"harm", "equivalent"}:
            high = max(high, bounded(reduced[1:], alpha / comparisons, fractions)[1])
        m["deletion_range"] = [low, high]
        reason = "Tek bir soru çıkarıldığında oran için aynı karar desteklenmiyor."
    else:
        return
    if (
        baseline in {"benefit", "harm", "safe", "equivalent"}
        and classify(low, high, m["margin"], m["guard"]) != baseline
    ):
        m.update(verdict="uncertain", reason=reason)


def decide(metrics, issues):
    if issues:
        return "uncertain", " ".join(issues)
    primary = metrics[0]
    guards = metrics[1:]
    losses = {
        "time": "Toplam süre kabul edilen sınırdan fazla uzadı.",
        "success": "Başarı oranındaki düşüş sınırı aştı.",
        "preserved": "Tam başarı oranındaki düşüş sınırı aştı.",
        "regression": "Gerileme oranındaki artış sınırı aştı.",
    }
    harm = [losses[m["kind"]] for m in metrics if m["verdict"] == "harm"]
    if harm:
        if primary["verdict"] == "benefit":
            harm.insert(0, "Süre kısaldı.")
        return "harm", " ".join(harm)
    if primary["verdict"] not in ("equivalent", "benefit"):
        return "uncertain", primary["reason"]
    if guards and guards[0]["b"] == 0:
        return "uncertain", "İkinci yöntem hiçbir koşuda tam başarı sağlayamadı."
    missing = [m["title"] for m in guards if m["verdict"] != "safe"]
    if missing:
        return "uncertain", ", ".join(
            missing
        ) + " için kabul edilebilir kayıp sınırının korunduğu gösterilemedi."
    if primary["verdict"] == "equivalent":
        return "equivalent", primary["title"] + " farkı pratik eşdeğerlik aralığında." + (
            " İki kalite sınırı da karşılandı." if guards else ""
        )
    return "benefit", primary["title"] + " kazancı seçilen farkı aşıyor." + (
        " İki kalite sınırı da karşılandı." if guards else ""
    )


def analyze(plan, rows, *, synthetic=False):
    tasks = plan.task_ids
    families = {plan.design.families.get(t, t).strip().casefold() for t in tasks}
    arms = [a.id for a in plan.arms]
    settings = profiles(plan)
    groups = defaultdict(dict)
    task_set = set(tasks)
    k = plan.main_repeats
    require(len(rows) == plan.costs["main"], "Ana deney matrisi eksik veya fazla.")
    for r in rows:
        require(
            r.task in task_set
            and r.profile in settings
            and r.arm in arms
            and type(r.repeat) is int
            and 1 <= r.repeat <= k
            and all(type(x) is bool for x in (r.success, r.completed, r.checkpoint)),
            "Geçersiz koşu kimliği veya sonuç.",
        )
        group = groups[r.profile, r.task, r.arm]
        require(r.repeat not in group, "Yinelenen tekrar.")
        require(r.completed or not r.success, "Tamamlanmayan koşu başarı sayılamaz.")
        if plan.sdd and r.completed:
            require(
                type(r.seconds) in (float, int)
                and math.isfinite(r.seconds)
                and r.seconds > 0
                and type(r.regression) is bool
                and not (r.success and r.regression),
                "Geçersiz SDD ölçümü.",
            )
        group[r.repeat] = r
    policy = plan.design
    metrics = (
        [
            ("time", policy.minimum_seconds),
            ("preserved", policy.max_success_loss_pp),
            ("regression", policy.max_regression_increase_pp),
        ]
        if plan.sdd
        else [("success", plan.minimum_gain_pp or None)]
    )
    count = len(metrics) * len(settings)
    common = []
    if len(families) != len(tasks):
        common.append("Aynı vaka ailesinden birden fazla soru var.")
    if len(families) < MIN_MAIN:
        common.append(
            f"{len(families)} bağımsız vaka var. Projenin ana deney alt sınırı {MIN_MAIN}."
        )
    output = []
    for profile in settings:
        selected = [r for t in tasks for arm in arms[:2] for r in groups[profile, t, arm].values()]
        incomplete = sum(not r.completed for r in selected)
        checkpoint = sum(not r.checkpoint for r in selected)
        issues = common.copy()
        bound = policy.runtime_bound
        breached = bool(bound and any(r.completed and r.seconds > bound.seconds for r in selected))
        if breached:
            issues.append(
                "Belgelenen toplam süre sınırı aşıldı. Hiçbir gözlem kırpılmadı. Karar durduruldu."
            )
        duplicates = 0
        if plan.sdd and not incomplete and not common:
            duplicates = repeated_timings(groups, tasks, arms, profile)
            if duplicates:
                issues.append(
                    f"{duplicates} soruda süre kayıtları birebir tekrar ediyor. Bağımsızlık doğrulanana kadar karar verilmiyor."
                )
        if plan.sdd and incomplete:
            issues.append(f"{incomplete} koşu tamamlanmadı. Süre ve gerileme yorumu askıda.")
        if plan.sdd and checkpoint:
            issues.append(
                f"{checkpoint} koşuda planlama belgelerinin koddan önce hazırlandığı doğrulanamadı."
            )

        def pairs_for(kind, incomplete=incomplete, profile=profile):
            if incomplete and kind in {"time", "regression"}:
                return None

            def value(r):
                if kind == "time":
                    return r.seconds
                return 100.0 * (r.regression if kind == "regression" else r.success)

            return [
                tuple(fmean(value(r) for r in groups[profile, t, arm].values()) for arm in arms[:2])
                for t in tasks
            ]

        estimates = [
            metric(
                kind,
                margin,
                tasks,
                pairs_for(kind),
                policy.alpha,
                count,
                not common and not duplicates and not breached,
                single=kind == "success" and k == 1,
                bound=bound if kind == "time" else None,
            )
            for kind, margin in metrics
        ]
        if breached:
            for m in estimates:
                m["reason"] = "Toplam süre üst sınırı ihlal edildi. Aralık hesaplanmadı."
        if plan.sdd and not any(r.success for r in selected):
            issues.append("İki yöntemde de tam başarı yok. Süre kazancı tek başına yorumlanamaz.")
        for m in estimates:
            stress_test(m, plan.timeout_seconds, policy.alpha, count)
            m["direction"] = (
                f"{arms[1]} − {arms[0]}" if m["direction"] == "B − A" else f"{arms[0]} − {arms[1]}"
            )
        verdict, reason = decide(estimates, issues)
        output.append(
            {
                "profile": list(profile),
                "verdict": verdict,
                "label": LABELS[verdict],
                "reason": reason,
                "incomplete": incomplete,
                "checkpoint_failures": checkpoint,
                "repeated_timings": duplicates,
                "metrics": estimates,
            }
        )
    kinds = {p["verdict"] for p in output}
    verdict = next(iter(kinds)) if len(kinds) == 1 else "uncertain"
    return {
        "schema": 3,
        "source": "synthetic" if synthetic else "main",
        "study": plan.main,
        "topic": plan.topic,
        "arms": arms[:2],
        "other_arms": arms[2:],
        "runs": len(rows),
        "compared_runs": len(tasks) * k * 2 * len(settings),
        "questions": len(tasks),
        "independent": len(families),
        "repeats": k,
        "alpha": policy.alpha,
        "comparisons": count,
        "verdict": verdict,
        "label": LABELS[verdict],
        "reason": (
            "Profillerin sonuçları farklı. Ortak bir karar verilemiyor."
            if len(kinds) > 1
            else output[0]["reason"]
            if len(output) == 1
            else "Tüm profiller aynı karar sınıfında. Gerekçeleri ayrı incele."
        ),
        "profiles": output,
    }


def sdd_trial(manifest, grade, *, human_passed=None):
    r = manifest.row
    value = grade.solution_performance["sdd"]
    old, final = value["initial_checks"], value["final_checks"]
    require(
        old
        and all(type(x) is bool for x in [*old.values(), *final.values()])
        and set(old) == {k for k in final if not k.startswith("change_")}
        and len(final) == len(grade.checks) > len(old)
        and final == {check.id: check.passed for check in grade.checks},
        "SDD kontrol sonuçları tutarsız.",
    )
    regression = sorted(k for k in old if old[k] and not final[k])
    complete = manifest.status == "completed"
    success = complete and all(old.values()) and all(final.values())
    require(
        regression == value["regressions"]
        and success is value["preserved_success"]
        and value["original_pass"] is all(old.values())
        and value["change_pass"] is (complete and all(final[k] for k in final.keys() - old.keys())),
        "SDD sonuçları yeniden üretilemedi.",
    )
    seconds = None
    planning = bool(r.condition_spec.get("plan_before_code"))
    if complete:
        roles = (["prepare"] if planning else []) + ["implement", "change"]
        require(
            [t.role for t in manifest.turns] == roles
            and all(
                t.status == "completed"
                and t.exit_code == 0
                and math.isfinite(t.agent_seconds)
                and t.agent_seconds > 0
                for t in manifest.turns
            ),
            "SDD aşamaları eksik.",
        )
        seconds = value["initial_seconds"] + value["change_seconds"]
        require(
            value["planning_seconds"] == (manifest.turns[0].agent_seconds if planning else 0)
            and value["change_seconds"] == manifest.turns[-1].agent_seconds
            and value["initial_seconds"] == sum(t.agent_seconds for t in manifest.turns[:-1])
            and manifest.agent_seconds is not None
            and math.isclose(seconds, manifest.agent_seconds, abs_tol=0.002),
            "SDD süreleri tutarsız.",
        )
    checkpoint = not planning or (
        value["pre_code_checkpoint"] is True
        and sorted(value["carried_files"]) == ["PLAN.md", "SPEC.md", "TASKS.md"]
    )
    return Trial(
        r.task_id,
        (r.provider, r.model, r.effort),
        r.condition,
        r.repeat,
        success and human_passed is not False,
        seconds,
        bool(regression) if complete else None,
        complete,
        checkpoint,
    )


def final_report(root):
    """Accept only complete main attempts, matched to their locked plan and evidence."""
    p = plan_for(root)
    folder = root / "artifacts" / p.main
    rows = []
    cards = []
    for slot, m in verified_runs(root, p.main, complete=True):
        r = m.row
        card = ScoreCard.model_validate_json(load_result(slot, "scorecard", m))
        grade = GradeResult.model_validate_json(load_result(slot, "grade", m))
        if p.judge:
            judge = JudgeResult.model_validate_json(load_result(slot, "judge", m))
            require(judge.run_id == m.run_id and judge.complete, "Hakem görüşü doğrulanamadı.")
        else:
            require(not (slot / "judge.json").exists(), "Beklenmeyen hakem kaydı.")
        trace = TraceSummary.model_validate_json(load_result(slot, "trace", m))
        require(
            r.phase == "main"
            and m.study_id == r.study_id == card.study_id == p.main
            and all(
                getattr(r, k) == getattr(card, k)
                for k in (
                    "run_id",
                    "condition",
                    "provider",
                    "model",
                    "effort",
                    "task_id",
                    "execution_mode",
                    "repeat",
                )
            )
            and m.run_id == grade.run_id == trace.run_id == card.run_id
            and grade.task_id == r.task_id
            and grade.status == "graded"
            and (card.human_passed is not None) == p.needs_review
            and not (card.passed and card.human_passed is False)
            and card.status == m.status
            and card.passed is not None
            and card.product_score is not None,
            "Koşu, hakem ve puan kayıtları uyuşmuyor.",
        )
        cards.append(card.model_dump(mode="json"))
        rows.append(
            sdd_trial(m, grade, human_passed=card.human_passed)
            if p.sdd
            else Trial(
                r.task_id,
                (r.provider, r.model, r.effort),
                r.condition,
                r.repeat,
                card.passed,
                completed=m.status == "completed",
            )
        )
    require(
        cards and cards == read(folder / "dataset.json"), "Ana veri kümesi puanlarla uyuşmuyor."
    )
    report = analyze(p, rows)
    report["evidence_id"] = digest([read(folder / "freeze.lock.json"), cards, report])
    return report


def preview(plan):
    missing = []
    if plan.sdd:
        for key, title in (
            ("minimum_seconds", "anlamlı süre farkı"),
            ("max_success_loss_pp", "kabul edilebilir tam başarı kaybı"),
            ("max_regression_increase_pp", "kabul edilebilir gerileme artışı"),
        ):
            if getattr(plan.design, key) is None:
                missing.append(title)
    elif not plan.minimum_gain_pp:
        missing.append("anlamlı başarı farkı")
    n = len({plan.design.families.get(t, t).strip().casefold() for t in plan.task_ids})
    return {
        "source": "waiting",
        "tail": tail_stress(n, plan.timeout_seconds, plan.design.alpha)
        if plan.sdd and not plan.design.runtime_bound
        else None,
        "missing": missing,
        "independent": n,
        "minimum": MIN_MAIN,
        "questions": len(plan.task_ids),
        "runs": plan.costs["main"],
        "study": plan.main,
    }


def demo(scenario):
    """A separate synthetic study for explaining decisions. Never merged into real reports."""
    require(scenario in {"benefit", "harm", "equivalent", "uncertain"}, "Unknown scenario")
    p = example("sdd")
    p.profiles = p.profiles[:1]
    p.profiles[0].id = "Örnek model"
    p.timeout_seconds = 180
    p.task_ids = [f"vaka-{i + 1:03d}" for i in range(160)]
    p.design.minimum_seconds = 15
    p.design.max_success_loss_pp = 5
    p.design.max_regression_increase_pp = 5
    p.max_runs = 3000
    p.max_judge_calls = 8000
    rows = []
    for i, task in enumerate(p.task_ids):
        for arm in ("A", "B"):
            for j in range(1, p.main_repeats + 1):
                savings = (0 if scenario == "equivalent" else 27) + (i % 11 - 5) * 2.5
                regress = j == 1 and i % 9 == 0
                failed = regress or (j == 2 and i % 5 == 0)
                if scenario == "harm" and arm == "B" and i % 2 == 0 and j in (3, 4):
                    regress = failed = True
                if scenario == "uncertain" and arm == "B" and i % 6 == 0 and j == 4:
                    failed = True
                rows.append(
                    Trial(
                        task,
                        profiles(p)[0],
                        arm,
                        j,
                        not failed,
                        125 + i % 9 + j - (savings if arm == "B" else 0),
                        regress,
                    )
                )
    return analyze(p, rows, synthetic=True)


def markdown(report):
    lines = [
        "# İstatistiksel güvenilirlik",
        "",
        f"{report['study']} · {report['independent']} bağımsız vaka · {report['repeats']} tekrar · {report['compared_runs']} karşılaştırılan koşu",
        "",
        f"**{report['label']}**",
        report["reason"],
        "",
        f"İlk iki yöntem · {' ve '.join(report['arms'])}. Pozitif fark ikinci yöntem lehine.",
        f"Tüm aralıklar için güven düzeyi %{(1 - report['alpha']) * 100:g} · {report['comparisons']} karşılaştırma. Bonferroni düzeltmesi uygulandı.",
    ]
    if report["source"] == "synthetic":
        lines.insert(0, "**YAPAY ÖRNEK**")
    if report["other_arms"]:
        lines.append("Karara dahil edilmeyen yöntemler · " + ", ".join(report["other_arms"]))
    for profile in report["profiles"]:
        lines.extend(
            ["", "## " + " · ".join(profile["profile"]), profile["label"], profile["reason"]]
        )
        for m in profile["metrics"]:
            lines.extend(["", f"### {m['title']}", m["reason"]])
            if m["effect"] is not None:
                lines.append(
                    f"İlk yöntem {m['a']:.3f}, ikinci yöntem {m['b']:.3f}, fark {m['effect']:+.3f} {m['unit']}."
                )
                lines.append(
                    f"İkinci yöntem lehine {m['positive']}, aleyhine {m['negative']}, eşit {m['ties']} soru."
                )
            if m["margin"] is not None:
                lines.append(f"Önceden seçilen eşik {m['margin']:g} {m['unit']}.")
            if m["interval"]:
                l, h = m["interval"]
                lines.append(
                    f"Güven aralığı [{l:.3f}, {h:.3f}] {m['unit']}. Sıfır farka karşı düzeltilmiş p = {m['p_adjusted']:.4g}."
                )
            if "runtime_bound" in m:
                cap = m["runtime_bound"]
                lines.append(
                    f"Koşu başına belgelenen toplam süre sınırı {cap['seconds']:g} sn. Dayanak · {cap['evidence']}"
                )
            if m["method"] == "bounded-single":
                lines.append(
                    "Soru başına tek denemeye göre önceden sabitlenmiş oran aralığı kullanıldı."
                )
            if "tail" in m:
                s = m["tail"]
                lines.append(
                    f"Soru farklarının medyanı {s['median']:.2f} sn. {s['timeout']} sn’lik tek çağrı için varsayımsal sıklık %{100 * s['frequency']:.3f}. Duyarlılık aralığı [{s['range'][0]:.2f}, {s['range'][1]:.2f}] sn. Bu bir stres senaryosudur."
                )
            if "deletion_range" in m:
                lines.append("Oran kararı her seferinde bir soru çıkarılarak da sınandı.")
            if "sensitivity" in m:
                s = m["sensitivity"]
                lines.append(
                    f"Birer vaka çıkarıldığında ortalama fark {s['low']:.3f} ile {s['high']:.3f} arasında."
                )
    lines.extend(
        [
            "",
            "Her soru eşit ağırlıklı. Oranlar ve belgelenmiş üst sınırı olan süreler için sınırlı ortalama aralıkları kullanılır. Diğer sürelerde eşleştirilmiş t yaklaşımı ve seyrek olay kontrolü uygulanır. Bağımsız ve temsili soru örneklemesi varsayılır. Sonuçlar incelenen görevlerle ve model profilleriyle sınırlıdır.",
        ]
    )
    return "\n\n".join(x for x in lines if x) + "\n"


def export(root):
    from evalcore.scheduler.provider import atomic_write_json

    report = final_report(root)
    folder = root / "artifacts" / report["study"]
    files = {
        "reliability": folder / "reliability.json",
        "reliability_text": folder / "GUVENILIRLIK.md",
    }
    atomic_write_json(
        files["reliability"], json.dumps(report, ensure_ascii=False, allow_nan=False, indent=2)
    )
    atomic_write_json(files["reliability_text"], markdown(report))
    return files
