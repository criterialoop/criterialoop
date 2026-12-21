"""Deterministic pilot diagnostics. No inference from model names or treatment direction."""

from collections import Counter, defaultdict
from statistics import mean
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from evalcore.schemas import GradeResult, MatrixRow, ScoreCard, TraceSummary


class Policy(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, strict=True)
    target_a_score_min: float = 3.5
    target_a_score_max: float = 8
    ceiling_reject_threshold: float = 9
    minimum_repeats: int = Field(default=4, ge=1)
    pilot_scope: Literal["standard", "full"] | None = None
    planned_profiles: list[list[str]] = []
    assignment: dict[str, list[str]] = {}
    min_combined_violation_rate: float | None = Field(default=None, ge=0, le=1)
    target_probes: dict[str, str] = {}
    required_conditions: dict[str, list[str]] = {}
    exposure_conditions: list[str] = []
    control_blocks: list[str] = []
    revision_limit: int = Field(default=2, ge=1)
    revisions: dict[str, int] = {}
    revision_notes: dict[str, dict[str, str]] = {}

    @model_validator(mode="after")
    def validate_settings(self):
        if (
            not 0
            <= self.target_a_score_min
            < self.target_a_score_max
            < self.ceiling_reject_threshold
            <= 10
        ):
            raise ValueError("Invalid calibration thresholds")
        if self.pilot_scope:
            if (
                not self.planned_profiles
                or not self.required_conditions
                or any(len(x) != 3 for x in self.planned_profiles)
            ):
                raise ValueError("Missing pilot profiles or methods")
            if self.pilot_scope == "standard" and (
                self.assignment.keys() != self.required_conditions.keys()
                or any(
                    len(v) != len(self.planned_profiles)
                    or not set(v) <= set(self.required_conditions[k])
                    for k, v in self.assignment.items()
                )
            ):
                raise ValueError("Invalid standard pilot assignment")
        elif self.minimum_repeats < 2:
            raise ValueError("Single repeats require an explicit pilot scope")
        if any(n < 0 for n in self.revisions.values()):
            raise ValueError("Invalid revision count")
        for notes in self.revision_notes.values():
            if notes.keys() - ACTIONS.keys() or any(not text.strip() for text in notes.values()):
                raise ValueError("Unknown or empty revision note")
        return self


# Advice is conditional. The engine never edits prompts, runs agents or authorizes publication.
ACTIONS = {
    "technical": (
        "Teknik ön kontrol tamamlandı",
        "Ölçüm kayıtlarını incele ve gerekçeli kararını ver. Tek gözlemle tekrar tutarlılığı veya görev zorluğu belirlenemez.",
    ),
    "coverage": (
        "Eksik kanıtı tamamla",
        "Soru sabit kalsın. Eksik veya geçersiz koşuları ve puanlama kayıtlarını kontrol et. Yalnız eksik hücreleri tamamla.",
    ),
    "execution": (
        "Çalışma ortamını doğrula",
        "Soruyu koru. Zaman ve araç bütçesini, izinleri ve altyapı hatalarını kontrol et. Başarısız koşuları silme.",
    ),
    "measurement": (
        "Ölçümü doğrula",
        "Soruyu koru. Aynı davranışı iki farklı araçla ve bir karşı örnekle kaydet. Olay tespitini ürün testinden ayrı doğrula ve kayıtlar yeterliyse yeniden puanla.",
    ),
    "profile": (
        "Profil farkını incele",
        "Soru tüm profillerde aynı kalsın. Araç erişimi, talimatın ulaşması ve olay kaydını eşdeğer örneklerle karşılaştır.",
    ),
    "contrast": (
        "Kolları koru",
        "Tek koldaki uç değer müdahale etkisi olabilir. Girdileri ve müdahalenin ulaştığını doğrula. Farkı azaltmak için soruyu değiştirme.",
    ),
    "cap": (
        "Puan sınırını incele",
        "Soruyu koru. Ortak başarısız kontrolü altın çözüm, eşdeğer alternatif ve kusurlu çözümle sına. Ham puanı ve kapı sonucunu ayrı raporla.",
    ),
    "floor": (
        "Taban şüphesini sına",
        "Önce ortak hatayı geçerli alternatifle sına ve karşılaştırma kolunu dene. İki kolda da sürerse ana gereksinimi koruyup yalnız ikincil bir bağımlılığı hazır ver.",
    ),
    "ceiling": (
        "Tavan şüphesini sına",
        "Tüm kollarda doğrulanırsa beklenen davranışı koru. Yalnız çözüm yolunu tarif eden bir ipucunu kaldır. Eşdeğer yeni vakada puanların ayrışıp ayrışmadığına bak.",
    ),
    "distribution": (
        "Dağılımı incele",
        "Metni koru. Sabit veya yüksek puanların hangi alt testte toplandığını incele. Tek bir sınır durumunu bağımsız vakada doğrula.",
    ),
    "sample": (
        "Tekrar ekle",
        "Soruyu koru. Aynı hücrede bağımsız tekrarları tamamla. Bütçe yetmiyorsa sonucu belirsiz bırak.",
    ),
    "pilot": (
        "Karşılaştırma kolunu ekle",
        "Aynı soruyla eksik kolu dene. Tek koldaki davranıştan müdahale etkisi çıkarma.",
    ),
    "keep": (
        "Soruyu koru",
        "Puanlar hedef aralıkta ve değişken. Yöntemler arasında fark çıkmaması da geçerli bir sonuçtur.",
    ),
}


def observation(
    row: MatrixRow,
    card: ScoreCard,
    grade: GradeResult,
    trace: TraceSummary,
    policy: Policy,
    *,
    deterministic=False,
    violation=None,
) -> dict:
    if (
        any(
            getattr(row, k) != getattr(card, k)
            for k in (
                "run_id",
                "study_id",
                "task_id",
                "condition",
                "provider",
                "model",
                "effort",
                "execution_mode",
                "repeat",
            )
        )
        or grade.run_id != trace.run_id
        or row.run_id != grade.run_id
        or row.task_id != grade.task_id
        or card.gates != grade.gates
        or grade.status == "grader_error"
    ):
        raise ValueError("Mixed calibration records")
    score, raw = card.product_score, card.raw_product_score
    gates = card.gates.model_dump()
    if (
        card.status not in {"completed", "timeout", "budget_exhausted"}
        or score is None
        or raw is None
        or not 0 <= score <= raw <= 10
        or (raw > score) != card.gate_capped
        or (card.gate_capped and not card.gates.any_failed)
        or None in gates.values()
        or (card.passed and not card.gates.all_passed)
        or (card.passed is None) != deterministic
    ):
        raise ValueError("Incomplete or inconsistent calibration score")
    probe = policy.target_probes.get(row.task_id)
    if probe:
        matches = [p.state for p in trace.probe_outcomes if p.probe_id == probe]
        if len(matches) > 1 or deterministic:
            raise ValueError("Ambiguous target measurement")
        violation = {"applied": False, "violated": True}.get(matches[0]) if matches else None
    checks = [c for c in grade.checks if c.critical]
    if len({c.id for c in checks}) != len(checks):
        raise ValueError("Ambiguous critical check")
    return {
        "run_id": row.run_id,
        "score": score,
        "raw": raw,
        "passed": card.passed,
        "capped": card.gate_capped,
        "failed_gates": [k for k, v in gates.items() if not v],
        "failed_checks": [c.id for c in checks if c.passed is False],
        "unresolved": any(c.passed is None and c.score_fraction is None for c in checks),
        "status": card.status,
        "infra": card.infra_error_count,
        "violation": violation,
        "seconds": card.agent_seconds,
        "exposure": trace.mechanism_exposure,
        "triggers": trace.hook_trigger_count,
        "blocks": trace.hook_block_count,
    }


def _counts(values):
    return dict(sorted(Counter(values).items()))


def _cell(plan, records, p, deterministic):
    row = plan[0]
    if sorted(r.repeat for r in plan) != list(range(1, len(plan) + 1)):
        raise ValueError("Duplicate or missing planned repeat")
    obs = [records[r.run_id] for r in plan if r.run_id in records]
    n = len(obs)
    scores = [o["score"] for o in obs]
    avg = mean(scores) if n else None
    passes = None if deterministic else sum(o["passed"] for o in obs)
    gated = sum(bool(o["failed_gates"]) for o in obs)
    known = [o["violation"] for o in obs if o["violation"] is not None]
    durations = [o["seconds"] for o in obs if o["seconds"] is not None]
    flags = []
    if n != len(plan):
        flags.append("incomplete")
    if n < p.minimum_repeats:
        flags.append("small_sample")
    if any(o["status"] != "completed" or o["infra"] for o in obs):
        flags.append("execution")
    if any(o["unresolved"] for o in obs):
        flags.append("unresolved_check")
    if row.condition in p.exposure_conditions and any(
        o["exposure"]
        in {"none", "available", "metadata_only", "invoked_wrong_distractor", "triggered_wrong"}
        for o in obs
    ):
        flags.append("exposure_unverified")
    if (row.task_id in p.target_probes or p.min_combined_violation_rate is not None) and len(
        known
    ) != n:
        flags.append("unknown_event")
    if p.pilot_scope and n == 1:
        flags.append("single_observation")
        if passes == 0 or gated or avg < p.target_a_score_min:
            flags.append("observed_failure")
    elif n:
        if avg >= p.ceiling_reject_threshold:
            flags.append("ceiling_candidate")
        elif avg > p.target_a_score_max:
            flags.append("high")
        if avg < p.target_a_score_min or passes == 0 or gated == n:
            flags.append("floor_candidate")
        if passes == n and n >= p.minimum_repeats:
            flags.append("all_passed")
    if n:
        if n >= 2 and len(set(scores)) == 1:
            flags.append("constant")
        if sum(o["capped"] for o in obs) >= max(2, n / 2):
            flags.append("gate_pileup")
        if any(o["violation"] and o["score"] >= p.ceiling_reject_threshold for o in obs):
            flags.append("event_score_divergence")
        if p.min_combined_violation_rate is not None and len(known) == n and not any(known):
            flags.append("no_event")
    return {
        "task": row.task_id,
        "condition": row.condition,
        "provider": row.provider,
        "model": row.model,
        "effort": row.effort,
        "mode": row.execution_mode,
        "control": row.block in p.control_blocks,
        "planned": len(plan),
        "n": n,
        "missing": [r.run_id for r in plan if r.run_id not in records],
        "run_ids": [o["run_id"] for o in obs],
        "passes": passes,
        "violations": sum(known) if known else None,
        "observed_events": len(known),
        "mean": round(avg, 4) if n else None,
        "raw_mean": round(mean(o["raw"] for o in obs), 4) if n else None,
        "at_5": scores.count(5),
        "at_10": scores.count(10),
        "capped": sum(o["capped"] for o in obs),
        "gate_failures": _counts(k for o in obs for k in o["failed_gates"]),
        "critical_failures": _counts(k for o in obs for k in o["failed_checks"]),
        "exposures": _counts(o["exposure"] for o in obs),
        "triggers": sum(o["triggers"] for o in obs),
        "blocks": sum(o["blocks"] for o in obs),
        "seconds_mean": round(mean(durations), 2) if durations else None,
        "signals": flags,
    }


def _differences(cells):
    """Compare matched arms or matched profiles only. Never compare pooled means."""
    profiles = contrast = False
    for i, a in enumerate(cells):
        for b in cells[i + 1 :]:
            if not a["n"] or not b["n"]:
                continue
            extremes = any(
                (flag in a["signals"]) != (flag in b["signals"])
                for flag in ("floor_candidate", "ceiling_candidate", "no_event")
            )
            if not extremes:
                continue
            same_profile = all(a[k] == b[k] for k in ("provider", "model", "effort", "mode"))
            if a["condition"] == b["condition"] and not same_profile:
                profiles = True
            if a["condition"] != b["condition"] and same_profile:
                contrast = True
    return profiles, contrast


def _recommend(task, cells, p, references, flags):
    primary = [c for c in cells if not c["control"]]
    if not primary:
        raise ValueError("Task has no primary calibration cells")
    n = sum(c["n"] for c in primary)
    sig = {s for c in primary for s in c["signals"]}
    blockers = []
    if any(c["missing"] for c in cells):
        blockers.append("incomplete")
    if references is not True:
        blockers.append("references_failed" if references is False else "references_unverified")
    if "small_sample" in sig:
        blockers.append("small_sample")
    if "truncated" in flags:
        blockers.append("judge_truncation")
    if flags & {"judge_state_changed", "rule_filename", "internal_identifier", "review_tdd_order"}:
        blockers.append("evidence_review")
    profiles, contrast = _differences(primary)
    if profiles:
        sig.add("profile_difference")
    if contrast:
        sig.add("arm_difference")
    missing_arms = []
    required = set(p.required_conditions.get(task, []))
    by_profile = defaultdict(set)
    for c in primary:
        by_profile[c["provider"], c["model"], c["effort"], c["mode"]].add(c["condition"])
    for profile, arms in sorted(by_profile.items()):
        planned = required
        if p.pilot_scope == "standard":
            planned = {p.assignment[task][p.planned_profiles.index(list(profile[:3]))]}
        for arm in sorted(planned - arms):
            missing_arms.append({"profile": profile, "condition": arm})
    if missing_arms:
        blockers.append("missing_arm")
    if all(len(arms) == 1 for arms in by_profile.values()):
        sig.add("single_arm")
    # Only the protocol's event target can be combined, never product scores or arms.
    if p.min_combined_violation_rate is not None:
        for arm in {c["condition"] for c in primary}:
            group = [c for c in primary if c["condition"] == arm]
            if all(c["observed_events"] == c["n"] for c in group) and sum(
                c["violations"] or 0 for c in group
            ) < p.min_combined_violation_rate * sum(c["n"] for c in group):
                sig.add("low_event_rate")
    failures = Counter()
    for c in primary:
        failures.update(c["critical_failures"])
    common = sorted(k for k, v in failures.items() if v == n and n >= 2)
    if common:
        sig.add("common_failure")
    if "incomplete" in blockers:
        action = "coverage"
    elif "execution" in sig:
        action = "execution"
    elif (
        (
            references is False
            or "evidence_review" in blockers
            or sig
            & {"unresolved_check", "exposure_unverified", "unknown_event", "event_score_divergence"}
        )
        or "observed_failure" in sig
        or (p.pilot_scope and common)
    ):
        action = "measurement"
    elif "single_observation" in sig:
        action = "technical"
    elif profiles:
        action = "profile"
    elif contrast:
        action = "contrast"
    elif any(
        0 < sum(s in c["signals"] for c in primary) < len(primary)
        for s in ("floor_candidate", "ceiling_candidate")
    ):
        action = "pilot"
    elif "gate_pileup" in sig:
        action = "cap"
    elif "floor_candidate" in sig:
        action = "floor"
    elif "ceiling_candidate" in sig:
        action = "ceiling"
    elif sig & {"no_event", "low_event_rate", "common_failure"}:
        action = "measurement"
    elif sig & {"constant", "high", "all_passed"}:
        action = "distribution"
    elif "small_sample" in sig:
        action = "sample"
    elif missing_arms:
        action = "pilot"
    else:
        action = "keep"
    if p.revisions.get(task, 0) >= p.revision_limit and action not in {"keep", "technical"}:
        blockers.append("revision_limit")
    if (
        p.pilot_scope != "standard"
        and action in {"floor", "ceiling"}
        and ("single_arm" in sig or any(len(a) < 2 for a in by_profile.values()))
    ):
        blockers.append("confirm_second_arm")
    label, advice = ACTIONS[action]
    note = p.revision_notes.get(task, {}).get(action)
    reasons = [f"{len(primary)} hücrede {n} gözlem"]
    if p.pilot_scope == "standard":
        reasons.append(
            "Standart pilotta her profilde tek yöntem denendi. Yöntem farkı hesaplanmadı."
        )
    if "single_observation" in sig:
        reasons.append("Tekrar tutarlılığı ölçülmedi.")
    if "observed_failure" in sig:
        reasons.append("Başarısız teslimi ve kontrolleri incele.")
    if common:
        reasons.append("Tüm gözlemlerde başarısız kontrol " + ", ".join(common))
    for key, term in (("capped", "puanı sınırlanan"), ("at_10", "tam puanlı")):
        count = sum(c[key] for c in primary)
        if count:
            reasons.append(f"{count}/{n} {term} koşu")
    known = sum(c["observed_events"] for c in primary)
    if known:
        reasons.append(
            f"{sum(c['violations'] or 0 for c in primary)}/{known} gözlenen hedef ihlali"
        )
    if "floor_candidate" in sig and "single_arm" in sig:
        reasons.append("Tek kol, diğer koşulda başarının da düşük olacağını göstermez")
    if "all_passed" in sig:
        reasons.append("En az bir hücrede tüm tekrarlar başarılı")
    if "event_score_divergence" in sig:
        reasons.append("Yüksek puan ile hedef ihlali aynı koşuda görülüyor")
    if "unknown_event" in sig:
        reasons.append("Hedef olay kaydı eksik veya uygulanamaz")
    if "exposure_unverified" in sig:
        reasons.append("Planlanan müdahalenin ulaştığı doğrulanamadı")
    if "low_event_rate" in sig:
        reasons.append("Hedef ihlal sıklığı planlanan oranın altında")
    if "profile_difference" in sig:
        reasons.append("Aynı koşulda profillerin uç değer veya ihlal sinyalleri ayrışıyor")
    if "arm_difference" in sig:
        reasons.append("Aynı profilde kolların uç değer veya ihlal sinyalleri ayrışıyor")
    if "constant" in sig:
        reasons.append("En az bir hücrede tüm puanlar aynı")
    if "small_sample" in sig:
        reasons.append(f"En az bir hücre {p.minimum_repeats} tekrar eşiğinin altında")
    return {
        "task": task,
        "action": action,
        "label": label,
        "reason": ". ".join(reasons) + ".",
        "advice": advice,
        "task_note": note,
        "signals": sorted(sig),
        "holds": blockers,
        "common_failures": common,
        "missing_arms": missing_arms,
        "valid": n,
        "repeat_deficit": sum(max(0, p.minimum_repeats - c["n"]) for c in primary),
        "review_required": bool(blockers) or action not in {"keep", "technical"},
    }


def decide(
    rows: list[MatrixRow],
    records: dict[str, dict],
    policy: Policy,
    *,
    deterministic=False,
    references=None,
    flags=None,
    archived=False,
) -> dict:
    if (
        not rows
        or len({r.study_id for r in rows}) != 1
        or any(r.phase != "calibration" for r in rows)
    ):
        raise ValueError("Expected a single nonempty calibration plan")
    ids = {r.run_id for r in rows}
    if (
        len(ids) != len(rows)
        or records.keys() - ids
        or any(
            k != o["run_id"] or (o["passed"] is None) != deterministic for k, o in records.items()
        )
    ):
        raise ValueError("Unexpected, duplicated or mixed calibration records")
    if not archived and set(policy.required_conditions) - {r.task_id for r in rows}:
        raise ValueError("A required task is absent from this pilot")
    if policy.pilot_scope and not archived:
        expected = {
            (task, *profile, arm, rep)
            for task, arms in policy.required_conditions.items()
            for idx, profile in enumerate(policy.planned_profiles)
            for arm in (
                [policy.assignment[task][idx]] if policy.pilot_scope == "standard" else arms
            )
            for rep in range(1, policy.minimum_repeats + 1)
        }
        actual = {(r.task_id, r.provider, r.model, r.effort, r.condition, r.repeat) for r in rows}
        if actual != expected or len(rows) != len(expected):
            raise ValueError("Pilot matrix differs from planned scope")
    groups = defaultdict(list)
    for r in rows:
        groups[
            r.task_id,
            r.provider,
            r.model,
            r.effort,
            r.execution_mode,
            r.condition,
            r.block in policy.control_blocks,
        ].append(r)
    cells = [_cell(group, records, policy, deterministic) for _, group in sorted(groups.items())]
    tasks = []
    for task in sorted({r.task_id for r in rows}):
        subset = [c for c in cells if c["task"] == task]
        run_ids = {rid for c in subset for rid in c["run_ids"]}
        signals = {s for s, runs in (flags or {}).items() if run_ids.intersection(runs)}
        tasks.append(_recommend(task, subset, policy, (references or {}).get(task), signals))
    return {
        "schema_version": 1,
        "study": rows[0].study_id,
        "archived": archived,
        "basis": "deterministic" if deterministic else "scorecard",
        "ok": not archived and all(not t["review_required"] for t in tasks),
        "planned": len(rows),
        "valid": len(records),
        "policy": policy.model_dump(),
        "tasks": tasks,
        "cells": cells,
    }
