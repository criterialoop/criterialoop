"""Render the Python engine's scenarios as one portable, offline HTML document."""

import json
import random
from pathlib import Path

from evalcore.design import Observation, candidates, design, profiles
from evalcore.research import example


def explain(report):
    c = report["current"]
    lines = [
        report["topic"],
        f"Mevcut taslak · {c['questions']} soru · {c['repeats']} ana tekrar · {c['runs']} koşu",
    ]
    lines.extend(report["reasons"])
    if report["status"] in {"waiting", "extend"}:
        p = report["pilot_screen"]
        lines.append(
            f"Pilot ön kontrolü için {p['questions']} bağımsız soru × {p['repeats']} tekrar · {p['pilot']} pilot koşusu. Bu sayı ana deney için güç garantisi sağlamaz."
        )
        if not p["fits"]:
            lines.append("Bu pilot tek başına plan sınırını aşıyor.")
    if report["projection"]:
        unit = "saniye" if report["metric"] == "seconds" else "yüzde puan"
        lines.append(f"En küçük anlamlı fark · {report['effect']:g} {unit}")
        lines.append(
            f"Hedef güç %{report['target'] * 100:g} · iki yönlü aile hata sınırı %{100 * report['alpha']:g}"
        )
        alt = report["projection"]["affordable"]
        if alt:
            lines.append(
                f"Bütçe içindeki en yüksek tahmini güç %{100 * alt['power']:.1f} · {alt['questions']} soru × {alt['repeats']} tekrar."
            )
        if report["sensitivity"]:
            s = report["sensitivity"]
            lines.append(f"Varyans %50 artarsa · {s['questions']} soru × {s['repeats']} tekrar.")
    return "\n".join(lines)


def demo():
    plan = example("sdd")
    plan.task_ids = [f"example{i}" for i in range(12)]
    plan.max_runs = 1800
    plan.max_judge_calls = 4200
    rng = random.Random(314159)
    rows = []
    for task in plan.task_ids:
        for profile in profiles(plan):
            offset = rng.gauss(0, 16)
            for arm in ["A", "B"]:
                for i in range(1, 5):
                    rows.append(
                        Observation(
                            task,
                            arm,
                            profile,
                            i,
                            True,
                            260 + rng.gauss(0, 33) + (offset if arm == "B" else 0),
                        )
                    )
    return plan, design(plan, rows, effect=25)


def scenarios(plan, report):
    # Export aggregate costs and power only. No prompts, task IDs, reviewer names or run traces.
    summary = {
        k: v
        for k, v in report.items()
        if k not in {"projection", "sensitivity", "estimates", "reasons", "report_id"}
    }
    summary["notice"] = report["reasons"][-1] if report["reasons"] else ""
    summary["options"] = []
    estimates = report["estimates"]
    if not estimates:
        return summary
    effects = (
        {5, 10, 15, 20, 25, 30, 40, 50, 60, 90, 120}
        if report["metric"] == "seconds"
        else {2, 5, 8, 10, 15, 20, 25, 30}
    )
    if report["effect"] is not None:
        effects.add(report["effect"])
    for effect in sorted(effects):
        for target in sorted({0.8, 0.9, 0.95, report["target"]}):
            for stress in (1, 1.5):
                choices = candidates(plan, estimates, effect, target, stress)
                for choice in choices:
                    e = estimates[choice.pop("limiting_profile")]
                    choice["share"] = e["between"] / (
                        e["between"] + e["within"] / choice["repeats"]
                    )
                summary["options"].append(
                    {"effect": effect, "target": target, "stress": stress, "choices": choices}
                )
    return summary


def export_page(path, plan, report, with_example=False):
    if path.suffix.lower() != ".html" or path.is_symlink():
        raise ValueError("Expected a local HTML file")
    template = Path(__file__).with_name("assets") / "design.html"
    pages = [scenarios(plan, report)]
    if with_example:
        pages.append(scenarios(*demo()))
    data = json.dumps(pages, ensure_ascii=False, allow_nan=False, separators=(",", ":")).replace(
        "<", "\\u003c"
    )
    text = template.read_text(encoding="utf-8").replace("/*REPORTS*/", data)
    if path.exists() and not path.read_text(encoding="utf-8").startswith(
        "<!doctype html>\n<!-- evalcore-design -->"
    ):
        raise FileExistsError("Refuse to overwrite unrelated files")
    path.write_text(text, encoding="utf-8")
