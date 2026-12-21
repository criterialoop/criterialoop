"""Compare paired four-repeat archive subsets without loading a bundled study."""

import json
from collections import defaultdict

from evalcore import audit, reliability
from evalcore.audit import require, safe_file
from evalcore.design import MIN_MAIN
from evalcore.research import Plan


def fraction(rows, field="passed"):
    return f"{sum(x[field] for x in rows)}/{len(rows)}"


def counts(rows):
    groups = defaultdict(list)
    for x in rows:
        groups[x["task_id"], x["provider"], x["model"], x["effort"]].append(x)
    full = [v for v in groups.values() if len(v) == 4]
    return [fraction(rows), f"{sum(all(x['passed'] for x in v) for v in full)}/{len(full)}"]


def observations(root, report):
    _, matrix = audit.load_plan(root)
    data = audit.index(json.loads(safe_file(root, "dataset.json").read_text()))
    require(data.keys() == {r.run_id for r in matrix}, "Dataset matrix mismatch")
    rows = []
    for r in matrix:
        x = data[r.run_id]
        require(r.phase == "main" and r.repeat in range(1, 5), "Unexpected historical design")
        require(
            all(
                x[k] == getattr(r, k)
                for k in (
                    "condition",
                    "model",
                    "provider",
                    "task_id",
                    "repeat",
                    "execution_mode",
                    "study_id",
                )
            ),
            "Dataset identity mismatch",
        )
        require(
            (x["status"] == "infra_error") == (r.run_id in report["excluded"]), "Exclusion drift"
        )
        if x["status"] != "infra_error":
            card = audit.read(root, f"runs/{r.run_id}/scorecard.json")
            require(card == x, "Published dataset differs from scorecard")
        rows.append(dict(x, effort=r.effort))
    return rows


def profile_replay(a, b, profile, tasks, cells):
    # An in-memory adapter for analyze(). No scheduler, calibration, or new treatment.
    provider, model, effort = profile
    plan = Plan(
        name="archive",
        topic="main-v1",
        package="archive",
        hypothesis=f"{b} − {a}",
        primary="pass@1",
        minimum_gain_pp=0,
        task_ids=tasks,
        profiles=[{"provider": provider, "id": model, "effort": effort}],
        arms=[
            {"id": c, "description": c, "method": "instruction", "instruction": c} for c in (a, b)
        ],
        pilot_repeats=1,
        main_repeats=4,
        max_runs=1000,
        max_judge_calls=3000,
        timeout_seconds=900,
        max_turns=45,
    )
    trials = [
        reliability.Trial(
            t, profile, c, x["repeat"], x["passed"], completed=x["status"] == "completed"
        )
        for t in tasks
        for c in (a, b)
        for x in cells[profile, t, c]
    ]
    result = reliability.analyze(plan, trials)
    p = result["profiles"][0]
    m = p["metrics"][0]
    require(
        result["schema"] == 3
        and len(tasks) < MIN_MAIN
        and p["verdict"] == "uncertain"
        and m["interval"] is None
        and m["p_adjusted"] is None,
        "Unexpected inference on historical subset",
    )
    return {k: p[k] for k in ("profile", "verdict", "label", "reason")} | {
        k: m[k] for k in ("effect", "tasks", "sensitivity") if k in m
    }


def compare(rows, a, b):
    cells = defaultdict(list)
    for x in rows:
        if x["condition"] in (a, b) and x["status"] != "infra_error":
            profile = x["provider"], x["model"], x["effort"]
            cells[profile, x["task_id"], x["condition"]].append(x)
    matched = defaultdict(list)
    included = {a: [], b: []}
    skipped = []
    for p, t in sorted({(p, t) for p, t, c in cells}):
        for c in (a, b):
            group = cells[p, t, c]
            require(len({x["execution_mode"] for x in group}) <= 1, "Ambiguous intervention")
            repeats = [x["repeat"] for x in group]
            require(
                len(repeats) == len(set(repeats)) and set(repeats) <= set(range(1, 5)), "Bad repeat"
            )
        if all(len(cells[p, t, c]) == 4 for c in (a, b)):
            matched[p].append(t)
            for c in (a, b):
                included[c].extend(cells[p, t, c])
        else:
            skipped.append([p[1], t, len(cells[p, t, a]), len(cells[p, t, b])])
    require(matched, "No common cells")
    profiles = [profile_replay(a, b, p, tasks, cells) for p, tasks in matched.items()]
    return {
        "a": a,
        "b": b,
        "matched": [fraction(included[c]) for c in (a, b)],
        "profiles": profiles,
        "skipped": skipped,
    }
