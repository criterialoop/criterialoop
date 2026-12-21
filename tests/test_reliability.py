"""Fixed numerical checks, conservative edge cases and decision policies."""

import math
from dataclasses import replace
from importlib.util import find_spec

import pytest

from evalcore.cli import main
from evalcore.design import profiles
from evalcore.reliability import (
    Trial,
    analyze,
    bounded,
    classify,
    demo,
    interval,
    markdown,
    preview,
)
from evalcore.research import DesignSettings, example

inference = pytest.mark.skipif(find_spec("scipy") is None, reason="install the design extra")


def fixture(n=20, repeats=1, template="sdd", multiple=False):
    p = example(template)
    p.task_ids = [f"q{i}" for i in range(n)]
    p.main_repeats = repeats
    if not multiple:
        p.profiles = p.profiles[:1]
    p.design = DesignSettings(
        minimum_seconds=10, max_success_loss_pp=5, max_regression_increase_pp=5
    )
    rows = [
        Trial(task, profile, arm, repeat, True, 100 if arm == "A" else 65 + i % 7, False)
        for profile in profiles(p)
        for i, task in enumerate(p.task_ids)
        for arm in ("A", "B")
        for repeat in range(1, repeats + 1)
    ]
    return p, rows


@inference
def test_reference_student_t_and_constant_differences():
    assert interval([1, 2, 3, 4, 5], "time", 0.05) == pytest.approx(
        (1.0367568385, 4.9632431615, 0.01323559956)
    )
    assert interval([4] * 20, "time", 0.05) is None


@inference
def test_bounded_symmetry_width_and_ties():
    lo, hi, p = bounded([0] * 20, 0.05)
    assert lo == -hi and hi > 5 and p == 1
    values = [100] * 30 + [-25] * 10 + [0] * 10
    lo, hi, p = bounded(values, 0.05)
    assert bounded([-x for x in values], 0.05) == pytest.approx((-hi, -lo, p))
    wider = bounded(values, 0.01)
    assert wider[0] < lo < hi < wider[1] and wider[2] == p < 0.05


@inference
def test_exact_coverage_on_twenty_independent_two_point_draws():
    for prob in (0.1, 0.5, 0.85):
        missed = 0
        for k in range(21):
            lo, hi, p = bounded([100] * k + [-100] * (20 - k), 0.05)
            if not lo <= 200 * prob - 100 <= hi:
                missed += math.comb(20, k) * prob**k * (1 - prob) ** (20 - k)
            if prob == 0.5:
                assert (p < 0.05) == (lo > 0 or hi < 0)
        assert missed <= 0.05


@pytest.mark.parametrize(
    "lo,hi,margin,guard,expected",
    [
        (5, 6, 5, False, "uncertain"),
        (-6, -5, 5, True, "uncertain"),
        (-5, 2, 5, True, "uncertain"),
        (-4, 4, 5, False, "equivalent"),
        (2, 6, 5, False, "uncertain"),
        (-4, 10, 5, True, "safe"),
        (0, 9, 0, True, "uncertain"),
        (1, 9, 0, True, "safe"),
        (1, 6, None, False, "unset"),
    ],
)
def test_strict_boundaries(lo, hi, margin, guard, expected):
    assert classify(lo, hi, margin, guard) == expected


@pytest.mark.parametrize("scenario", ["benefit", "equivalent", "uncertain", "harm"])
@inference
def test_isolated_examples(scenario):
    r = demo(scenario)
    assert r["source"] == "synthetic" and "YAPAY ÖRNEK" in markdown(r)
    assert r["verdict"] == scenario and r["comparisons"] == 3
    assert r["questions"] == 160 and r["runs"] == 1280
    if scenario == "harm":
        time, success, regression = r["profiles"][0]["metrics"]
        assert time["verdict"] == "benefit"
        assert success["verdict"] == regression["verdict"] == "harm"
        assert success["effect"] == regression["effect"] == -25


@inference
def test_missing_guards_or_unfinished_or_skipped():
    p, rows = fixture(160)
    assert analyze(p, rows)["verdict"] == "benefit"
    p.design.max_regression_increase_pp = None
    assert analyze(p, rows)["verdict"] == "uncertain"
    p.design.max_regression_increase_pp = 5
    rows[1] = replace(rows[1], checkpoint=False)
    assert analyze(p, rows)["verdict"] == "uncertain"
    rows[1] = replace(rows[1], completed=False, success=False, seconds=None, regression=None)
    result = analyze(p, rows)["profiles"][0]
    assert result["verdict"] == "uncertain"
    assert result["metrics"][0]["effect"] is None
    assert result["metrics"][1]["b"] < 100
    assert result["metrics"][2]["interval"] is None


def test_replicates_and_related_questions_do_not_raise_sample_size():
    p, rows = fixture(21, 5)
    p.design.families = {"q0": "Common", "q1": "common"}
    result = analyze(p, rows)
    assert result["independent"] == 20 and result["verdict"] == "uncertain"
    assert result["profiles"][0]["metrics"][0]["interval"] is None
    p, rows = fixture(4, 30)
    rows[30] = replace(rows[30], seconds=5000)
    m = analyze(p, rows)["profiles"][0]["metrics"][0]
    assert m["interval"] is None and m["sensitivity"]["flips"]
    assert m["sensitivity"]["task"] == "q0"


@inference
def test_general_success_multiple_profiles_no_pooling():
    p, rows = fixture(80, 2, "verifier", True)
    rows = [replace(r, success=(r.arm == "B") == (r.profile == profiles(p)[0])) for r in rows]
    result = analyze(p, rows)
    assert result == analyze(p, list(reversed(rows)))
    assert result["comparisons"] == 2 and result["verdict"] == "uncertain"
    assert [x["verdict"] for x in result["profiles"]] == ["benefit", "harm"]
    metric = result["profiles"][0]["metrics"][0]
    assert metric["effect"] == 100
    assert metric["interval"] == list(bounded([100] * 80, 0.025)[:2])
    assert metric["p_adjusted"] == 2 * bounded([100] * 80, 0.05)[2]


def test_invalid_matrix():
    p, rows = fixture(2, 2)
    for patch in (
        {"seconds": float("nan")},
        {"seconds": 0},
        {"success": 1},
        {"regression": True},
        {"task": "foreign"},
        {"completed": False},
        {"repeat": 0},
        {"arm": "extra"},
    ):
        with pytest.raises(ValueError):
            analyze(p, [replace(rows[0], **patch), *rows[1:]])
    for bad in (rows[1:], rows + rows[:1], [rows[1], *rows[1:]]):
        with pytest.raises(ValueError):
            analyze(p, bad)


def test_unrun_and_legacy_defaults(tmp_path, monkeypatch):
    p = example("sdd")
    assert len(preview(p)["missing"]) == 3 and preview(p)["source"] == "waiting"
    for n in (-1, 100, float("inf")):
        with pytest.raises(ValueError):
            DesignSettings(max_success_loss_pp=n)
    monkeypatch.chdir(tmp_path)
    with pytest.raises(SystemExit) as code:
        main(["research-reliability"])
    assert code.value.code == 2


@inference
def test_stress_uses_independent_questions_and_never_changes_the_observed_mean():
    from scipy.stats import binomtest

    p, rows = fixture(160, 2)
    before = analyze(p, rows)
    p.timeout_seconds = 7200
    after = analyze(p, rows)
    assert before["verdict"] == "benefit" and after["verdict"] == "uncertain"
    m = after["profiles"][0]["metrics"][0]
    for field in ("effect", "interval", "p_adjusted"):
        assert m[field] == before["profiles"][0]["metrics"][0][field]
    frequency = binomtest(0, 160, alternative="less").proportion_ci().high
    assert m["tail"]["seconds"] == pytest.approx(frequency * 7200)
    assert m["tail"]["frequency"] == pytest.approx(frequency)
    assert m["nominal_verdict"] == "benefit"
    assert "Duyarlılık" in markdown(after)


@inference
def test_stress_can_retain_strong_benefit_harm_and_equivalence():
    p, rows = fixture(160)
    p.timeout_seconds = 200
    assert analyze(p, rows)["verdict"] == "benefit"
    slow = [replace(r, seconds=r.seconds + 62) if r.arm == "B" else r for r in rows]
    assert analyze(p, slow)["verdict"] == "harm"
    neutral = [replace(r, seconds=r.seconds + 32) if r.arm == "B" else r for r in rows]
    assert analyze(p, neutral)["verdict"] == "equivalent"


@inference
def test_fine_grained_timing_copies_block_inference_but_rounded_ties_do_not():
    p, rows = fixture(160, 2)
    assert analyze(p, rows)["verdict"] == "benefit"
    duplicate = [replace(r, seconds=r.seconds + 0.000013) for r in rows]
    out = analyze(p, duplicate)["profiles"][0]
    assert out["repeated_timings"] == 160 and out["verdict"] == "uncertain"
    assert all(m["interval"] is None for m in out["metrics"])
    assert out == analyze(p, list(reversed(duplicate)))["profiles"][0]


@inference
@pytest.mark.parametrize("kind,margin", [("success", 10), ("regression", 15)])
def test_deletion_extrema_agree_with_brute_force(kind, margin):
    from evalcore.reliability import stress_test

    for values in ([100] * 25 + [0] * 30, [-100] * 25 + [0] * 30, [0] * 55, [0] * 45 + [100] * 10):
        guard = kind == "regression"
        lo, hi, _ = bounded(values, 0.05)
        v = classify(lo, hi, margin, guard)
        m = {
            "kind": kind,
            "tasks": [{"effect": x} for x in values],
            "guard": guard,
            "margin": margin,
            "interval": [lo, hi],
            "verdict": v,
        }
        stress_test(m, 900, 0.05, 1)
        expected = v
        for i in range(len(values)):
            a, b, _ = bounded(values[:i] + values[i + 1 :], 0.05)
            if classify(a, b, margin, guard) != v:
                expected = "uncertain"
        assert m["verdict"] == expected


@inference
def test_bound_requires_evidence_and_is_never_fitted_to_observations():
    from evalcore.research import RuntimeBound, protocol

    p, rows = fixture(170)
    p.timeout_seconds = 7200
    assert analyze(p, rows)["verdict"] == "uncertain"
    for limit, reason in [(0, "long enough reason"), (100, ""), (float("inf"), "invalid limit")]:
        with pytest.raises(ValueError):
            RuntimeBound(seconds=limit, evidence=reason)
    p.design.runtime_bound = RuntimeBound(seconds=100, evidence="Independent total duration limit")
    assert "Independent total duration limit" in protocol(p)
    assert preview(p)["tail"] is None
    report = analyze(p, rows)
    assert report["verdict"] == "benefit"
    m = report["profiles"][0]["metrics"][0]
    assert m["method"] == "bounded-time" and "tail" not in m
    assert m["interval"] == pytest.approx(bounded([r["effect"] for r in m["tasks"]], 0.05 / 3)[:2])
    assert "Independent total duration limit" in markdown(report)
    altered = analyze(p, [replace(rows[0], seconds=100.001), *rows[1:]])
    assert altered["verdict"] == "uncertain" and "aşıldı" in altered["reason"]
    assert all(x["interval"] is None for x in altered["profiles"][0]["metrics"])
    assert altered["profiles"][0]["metrics"][0]["a"] > 100
    p = example("verifier")
    p.design.runtime_bound = RuntimeBound(seconds=100, evidence="Not a time estimand")
    with pytest.raises(ValueError):
        type(p).model_validate(p.model_dump())


@inference
def test_single_pair_fixed_grid_and_deletion_match_all_omissions():
    from evalcore.reliability import SINGLE_PAIR

    p, rows = fixture(60, 1, "verifier")
    rows = [
        replace(r, success=(r.arm == "B") if i // 2 < 30 else False) for i, r in enumerate(rows)
    ]
    m = analyze(p, rows)["profiles"][0]["metrics"][0]
    assert m["method"] == "bounded-single"
    x = [e["effect"] for e in m["tasks"]]
    assert m["interval"] == pytest.approx(bounded(x, 0.05, SINGLE_PAIR)[:2])
    assert m["deletion_range"][0] == pytest.approx(
        min(bounded(x[:i] + x[i + 1 :], 0.05, SINGLE_PAIR)[0] for i in range(len(x)))
    )
