"""Bilingual report generator (`RAPOR.md` / `REPORT.md` + interactive HTML + CSV/JSON)."""

from __future__ import annotations

import csv
import json
from collections import defaultdict
from html import escape
from pathlib import Path
from statistics import mean, median
from typing import Any

from evalcore.config import load_study_spec
from evalcore.probes.builtin import compute_exposure_adherence_delta
from evalcore.schemas import ScoreCard
from evalcore.scoring import compute_pass_at_1, compute_pass_pow_k


def _fmt_num(val: float | None, decimals: int = 2, suffix: str = "") -> str:
    if val is None:
        return "—"
    return f"{val:.{decimals}f}{suffix}"


def _ordered_conditions(study_cfg: dict[str, Any], cards: list[ScoreCard]) -> list[str]:
    seen = list(study_cfg.get("conditions") or [])
    for c in cards:
        if c.condition not in seen:
            seen.append(c.condition)
    return seen


def _summarize_group(cards: list[ScoreCard], *, k: int = 4) -> dict[str, Any]:
    scored = [c.product_score for c in cards if c.product_score is not None]
    proc = [c.process_score for c in cards if c.process_score is not None]
    secs = [c.agent_seconds for c in cards if c.agent_seconds is not None]
    costs = [c.api_equivalent_cost_usd for c in cards if c.api_equivalent_cost_usd is not None]
    adh = [c.adherence_rate for c in cards if c.adherence_rate is not None]
    passed = sum(1 for c in cards if c.passed is True)
    evaluated = sum(1 for c in cards if c.passed is not None)
    p1 = compute_pass_at_1(cards)
    pk = compute_pass_pow_k(cards, k=k)
    total_cost = sum(costs) if costs and len(costs) == len(cards) else None
    cost_per_pass = (total_cost / passed) if (total_cost is not None and passed > 0) else None
    return {
        "n": len(cards),
        "passed": passed,
        "evaluated": evaluated,
        "pass_at_1": p1 * 100.0 if p1 is not None else None,
        "pass_pow_k": (
            f"{pk['consistent_cells']}/{pk['total_cells']}"
            if pk["total_cells"]
            else "—"
        ),
        "avg_product": mean(scored) if scored else None,
        "avg_process": mean(proc) if proc else None,
        "median_seconds": median(secs) if secs else None,
        "total_cost_usd": total_cost,
        "known_cost_usd": sum(costs) if costs else None,
        "priced": len(costs),
        "cost_per_pass_usd": cost_per_pass,
        "avg_adherence": (100.0 * mean(adh)) if adh else None,
        "infra_errors": sum(c.infra_error_count for c in cards),
        "agent_errors": sum(c.agent_error_count for c in cards),
        "avg_reads_before_edit": mean(c.read_steps_before_first_edit for c in cards) if cards else None,
        "self_verified_pct": (
            100.0 * sum(1 for c in cards if c.self_verified_after_last_edit) / len(cards)
            if cards
            else None
        ),
    }


def _render_markdown(
    lang: str,
    study_id: str,
    spec: dict[str, Any],
    cards: list[ScoreCard],
) -> str:
    is_tr = lang == "tr"
    study_cfg = (spec.get("studies") or {}).get(study_id, {})
    study_title = str(study_cfg.get("title") or study_id)
    k = int(study_cfg.get("repetitions") or 4)
    conditions = _ordered_conditions(study_cfg, cards)

    by_cond: dict[str, list[ScoreCard]] = defaultdict(list)
    by_task: dict[str, list[ScoreCard]] = defaultdict(list)
    by_model_cond: dict[tuple[str, str, str], list[ScoreCard]] = defaultdict(list)
    for c in cards:
        by_cond[c.condition].append(c)
        by_task[c.task_id].append(c)
        by_model_cond[(c.provider, c.model, c.condition)].append(c)

    title = f"# {study_title} (`{study_id}`)"
    other_link = (
        "[English Report](REPORT.md) · [Etkileşimli HTML](reports/rapor.html) · [Protokol](docs/PROTOCOL.md)"
        if is_tr
        else "[Türkçe Rapor](RAPOR.md) · [Interactive HTML](reports/report.html) · [Protocol](docs/PROTOCOL.md)"
    )

    lines = [title, "", other_link, ""]
    if not cards:
        lines.append(
            f"_Henüz tamamlanmış koşu yok. `criterialoop run --study {study_id}` sonrasında bu rapor gerçek verilerle dolacaktır._"
            if is_tr
            else f"_No completed runs yet. Run `criterialoop run --study {study_id}` to populate._"
        )
        return "\n".join(lines) + "\n"

    lines.extend(
        [
            "API eşdeğeri yalnızca son koşuların model kullanımını kapsar. Jev, yeniden denemeler, abonelik ve fatura ayrıdır."
            if is_tr
            else "API equivalents cover final model runs only. They exclude Jev, retries, subscriptions and invoices.",
            "",
        ]
    )
    # 1. Condition summary
    lines.append("## Koşullara Göre Özet" if is_tr else "## Summary by Condition")
    lines.append("")
    if is_tr:
        lines.append(
            f"| Koşul | `pass@1` (ETS ≥7.0 & Kapılar) | `pass^{k}` | Ürün Puanı (/10) | Süreç Puanı (/10) | "
            "Yönerge Uygulama | Ortanca Süre | API Eşdeğeri | Başarı Başı Maliyet |"
        )
    else:
        lines.append(
            f"| Condition | `pass@1` (ETS ≥7.0 & Gates) | `pass^{k}` | Product (/10) | Process (/10) | "
            "Adherence | Median Time | API-Equiv Cost | Cost / Pass |"
        )
    lines.append("|---|---:|---:|---:|---:|---:|---:|---:|---:|")
    for cond in conditions:
        if cond not in by_cond:
            continue
        s = _summarize_group(by_cond[cond], k=k)
        cost = "—" if not s["priced"] else "$" + _fmt_num(s["known_cost_usd"], 6)
        if 0 < s["priced"] < s["n"]:
            cost += " (" + ("kısmi" if is_tr else "partial") + f" {s['priced']}/{s['n']})"
        per_pass = (
            "—" if s["cost_per_pass_usd"] is None else "$" + _fmt_num(s["cost_per_pass_usd"], 6)
        )
        lines.append(
            f"| **{cond}** | {s['passed']}/{s['evaluated']} ({_fmt_num(s['pass_at_1'], 1, '%')}) | "
            f"{s['pass_pow_k']} | {_fmt_num(s['avg_product'])} | {_fmt_num(s['avg_process'])} | "
            f"{_fmt_num(s['avg_adherence'], 1, '%')} | {_fmt_num(s['median_seconds'], 1, 's')} | "
            f"{cost} | {per_pass} |"
        )

    # 2. Exposure -> Adherence -> Delta
    baseline = conditions[0] if conditions else "A"
    delta_map = compute_exposure_adherence_delta(cards, baseline_condition=baseline)
    lines.extend(
        [
            "",
            f"## Exposure → Adherence → Delta (Baz: `{baseline}`)"
            if is_tr
            else f"## Exposure → Adherence → Delta (Baseline: `{baseline}`)",
            "",
            "| Koşul | Erişim Oranı | Uygulama Oranı | Δ Uygulama | Δ Ürün | Δ Süreç |"
            if is_tr
            else "| Condition | Exposure Rate | Adherence Rate | Δ Adherence | Δ Product | Δ Process |",
            "|---|---:|---:|---:|---:|---:|",
        ]
    )
    for cond in conditions:
        d = delta_map.get(cond)
        if not d:
            continue
        exp_pct = d["exposure_rate"] * 100.0 if d["exposure_rate"] is not None else None
        adh_pct = d["adherence_rate"] * 100.0 if d["adherence_rate"] is not None else None
        d_adh_pct = d["delta_adherence"] * 100.0 if d["delta_adherence"] is not None else None
        lines.append(
            f"| **{cond}** | {_fmt_num(exp_pct, 1, '%')} | {_fmt_num(adh_pct, 1, '%')} | "
            f"{_fmt_num(d_adh_pct, 1, '%')} | {_fmt_num(d['delta_product'])} | {_fmt_num(d['delta_process'])} |"
        )

    # 3. Task-level breakdown
    lines.extend(
        [
            "",
            "## Görev Bazında Ürün Puanları" if is_tr else "## Per-Task Product Scores",
            "",
        ]
    )
    header_cols = ["Görev" if is_tr else "Task", "Arketip" if is_tr else "Archetype", *conditions]
    lines.append("| " + " | ".join(header_cols) + " |")
    lines.append("|" + "|".join("---" for _ in header_cols) + "|")
    for task in spec.get("tasks", []):
        tid = task["id"]
        tcards = by_task.get(tid, [])
        row_cells = [f"`{tid}`", f"`{task.get('archetype', 'general')}`"]
        for cond in conditions:
            sub = [c for c in tcards if c.condition == cond]
            if not sub:
                row_cells.append("—")
            else:
                s = _summarize_group(sub, k=k)
                row_cells.append(f"{_fmt_num(s['avg_product'])} ({s['passed']}/{s['evaluated']})")
        lines.append("| " + " | ".join(row_cells) + " |")

    # 4. Provider x Model x Condition
    lines.extend(
        [
            "",
            "## Sağlayıcı × Model × Koşul Karşılaştırması"
            if is_tr
            else "## Provider × Model × Condition Breakdown",
            "",
        ]
    )
    lines.append(
        "| Sağlayıcı | Model | Koşul | Ürün (/10) | Süreç (/10) | Geçme | Keşif-Önce | Öz-Doğrulama |"
        if is_tr
        else "| Provider | Model | Condition | Product (/10) | Process (/10) | Pass | Explore-Before-Edit | Self-Verified |"
    )
    lines.append("|---|---|---|---:|---:|---:|---:|---:|")
    for (provider, model, cond), group in sorted(by_model_cond.items()):
        s = _summarize_group(group, k=k)
        lines.append(
            f"| `{provider}` | `{model}` | **{cond}** | {_fmt_num(s['avg_product'])} | "
            f"{_fmt_num(s['avg_process'])} | {s['passed']}/{s['evaluated']} | "
            f"{_fmt_num(s['avg_reads_before_edit'], 1)} | {_fmt_num(s['self_verified_pct'], 1, '%')} |"
        )

    if spec.get("evaluation", {}).get("scoring") == "requirements":
        lines.extend([
            "", "## Teslim puanları" if is_tr else "## Submission scores", "",
            "| Koşu | Ham | Son | Jev | Testle sıfırlanan | Jev ile çelişen |" if is_tr
            else "| Run | Raw | Final | Jev | Blocked by test | Jev conflict |",
            "|---|---:|---:|---:|---|---|",
        ])
        for card in cards:
            items = [d for d in card.dimensions if d.dimension.startswith("jev")]
            blocked = [d.dimension.split("/")[1] for d in items if d.dimension.startswith("jev_")]
            conflicts = [d.dimension.split("/")[1] for d in items if d.dimension.startswith("jev_conflict/")]
            points = _fmt_num(sum(d.earned for d in items)) if items else "—"
            lines.append(
                f"| `{card.run_id}` | {_fmt_num(card.raw_product_score)} | "
                f"{_fmt_num(card.product_score)} | {points} | {', '.join(blocked) or '—'} | "
                f"{', '.join(conflicts) or '—'} |"
            )
    return "\n".join(lines) + "\n"


def _render_html(lang: str, study_id: str, spec: dict[str, Any], cards: list[ScoreCard]) -> str:
    is_tr = lang == "tr"
    study_cfg = (spec.get("studies") or {}).get(study_id, {})
    title = (
        f"CriteriaLoop · {study_id} Etkileşimli Araştırma Raporu"
        if is_tr
        else f"CriteriaLoop · {study_id} Interactive Evaluation Report"
    )
    rows_html = []
    for c in sorted(cards, key=lambda x: (x.task_id, x.condition, x.provider, x.model, x.repeat)):
        badge = "PASS" if c.passed is True else ("FAIL" if c.passed is False else "PENDING")
        exp = c.mechanism_exposure if c.mechanism_exposure != "none" else c.skill_exposure
        rows_html.append(
            "<tr>"
            f"<td><code>{escape(c.run_id)}</code></td>"
            f"<td>{escape(c.task_id)}</td>"
            f"<td><strong>{escape(c.condition)}</strong></td>"
            f"<td>{escape(c.provider)}</td>"
            f"<td>{escape(c.model)}</td>"
            f"<td>{escape(c.execution_mode)}</td>"
            f"<td>{c.repeat}</td>"
            f"<td>{_fmt_num(c.raw_product_score)}</td>"
            f"<td><strong>{_fmt_num(c.product_score)}</strong>{' (cap)' if c.gate_capped else ''}</td>"
            f"<td>{badge}</td>"
            f"<td>{_fmt_num(c.process_score)}</td>"
            f"<td>{escape(exp)}</td>"
            f"<td>{_fmt_num(c.adherence_rate * 100 if c.adherence_rate is not None else None, 0, '%')}</td>"
            f"<td>{c.agent_error_count} / {c.infra_error_count}</td>"
            f"<td>{_fmt_num(c.agent_seconds, 1, 's')}</td>"
            f"<td>{'—' if c.api_equivalent_cost_usd is None else '$'+_fmt_num(c.api_equivalent_cost_usd, 6)}</td>"
            "</tr>"
        )
    _ = study_cfg

    return f"""<!doctype html>
<html lang="{lang}">
<head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{escape(title)}</title>
<style>
:root {{ font: 15px/1.55 system-ui, -apple-system, sans-serif; color: #13212c; background: #eef3f6; }}
main {{ max-width: 1360px; margin: 24px auto; padding: 0 18px 60px; }}
header {{ background: #102b32; color: #f1fdfb; padding: 24px 28px; border-radius: 14px; margin-bottom: 18px; }}
section {{ background: #fff; border: 1px solid #d5e0e6; border-radius: 12px; padding: 20px; margin-bottom: 16px; overflow-x: auto; }}
table {{ width: 100%; border-collapse: collapse; font-size: .86rem; }}
th, td {{ text-align: left; padding: 8px 10px; border-bottom: 1px solid #e3ebf0; white-space: nowrap; }}
th {{ background: #f3f7f9; position: sticky; top: 0; }}
</style>
</head>
<body>
<main>
  <header>
    <h1 style="margin:0 0 6px;">{escape(title)}</h1>
    <p style="margin:0;opacity:.85;">{'AERA/APA/NCME & ETS uyumlu Kapılı Ürün Puanı, Süreç Puanı, Hata Taksonomisi ve Exposure→Adherence→Delta' if is_tr else 'AERA/APA/NCME & ETS-aligned Gated Product Score, Process Score, Error Taxonomy & Exposure→Adherence→Delta'}</p>
  </header>
  <section>
    <h2>{'Tüm Koşular' if is_tr else 'All Runs'} ({len(cards)})</h2>
    <p>{'API eşdeğeri son koşuların model kullanımını gösterir. Jev, tekrar denemeleri, abonelik ve fatura ayrıdır.' if is_tr else 'API equivalents cover final model runs only and exclude Jev, retries, subscriptions and invoices.'}</p>
    <table>
      <thead>
        <tr>
          <th>Run</th><th>Task</th><th>Cond</th><th>Provider</th><th>Model</th><th>Mode</th><th>Rep</th>
          <th>Raw (/10)</th><th>Product (/10)</th><th>Verdict</th><th>Process (/10)</th>
          <th>Exposure</th><th>Adherence</th><th>Err (Agent/Infra)</th>
          <th>Agent Time</th><th>API Equiv</th>
        </tr>
      </thead>
      <tbody>{''.join(rows_html) or '<tr><td colspan="15">No runs recorded yet.</td></tr>'}</tbody>
    </table>
  </section>
</main>
</body>
</html>
"""


def generate_reports(root: Path, study_id: str) -> dict[str, Path]:
    from evalcore.runner import load_or_verify_freeze, score_study, study_dir

    spec = load_study_spec(root)
    cards = score_study(root, study_id)
    if not cards or any(c.passed is None or c.product_score is None for c in cards):
        raise ValueError("Incomplete scores. Final report withheld.")
    lock = load_or_verify_freeze(root, study_id)
    plan = defaultdict(set)
    for row in lock.matrix:
        key = (row.task_id, row.condition, row.provider, row.model, row.execution_mode, row.effort)
        plan[key].add(row.repeat)
    counts = {len(v) for v in plan.values()}
    if len(counts) != 1 or sum(map(len, plan.values())) != len(lock.matrix):
        raise ValueError("A single pass^k table requires a uniform repeat plan without duplicates")
    k = counts.pop()
    if any(v != set(range(1, k + 1)) for v in plan.values()):
        raise ValueError("Invalid planned repetitions")
    spec["studies"][study_id]["repetitions"] = k
    included = {c.run_id for c in cards}
    excluded = [row.run_id for row in lock.matrix if row.run_id not in included]
    sdir = study_dir(root, study_id)
    sdir.mkdir(parents=True, exist_ok=True)
    reports_dir = root / "reports"
    reports_dir.mkdir(parents=True, exist_ok=True)

    (sdir / "exclusions.json").write_text(
        json.dumps({"reason": "infra_error", "excluded": excluded}, indent=2)
    )
    ds_json = sdir / "dataset.json"
    ds_json.write_text(
        json.dumps([c.model_dump(mode="json") for c in cards], indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    ds_csv = sdir / "dataset.csv"
    fieldnames = [
        "run_id",
        "study_id",
        "task_id",
        "archetype",
        "condition",
        "provider",
        "model",
        "execution_mode",
        "repeat",
        "status",
        "passed",
        "human_passed",
        "raw_product_score",
        "product_score",
        "gate_capped",
        "process_score",
        "mechanism_type",
        "mechanism_exposure",
        "skill_exposure",
        "adherence_rate",
        "agent_error_count",
        "infra_error_count",
        "read_steps_before_first_edit",
        "rework_churn_ratio",
        "self_verified_after_last_edit",
        "agent_seconds",
        "grader_seconds",
        "api_equivalent_cost_usd",
    ]
    with ds_csv.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames)
        writer.writeheader()
        for c in cards:
            row = c.model_dump(mode="json")
            writer.writerow({k: row.get(k) for k in fieldnames})

    tr_md = root / "RAPOR.md"
    en_md = root / "REPORT.md"
    tr_html = reports_dir / "rapor.html"
    en_html = reports_dir / "report.html"

    for lang, md, html in (("tr", tr_md, tr_html), ("en", en_md, en_html)):
        notice = (
            f"Geçerli {len(cards)}/{len(lock.matrix)} · Altyapı hatası {len(excluded)} · "
            f"Yalnızca {k} geçerli tekrarlı hücreler tutarlılık hesabına girer."
            if lang == "tr"
            else f"Valid {len(cards)}/{len(lock.matrix)} · Infrastructure errors {len(excluded)} · "
            f"Consistency requires {k} valid repetitions."
        )
        if spec.get("evaluation", {}).get("scoring") == "requirements":
            if lang == "tr":
                notice += " Her gereksinim bir kez puanlandı."
                notice += " Jev katkısı en fazla 1,5 puan." if spec["judge"] else " Jev kapalı."
                notice += " İnsan incelemesi açık." if spec["evaluation"]["human"] else " İnsan incelemesi kapalı."
            else:
                notice += " Each requirement counted once."
                notice += " Jev contributes up to 1.5 points." if spec["judge"] else " Jev disabled."
                notice += " Human review enabled." if spec["evaluation"]["human"] else " Human review disabled."
        elif "evaluation" in spec:
            if lang == "tr":
                notice += " Ürün puanı yalnızca yerel testlerden hesaplandı."
                notice += (" Nitel insan incelemesi zorunlu." if spec["evaluation"]["human"]
                           else " Nitel kalite ölçülmedi.")
                notice += " Jev yalnızca görüş bildirdi." if spec["judge"] else " Jev uygulanmadı."
            else:
                notice += " Only local checks contribute to the product score."
                notice += (" Human review required." if spec["evaluation"]["human"]
                           else " Qualitative quality was not assessed.")
                notice += " Jev was advisory only." if spec["judge"] else " Jev was not used."
        md.write_text(
            _render_markdown(lang, study_id, spec, cards) + "\n" + notice + "\n", encoding="utf-8"
        )
        body = _render_html(lang, study_id, spec, cards)
        html.write_text(body.replace("</body>", f"<p>{notice}</p></body>"), encoding="utf-8")

    extra = {}
    study = spec["studies"][study_id]
    if (study.get("stage2") or {}).get("sdd"):
        from evalcore.sdd import change_report

        extra["sdd"] = change_report(root, study_id, study, sdir)
        extra["sdd_markdown"] = sdir / "SDD.md"
    if (spec.get("research") or {}).get("main") == study_id and not excluded:
        from evalcore.reliability import export

        extra.update(export(root))
    return {
        **extra,
        "rapor_md": tr_md,
        "report_md": en_md,
        "rapor_html": tr_html,
        "report_html": en_html,
        "dataset_csv": ds_csv,
        "dataset_json": ds_json,
    }
