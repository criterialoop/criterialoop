import pytest

from evalcore.approval import plan_for
from evalcore.calibration import Policy, decide, observation
from evalcore.config import build_matrix
from evalcore.judge import (
    build_anchor_blind_state,
    build_blind_state,
    matching_request,
    validate_jev_response,
)
from evalcore.research import create, example, new_draft, specification
from evalcore.schemas import GateResults, GradeResult, ScoreCard, TraceSummary


def healthy(row, policy):
    gates = GateResults(
        G1_CONTRACT_BUILD=True, G2_CRITICAL_CORRECTNESS=True, G3_CRITICAL_SAFETY_RULES=True
    )
    card = ScoreCard(
        **row.model_dump(),
        gates=gates,
        raw_product_score=10,
        product_score=10,
        gate_capped=False,
        passed=True,
        status="completed",
    )
    grade = GradeResult(run_id=row.run_id, task_id=row.task_id, gates=gates)
    return observation(row, card, grade, TraceSummary(run_id=row.run_id), policy)


@pytest.mark.parametrize("scope,size,calls,steps", [("standard", 4, 88, 90), ("full", 8, 96, 100)])
def test_technical_pilot_scope(tmp_path, scope, size, calls, steps):
    plan = new_draft("sdd")
    assert plan.pilot_scope == "standard" and plan.pilot_repeats == 1
    plan.pilot_scope = scope
    plan.judge = "jev-1.14.0"
    plan.max_judge_calls = calls
    dest = tmp_path / "study"
    create(plan, dest, tmp_path)
    plan = plan_for(dest)
    rows = build_matrix(dest, plan.pilot)
    assert len(rows) == plan.costs["pilot"] == size
    assert len(build_matrix(dest, plan.main)) == plan.costs["main"] == 32
    assert plan.costs["judge_calls"] == calls and plan.costs["agent_steps"] == steps
    policy = Policy.model_validate(specification(plan)["calibration_gate"])
    if scope == "standard":
        assert policy.assignment == {"dates": ["A", "B"], "keys": ["B", "A"]}
    refs = dict.fromkeys(plan.task_ids, True)
    records = {r.run_id: healthy(r, policy) for r in rows}

    def report():
        return decide(rows, records, policy, references=refs)

    assert report()["ok"]
    for task in report()["tasks"]:
        assert task["action"] == "technical" and not task["missing_arms"]
        assert "single_observation" in task["signals"]
        assert not {"ceiling_candidate", "constant", "all_passed"}.intersection(task["signals"])
    first = records[rows[0].run_id]
    first["passed"] = False
    assert not report()["ok"]
    records.pop(rows[0].run_id)
    assert not report()["ok"]
    with pytest.raises(ValueError, match="matrix"):
        decide(rows[1:], records, policy, references=refs)


def test_odd_sdd_schedule_and_legacy_policy():
    plan = new_draft("sdd")
    plan.profiles = plan.profiles[:1]
    assert plan.pilot_count(3, 0, 1) == 1
    assert plan.workload(3, 1, 4)["agent_steps"] == 67
    legacy = example("sdd")
    assert "pilot_scope" not in legacy.model_dump()
    assert legacy.costs["pilot"] == 32
    assert specification(legacy)["calibration_gate"]["minimum_repeats"] == 4


def test_sdd_examples_and_submissions_use_identical_evidence(tmp_path):
    plan = new_draft("sdd")
    root = tmp_path / "study"
    create(plan, root, tmp_path)
    task = plan.task_ids[0]
    code = (root / "tasks" / task / "starter/main.py").read_text() + "\n# change\n"
    for folder in ("workspace_final", "overlay"):
        path = tmp_path / folder
        path.mkdir()
        (path / "main.py").write_text(code)
        (path / "PLAN.md").write_text("private")
    actual = build_blind_state(root, task, tmp_path)
    assert actual == build_anchor_blind_state(root, task, tmp_path)
    assert code in actual and "private" not in actual
    (tmp_path / "overlay/main.py").write_text("# See TASKS.md")
    with pytest.raises(ValueError):
        build_anchor_blind_state(root, task, tmp_path)


def test_checked_jev_distribution_and_order():
    def payload(labels):
        return {"model": "test", "questions": {"q": {"criteria": dict.fromkeys(labels, "rule")}}}

    request = payload(["pass", "fail"])
    assert not matching_request(payload(["fail", "pass"]), request)
    good = {
        "type": "choice",
        "choice": "pass",
        "confidence": 0.58,
        "probabilities": {"pass": 0.79, "fail": 0.21},
    }

    def read(**changes):
        response = {
            "answers": {"q": {**good, **changes}},
            "model": "test",
            "usage": {"input_tokens": 10, "output_tokens": 1},
        }
        return validate_jev_response(request, response)["q"]["probability"]

    assert read() == 0.79
    assert read(confidence=0.6, probabilities={"pass": 0.8, "fail": 0.2}) == 0.8
    for bad in [
        {"confidence": None},
        {"confidence": 0.79},
        {"type": "score"},
        {"choice": "fail"},
        {"probabilities": {"pass": 0.79}},
        {"probabilities": {"pass": 0.79, "fail": 0.5}},
        {"probabilities": {"pass": True, "fail": 0}, "confidence": 1},
        {"probabilities": {"pass": 1.1, "fail": -0.1}},
        {"confidence": float("nan")},
    ]:
        with pytest.raises(ValueError):
            read(**bad)
