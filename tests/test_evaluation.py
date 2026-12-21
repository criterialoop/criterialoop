"""Offline research-plan acceptance checks. No real credentials, providers or archives."""

from datetime import UTC, datetime

import pytest
import yaml

from evalcore import budget, casebank, costs, design, evaluation, judge, spending, studio
from evalcore.cli import main
from evalcore.config import build_matrix, load_rubric_spec, load_yaml
from evalcore.research import Plan, create, example
from evalcore.schemas import CheckOutcome, GateResults, GradeResult, RunManifest
from evalcore.scoring import compute_scorecard


def test_model_free_draft_never_becomes_a_run(tmp_path):
    app = studio.Studio(tmp_path)
    draft = app.listings()["templates"]["sdd"]
    assert draft["judge"] is None
    draft["profiles"] = []
    result = app.request({"op": "save-plan", "plan": draft})
    assert result["costs"]["runs"] is result["costs"]["usd"] is None
    assert result["costs"]["judge_calls"] == 0
    assert studio.Studio(tmp_path).listings()["drafts"] == [draft]
    with pytest.raises(ValueError, match="model profili"):
        app.build(draft)
    assert not app.roots
    with pytest.raises(ValueError):
        Plan.model_validate({**draft, "judge": "another-model"})


def test_local_plan_no_judge_dependencies(tmp_path, monkeypatch):
    plan = example("verifier")
    c = casebank.seed("keys", False)
    c.criteria = []
    c.validate_ready()
    casebank.write_task(tmp_path / "custom/keys", "keys", c, "en", "v1")
    plan.package = "custom"
    plan.task_ids = ["keys"]
    root = tmp_path / "study"
    create(plan, root, tmp_path)
    task = root / "tasks/keys"
    assert not (task / "anchors").exists()
    assert not load_yaml(task / "task.yaml").get("jev_items")
    assert "evalcore judge" not in (root / "README.md").read_text()
    assert "evalcore calibrate-anchors" not in (root / "README.md").read_text()
    assert design.costs(plan, 1, 4)["judge_calls"] == 0
    report = budget.optimize(plan, budget.Limits(runs=2000, judge=0))
    assert report["chosen"]["judge_calls"] == 0
    scenario = costs.defaults(root, plan)
    totals = costs.forecast(plan, scenario, {})
    assert all(p["requests"] == p["jev"] == 0 for p in totals["phases"].values())
    monkeypatch.chdir(root)
    monkeypatch.setattr(judge, "typesafe_api_key", lambda *_: pytest.fail("Key lookup"))
    for command in (
        ["validate", "--strict-tasks"],
        ["judge", "--study", plan.pilot],
        ["calibrate-anchors"],
    ):
        with pytest.raises(SystemExit) as result:
            main(command)
        assert result.value.code == 0
    assert not (root / "artifacts").exists()
    with pytest.raises(ValueError, match="kapalı"):
        judge.evaluate_state_with_jev(root, "evidence", [{}], root / "cache", "blind")
    with pytest.raises(spending.SpendStop), spending.charge(root, None, "jev", "jev-1.14.0", "a"):
        pytest.fail("Unexpected dispatch")


def test_scoring_counts_checks_once_and_preserves_gates(tmp_path):
    p = example("verifier")
    root = tmp_path / "study"
    create(p, root, tmp_path)
    row = build_matrix(root, p.pilot)[0]
    m = RunManifest(
        run_id=row.run_id,
        study_id=p.pilot,
        attempt_id="a",
        row=row,
        status="completed",
        started_utc=datetime.now(UTC),
    )
    checks = [
        CheckOutcome(
            id=str(i),
            dimension="robustness_edge_cases" if i else "correctness_completeness",
            passed=i != 3,
        )
        for i in range(4)
    ]
    grade = GradeResult(
        run_id=m.run_id,
        task_id=row.task_id,
        checks=checks,
        gates=GateResults(**dict.fromkeys(GateResults.model_fields, True)),
    )
    rubric = load_rubric_spec(root)

    def score():
        return compute_scorecard(m, grade, None, None, rubric)

    assert score().product_score == 7.5 and score().passed
    assert sum(d.evidence_count for d in score().dimensions) == 4
    assert score().human_passed is None
    grade.gates.G1_CONTRACT_BUILD = False
    assert score().product_score == 5 and not score().passed
    grade.checks.append(checks[0])
    with pytest.raises(ValueError, match="duplicate"):
        score()


def test_missing_duplicate_and_stale_evidence(tmp_path):
    p = example("sdd")
    p.qualitative = True
    create(p, tmp_path / "a", tmp_path)
    task = tmp_path / "a/tasks/dates"
    assert not (task / "anchors").exists()
    path = task / "task.yaml"
    data = load_yaml(path)
    assert "jev_items" not in data
    data["human_items"][0]["id"] = "basic"
    path.write_text(yaml.safe_dump(data))
    with pytest.raises(ValueError, match="Duplicate"):
        evaluation.validate_task(task, p)
    cards = [{"blind_code": "a", "items": [{"key": "current"}]}]
    answer = {"decision": "fail", "note": "Comment conflicts with implementation"}
    for invalid in [{}, {"old": answer}, {"current": {**answer, "note": " "}}]:
        with pytest.raises(ValueError):
            evaluation.review_results(cards, invalid)
    assert evaluation.review_results(cards, {"current": answer}) == {"a": False}


@pytest.mark.parametrize(
    ("choices", "prob", "expected"),
    [
        (["pass", "pass"], 0.80, "pass"),
        (["pass", "pass"], 0.79, None),
        (["pass", "fail"], 0.99, None),
    ],
)
def test_jev_is_an_independent_opinion(tmp_path, monkeypatch, choices, prob, expected):
    p = example("sdd", judge="jev-1.14.0")
    root = tmp_path / "study"
    create(p, root, tmp_path)
    items = load_yaml(root / "tasks/dates/task.yaml")["jev_items"]
    key = items[0]["id"]
    calls = []
    monkeypatch.setattr(judge, "typesafe_api_key", lambda *_: "fixture")

    def fake(endpoint, token, payload):
        choice = choices[len(calls)]
        calls.append(payload)
        probability = 0.98 if len(calls)==1 else prob
        return {
            "model": p.judge,
            "usage":{"input_tokens":10,"output_tokens":2},
            "answers": {
                key: {
                    "choice": choice,
                    "type":"choice",
                    "confidence": 2*probability-1,
                    "probabilities": {choice:probability, "pass" if choice=="fail" else "fail":1-probability},
                }
            },
        }

    monkeypatch.setattr(judge, "_call_jev_api", fake)
    for _ in range(2):
        (opinion,) = judge.evaluate_state_with_jev(
            root,
            "code",
            items,
            root / "cache",
            "a",
            blind_code="a",
            human_decisions={"a:" + key: {"decision": "fail"}},
        )
        assert opinion.value == expected and opinion.source == "jev"
        assert opinion.score_fraction is None
    assert len(calls) == 2
