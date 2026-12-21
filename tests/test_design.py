"""Design validation against matched-question reference calculations and sealed studies."""

import json
from dataclasses import replace
from importlib.util import find_spec

import pytest

from evalcore.cli import main
from evalcore.design import (
    Observation,
    affordable,
    candidates,
    design,
    estimate,
    load_design,
    power,
    profiles,
)
from evalcore.design_view import demo, export_page
from evalcore.research import create, example

needs_scipy = pytest.mark.skipif(find_spec("scipy") is None, reason="Install the design extra")


def test_fresh_project_has_no_empirical_claim(tmp_path, monkeypatch, capsys):
    p = example("sdd", judge="jev-1.14.0")
    root = tmp_path / "pilot"
    create(p, root, tmp_path)
    monkeypatch.chdir(root)
    with pytest.raises(SystemExit) as code:
        main(["research-design", "--json", "--html", "view.html"])
    assert code.value.code == 0
    data = json.loads(capsys.readouterr().out)
    assert data["projection"] is None and data["status"] == "waiting"
    assert data["current"]["runs"] == 64
    assert data["pilot_screen"]["runs"] == 144
    assert data["pilot_screen"]["judge_calls"] == 360
    assert not data["pilot_screen"]["fits"]
    assert not (root / "artifacts").exists()
    assert "/*REPORTS*/" not in (root / "view.html").read_text()
    (root / "artifacts" / p.pilot / "reviews").mkdir(parents=True)
    with pytest.raises(ValueError, match="report missing"):
        load_design(root)


def test_static_page_escapes_labels_and_protects_files(tmp_path):
    p = example("sdd", judge="jev-1.14.0")
    p.topic = "</script><script>window.x=1</script>"
    path = tmp_path / "page.html"
    export_page(path, p, design(p, []))
    assert p.topic not in path.read_text()
    path.write_text("unrelated")
    with pytest.raises(FileExistsError):
        export_page(path, p, design(p, []))


def fixture(q=10, k=4):
    p = example("sdd", judge="jev-1.14.0")
    p.task_ids = [f"task-{i}" for i in range(q)]
    p.pilot_repeats = k
    p.profiles = p.profiles[:1]
    p.max_runs = 10000
    p.max_judge_calls = 30000
    rows = [
        Observation(t, a.id, profiles(p)[0], i, i % 2 == 0, 100 + i + (n * 5 if a.id == "B" else 0))
        for n, t in enumerate(p.task_ids)
        for a in p.arms
        for i in range(1, k + 1)
    ]
    return p, rows


def test_paired_variance_does_not_pair_arbitrary_repeats():
    p, rows = fixture()
    component = estimate(p, rows, "seconds")[0]
    assert component["within"] == pytest.approx(10 / 3)
    assert component["between"] == pytest.approx(25 * 110 / 12 - 10 / 12)
    permuted = [replace(r, repeat=5 - r.repeat) if r.arm == "A" else r for r in rows]
    assert component == estimate(p, permuted, "seconds")[0]
    assert estimate(p, rows, "success")[0]["within"] == pytest.approx(20000 / 3)
    assert estimate(p, rows, "success")[0]["between"] == 0


@pytest.mark.parametrize("q,k", [(2, 30), (1, 2), (8, 4), (12, 1), (10, 3)])
def test_more_repetitions_do_not_create_independent_questions(q, k):
    p, rows = fixture(q, k)
    result = design(p, rows, effect=10)
    assert result["status"] == "extend"
    assert not result["projection"] and result["pilot_screen"]["questions"] >= 9


def test_blocks_unidentified_or_ambiguous_data():
    p, rows = fixture()
    assert design(p, rows)["status"] == "threshold"
    assert design(p, rows, issues=["timeout"])["status"] == "review"
    assert (
        design(p, [replace(r, success=True) for r in rows], metric="success")["status"] == "review"
    )
    for invalid in (
        rows[:-1],
        rows + [rows[0]],
        [replace(rows[0], seconds=float("nan")), *rows[1:]],
        [replace(rows[0], success=None), *rows[1:]],
    ):
        with pytest.raises(ValueError):
            design(p, invalid, effect=10)
    p.design.families = {"task-1": "same", "task-2": "same"}
    assert design(p, rows, effect=10)["status"] == "review"


@needs_scipy
def test_reference_power_and_numerical_tails():
    # R power.t.test(n=34,delta=.5,sd=1,type="paired",strict=TRUE)
    assert power(34, 1, 0.5, 0.05) == pytest.approx(0.8077775013, abs=1e-8)
    assert power(33, 1, 0.5, 0.05) < 0.8
    assert power(100, 1, 0, 0.05) == pytest.approx(0.05)
    assert power(10000, 1, 4, 0.05) == pytest.approx(1)


@needs_scipy
def test_minimum_integer_search_and_stress():
    p, rep = demo()
    choices = rep["projection"]["alternatives"]
    assert len(choices) == 11
    assert rep["sensitivity"]["runs"] >= choices[0]["runs"]
    for c in choices:
        q, k = c["questions"], c["repeats"]
        v = max(e["between"] + e["within"] / k for e in rep["estimates"])
        assert q >= 20 and power(q, v, 25, 0.025) >= 0.8
        assert q == 20 or power(q - 1, v, 25, 0.025) < 0.8
    assert min(x["questions"] for x in candidates(p, rep["estimates"], 1000, 0.80)) == 20
    for effect, target in [(12, 0.8), (25, 0.95)]:
        assert candidates(p, rep["estimates"], effect, target)[0]["runs"] >= choices[0]["runs"]
    assert not candidates(p, rep["estimates"], 0.00001, 0.80)


@needs_scipy
def test_recommends_more_repeats_only_when_they_help():
    p = example("sdd", judge="jev-1.14.0")
    noisy = candidates(p, [{"within": 3000, "between": 0}], 10, 0.8)[0]
    diverse = candidates(p, [{"within": 100, "between": 2900}], 10, 0.8)[0]
    assert noisy["repeats"] > diverse["repeats"]
    assert diverse["questions"] > noisy["questions"]


@needs_scipy
def test_profiles_not_pooled_budgets_include_anchors():
    p, report = demo()
    est = report["estimates"]
    assert len(est) == 2
    p.judge = "jev-1.14.0"
    p.max_judge_calls = 1200
    p.max_runs = 650
    best = affordable(p, est, 25)
    assert best["power"] < 0.8 and best["fits"]
    assert best["runs"] <= 650 and best["judge_calls"] <= 1200
    assert best["judge_calls"] == 2 * best["runs"] + 8 * best["questions"]
    p.max_judge_calls = 100
    assert affordable(p, est, 25) is None


@needs_scipy
def test_no_inferred_threshold_and_explicit_units():
    p, rows = fixture()
    p.max_runs = 100
    assert design(p, rows, effect=5)["status"] == "budget"
    assert design(p, rows, metric="success")["effect"] == p.minimum_gain_pp
    for effect in (0, -2, float("inf")):
        with pytest.raises(ValueError):
            design(p, rows, effect=effect)
    with pytest.raises(ValueError):
        design(example("verifier"), [], metric="seconds")
