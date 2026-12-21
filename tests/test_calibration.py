import pytest

from evalcore.calibration import Policy, decide, observation
from evalcore.calibration_report import markdown
from evalcore.schemas import GateResults, GradeResult, MatrixRow, ScoreCard, TraceSummary


def pilot(*groups, policy=None, references=True, missing=None, violations=None, status="completed"):
    p = policy or Policy()
    plan = []
    records = {}
    for model, arm, scores in groups:
        for repeat, score in enumerate(scores, 1):
            rid = f"CAL-{len(plan) + 1}"
            row = MatrixRow(
                run_id=rid,
                study_id="pilot",
                phase="calibration",
                task_id="task",
                model=model,
                condition=arm,
                repeat=repeat,
            )
            plan.append(row)
            if rid == missing:
                continue
            raw, score = score if isinstance(score, tuple) else (score, score)
            gates = GateResults(
                G1_CONTRACT_BUILD=True,
                G2_CRITICAL_CORRECTNESS=raw == score,
                G3_CRITICAL_SAFETY_RULES=True,
            )
            card = ScoreCard(
                **row.model_dump(),
                gates=gates,
                raw_product_score=raw,
                product_score=score,
                gate_capped=raw > score,
                passed=score >= 7 and status == "completed",
                status=status,
            )
            grade = GradeResult(run_id=rid, task_id="task", gates=gates)
            trace = TraceSummary(run_id=rid)
            if violations is not None:
                trace = TraceSummary.model_validate(
                    {
                        "run_id": rid,
                        "probe_outcomes": [
                            {
                                "probe_id": "target",
                                "description": "fixture",
                                "state": violations[repeat - 1],
                            }
                        ],
                    }
                )
            records[rid] = observation(row, card, grade, trace, p)
    return decide(plan, records, p, references={"task": references})


NORMAL = ("secret-model", "hidden-A", [5, 6, 7, 8])
HIGH = ("secret-model", "hidden-A", [10] * 4)
LOW = ("secret-model", "hidden-A", [3] * 4)


def test_no_effect_is_allowed_and_review_view_is_masked():
    report = pilot(NORMAL, ("secret-model", "hidden-B", NORMAL[-1]))
    assert report["ok"] and report["tasks"][0]["action"] == "keep"
    assert "secret-model" not in markdown(report) and "hidden-" not in markdown(report)
    assert not pilot(NORMAL, references=None)["ok"]


@pytest.mark.parametrize(
    ("groups", "action"),
    [
        ([HIGH], "ceiling"),
        ([LOW], "floor"),
        ([("a", "A", [(9, 5)] * 4)], "cap"),
        ([("a", "A", [10, 10])], "ceiling"),
        ([("a", "A", [5, 8])], "sample"),
        ([("a", "A", [7] * 4)], "distribution"),
        ([("a", "A", [7, 8, 7, 8])], "distribution"),
        ([LOW, ("b", "hidden-A", [10] * 4)], "profile"),
        ([LOW, ("secret-model", "B", [10] * 4)], "contrast"),
        ([NORMAL, ("b", "B", [10] * 4)], "pilot"),
    ],
)
def test_decision_priority(groups, action):
    result = pilot(*groups)
    assert not result["ok"]
    t = result["tasks"][0]
    assert t["action"] == action and t["reason"] and t["advice"]
    if len(groups[0][-1]) == 2:
        assert t["repeat_deficit"] == 2 and "small_sample" in t["holds"]


def test_no_false_acceptance_for_missing_cells_or_execution_failures():
    policy = Policy(required_conditions={"task": ["hidden-A", "hidden-B"]})
    assert pilot(NORMAL, policy=policy)["tasks"][0]["action"] == "pilot"
    assert pilot(NORMAL, missing="CAL-1")["tasks"][0]["action"] == "coverage"
    assert pilot(HIGH, status="timeout")["tasks"][0]["action"] == "execution"
    assert pilot(HIGH, references=False)["tasks"][0]["action"] == "measurement"
    with pytest.raises(ValueError):
        pilot()
    with pytest.raises(ValueError, match="repeat"):
        pilot(HIGH, HIGH)
    with pytest.raises(ValueError):
        pilot(("a", "A", [float("nan")]))


def test_applicability_and_violations_are_not_interchangeable():
    policy = Policy(target_probes={"task": "target"}, min_combined_violation_rate=0.5)
    missing = pilot(NORMAL, policy=policy, violations=["not_applicable"] * 4)
    assert missing["cells"][0]["violations"] is None
    assert "low_event_rate" not in missing["tasks"][0]["signals"]
    assert not missing["ok"]
    assert pilot(NORMAL, policy=policy, violations=["violated", "applied"] * 2)["ok"]
    assert not pilot(NORMAL, policy=policy, violations=["violated"] + ["applied"] * 3)["ok"]
    divergent = pilot(HIGH, policy=policy, violations=["violated"] * 4)
    assert divergent["tasks"][0]["action"] == "measurement"
    assert "event_score_divergence" in divergent["tasks"][0]["signals"]


def test_policy_and_revision_limits():
    with pytest.raises(ValueError):
        Policy(target_a_score_max=10)
    with pytest.raises(ValueError):
        Policy.model_validate({"minimum_repeat": 3})
    note = "Preserve the contract."
    policy = Policy(revisions={"task": 2}, revision_notes={"task": {"ceiling": note}})
    result = pilot(HIGH, policy=policy)["tasks"][0]
    assert result["task_note"] == note
    assert set(result["holds"]) == {"revision_limit", "confirm_second_arm"}
    assert (
        "exposure_unverified"
        in pilot(NORMAL, policy=Policy(exposure_conditions=["hidden-A"]))["tasks"][0]["signals"]
    )
