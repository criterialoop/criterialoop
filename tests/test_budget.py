"""Independent budget arithmetic and checks against the frozen V3 engine."""

import itertools
import json
import math
import random

import pytest

from evalcore import budget, design, reliability, research
from evalcore.studio import Studio


def allocation(**overrides):
    return budget.Limits.model_validate({"runs": 1800, "judge": 4200, **overrides})


def test_study_draft_and_example_are_distinct_and_read_only(tmp_path):
    p = research.example("sdd", judge="jev-1.14.0")
    root = tmp_path / "pilot"
    research.create(p, root, tmp_path)
    app = Studio(tmp_path / "studies", [root])
    key = next(iter(app.roots))
    files = {f: f.read_bytes() for f in root.rglob("*") if f.is_file()}
    request = {"op": "budget", "id": key}
    real = app.request(request)
    assert (real["runs"], real["judge"], real["chosen"]) == (64, 144, None)
    assert [
        (x["minimum"]["runs"], x["minimum"]["judge_calls"], x["options"][0]["questions"])
        for x in real["alternatives"]
    ] == [(200, 560, 5), (400, 960, 3)]
    assert len(real["missing"]) == 3
    changed = app.request(request | {"limits": allocation().model_dump()})
    assert changed["source"] == "study" and changed["saved_runs"] == 64
    assert changed["chosen"]["questions"] == 87
    assert changed["chosen"]["tail_seconds"] == reliability.tail_stress(87, 900, 0.05)["seconds"]
    assert changed["chosen"]["agent_steps"] == 4350
    assert app.request(request) == real
    draft = p.model_dump() | {"max_runs": 10}
    assert app.request({"op": "budget", "draft": draft})["chosen"] is None
    with pytest.raises(ValueError):
        app.request(request | {"draft": draft})
    assert app.job is None and files == {f: f.read_bytes() for f in root.rglob("*") if f.is_file()}
    demo = app.request({"op": "budget"})
    assert (demo["runs"], demo["judge"], demo["source"]) == (1800, 4200, "example")
    c = demo["chosen"]
    assert (c["questions"], c["models"], c["repeats"], c["pilot"], c["main"], c["judge_calls"]) == (
        87,
        2,
        1,
        1392,
        348,
        4176,
    )
    assert c["limited"] == ["judge"]
    assert "prompt" not in json.dumps(demo)
    assert not demo["calibrated"] and c["se"] is None


def test_exhaustive_budget_oracle():
    rng = random.Random(72403)
    plan = research.example("verifier", judge="jev-1.14.0")
    for _ in range(50):
        models = rng.randint(1, 4)
        arms = rng.randint(2, 4)
        plan.profiles = [plan.profiles[0].model_copy(update={"id": str(i)}) for i in range(models)]
        plan.arms = [plan.arms[0].model_copy(update={"id": str(i)}) for i in range(arms)]
        plan.pilot_repeats = rng.randint(1, 7)
        lk = rng.randint(1, 5)
        lim = allocation(
            runs=rng.randint(1, 3000),
            judge=rng.randint(1, 5500),
            min_repeats=lk,
            reserve=rng.randint(0, 40),
            max_questions=rng.randint(15, 150),
        )
        result = budget.optimize(plan, lim)
        expected = []
        for m, k in itertools.product(range(1, models + 1), range(lk, 13)):
            feasible = []
            for q in range(1, lim.max_questions + 1):
                runs = q * m * arms * (max(4, plan.pilot_repeats) + k)
                calls = runs * 2 + q * 8
                if 100 * runs <= lim.runs * (100 - lim.reserve) and 100 * calls <= lim.judge * (
                    100 - lim.reserve
                ):
                    feasible.append(q)
            q = max(feasible, default=0)
            row = result["alternatives"][m - 1]["options"][k - lk]
            assert row["questions"] == q
            if q >= 20:
                expected.append((m, q, -k))
        c = result["chosen"]
        assert ((c["models"], c["questions"], -c["repeats"]) if c else None) == max(
            expected, default=None
        )


def test_scope_families_and_constraints():
    plan = research.example("verifier", judge="jev-1.14.0")
    assert budget.optimize(plan, allocation(priority="precision"))["chosen"]["questions"] == 150
    assert budget.optimize(plan, allocation(min_repeats=4))["chosen"]["questions"] == 56
    assert budget.optimize(plan, allocation(max_questions=19))["chosen"] is None
    assert budget.optimize(plan, allocation(runs=400, judge=960))["chosen"]["models"] == 2
    assert budget.optimize(plan, allocation(runs=400, judge=959))["chosen"]["models"] == 1
    assert budget.optimize(plan, allocation(runs=400, judge=959, min_models=2))["chosen"] is None
    assert budget.optimize(plan, allocation(runs=1, judge=1, reserve=90))["chosen"] is None
    plan.design.families = {"dates": "Same", "keys": " same "}
    blocked = budget.optimize(plan, allocation())
    assert blocked["issues"] and blocked["chosen"] is None and blocked["independent"] == 1
    assert all(x["best"] is None for x in blocked["alternatives"])
    for invalid in (
        {"min_models": 3},
        {"min_repeats": 13},
        {"reserve": True},
        {"runs": -1},
        {"judge": 3.1},
        {"reserve": 110},
        {"power": 1},
    ):
        with pytest.raises(ValueError):
            budget.optimize(plan, allocation(**invalid))


@pytest.mark.parametrize(
    "q,k,m,margin",
    [
        (20, 1, 1, 10),
        (87, 1, 2, 10),
        (75, 2, 2, 10),
        (64, 3, 2, 10),
        (112, 5, 3, 15),
        (20, 2, 2, 99),
    ],
)
def test_binary_frontier_against_actual_v3(q, k, m, margin):
    pytest.importorskip("numpy")
    plan = research.example("verifier", judge="jev-1.14.0")
    plan.task_ids = [f"t{i}" for i in range(q)]
    plan.main_repeats = k
    plan.minimum_gain_pp = margin
    plan.profiles = [plan.profiles[0].model_copy(update={"id": str(i)}) for i in range(m)]
    gain = budget.optimistic_gain(q, k, margin, 0.05 / m)
    boundary = q * k + 1 if gain is None else round(gain * q * k / 100)
    for wins in range(boundary - 1, min(q * k, boundary) + 1):
        low, high = divmod(wins, q)
        rows = [
            reliability.Trial(t, p, c, j, c == "B" and j <= low + (i < high))
            for i, t in enumerate(plan.task_ids)
            for p in design.profiles(plan)
            for c in ("A", "B")
            for j in range(1, k + 1)
        ]
        report = reliability.analyze(plan, rows, synthetic=True)
        assert (report["verdict"] == "benefit") == (wins >= boundary)


def test_sdd_guard_against_v3_and_runtime_bound():
    pytest.importorskip("numpy")
    plan = research.example("sdd", judge="jev-1.14.0")
    plan.design.max_success_loss_pp = 5
    plan.design.max_regression_increase_pp = 3
    plan.design.minimum_seconds = 10
    report = budget.optimize(plan, allocation())
    a = report["alternatives"][1]
    assert a["comparisons"] == 6 and a["adjusted_alpha"] == 0.05 / 6
    q = a["quality_floor"]
    for size in (q - 1, q):
        metric = reliability.metric(
            "regression", 3, list(range(size)), [(0, 0)] * size, 0.05, 6, True
        )
        reliability.stress_test(metric, 900, 0.05, 6)
        assert (metric["verdict"] == "safe") == (size == q)
    plan.design.max_success_loss_pp = 0
    assert budget.guard_floor(plan, 0.05 / 6) is None
    plan.design.runtime_bound = research.RuntimeBound(seconds=10, evidence="External time bound")
    assert budget.optimize(plan, allocation())["chosen"] is None
    plan.design.minimum_seconds = 1
    assert "tail_seconds" not in budget.optimize(plan, allocation())["chosen"]


def test_calibration_noise_and_unreviewed_pilots(monkeypatch, tmp_path):
    p = research.example("verifier", judge="jev-1.14.0")
    p.task_ids = [f"q{i}" for i in range(10)]
    rows = []
    accepted = {t: "approve" for t in p.task_ids}
    monkeypatch.setattr(budget, "history", lambda *_: ("token", p.task_ids, accepted))
    monkeypatch.setattr(design, "read_pilot", lambda *_: (rows, "token", []))

    def generate(heterogeneous):
        rows.clear()
        for t, profile, arm, j in itertools.product(
            p.task_ids, design.profiles(p), ("A", "B"), range(1, 5)
        ):
            successes = 2 if not heterogeneous else 1 + 2 * ((t < "q5") == (arm == "A"))
            rows.append(design.Observation(t, arm, profile, j, j <= successes))
        return budget.optimize(p, allocation(), root=tmp_path)

    noisy = generate(False)
    assert noisy["calibrated"] and noisy["chosen"]["between_share"] == 0
    diverse = generate(True)
    assert diverse["chosen"]["repeats"] < noisy["chosen"]["repeats"]
    assert diverse["chosen"]["between_share"] > 0
    q = diverse["chosen"]["questions"]
    k = diverse["chosen"]["repeats"]
    assert diverse["chosen"]["se"] == pytest.approx(
        math.sqrt((25000 / 9 - 5000 / 4 + 5000 / k) / q)
    )
    accepted.pop("q0")
    assert generate(True)["chosen"] is None
    monkeypatch.setattr(budget, "history", lambda *_: ("other", p.task_ids, accepted))
    with pytest.raises(ValueError, match="değişti"):
        generate(False)
