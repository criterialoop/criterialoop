from datetime import UTC, datetime

import pytest

from evalcore.config import build_matrix, load_rubric_spec
from evalcore.grading import compact_json_equal
from evalcore.requirements import groups, jev_fraction, score_requirements
from evalcore.research import create, new_draft
from evalcore.schemas import (
    CheckOutcome,
    GateResults,
    GradeResult,
    JudgeItemResult,
    JudgePassAnswer,
    JudgeResult,
    RunManifest,
)
from evalcore.scoring import compute_scorecard


def decision(key, first, second):
    passes = [
        JudgePassAnswer(
            pass_number=i,
            choice="pass" if p >= 0.5 else "fail",
            probabilities={"pass": p, "fail": 1 - p},
            confidence=abs(2 * p - 1),
        )
        for i, p in enumerate([first, second], 1)
    ]
    return JudgeItemResult(item_id=key, question=key, source="jev", passes=passes)


@pytest.mark.parametrize(
    "first,second,value",
    [
        (0.80, 0.90, 1),
        (0.2, 0.2, 0),
        (0.79, 0.79, 0.79),
        (0.87, 0.75, 0.81),
        (0.9, 0.1, 0.5),
        (0.8, 0.79999, 0.799995),
    ],
)
def test_submission_fraction(first, second, value):
    assert float(jev_fraction(decision("q", first, second))) == pytest.approx(value)


def test_requirement_scores(tmp_path):
    p = new_draft("verifier")
    assert p.scoring == "requirements"
    p.judge = "jev-1.14.0"
    p.max_judge_calls = 144
    assert not p.needs_review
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
    cases = [
        {"id": str(i), "requirement": name}
        for i, name in enumerate(["x", "x", "y", "a", "b", "b", "-"])
    ]
    grade = GradeResult(
        run_id=m.run_id,
        task_id=row.task_id,
        checks=[
            CheckOutcome(
                id=c["id"], dimension="correctness_completeness", passed=True, critical=True
            )
            for c in cases
        ],
        gates=GateResults(**dict.fromkeys(GateResults.model_fields, True)),
    )
    judge = JudgeResult(
        run_id=m.run_id,
        blind_code="z",
        judge_model=p.judge,
        complete=True,
        items=[decision("a", 0.95, 0.92), decision("b", 0.87, 0.75)],
    )
    rubric = load_rubric_spec(root)

    def score():
        return compute_scorecard(m, grade, None, judge, rubric, requirements=cases)

    assert score().product_score == 9.86 and score().passed
    assert [d.weight for d in score().dimensions] == [4.25, 4.25, 0.75, 0.75]
    judge.items = [decision("a", 0.05, 0.05), decision("b", 0.1, 0.1)]
    assert score().product_score == 8.5 and score().passed
    judge.items = [decision("a", 0.95, 0.95), decision("b", 0.95, 0.95)]
    grade.gates.G2_CRITICAL_CORRECTNESS = False
    grade.checks[-1].passed = False
    assert score().raw_product_score == 10 and score().product_score == 5 and not score().passed
    grade.checks[-1].passed = True
    for i in (4, 5):
        grade.checks[i].passed = False
        assert score().raw_product_score == 9.25 and score().product_score == 5
        assert not score().passed and score().dimensions[-1].dimension == "jev_conflict/b"
    assert score_requirements(cases, grade, None, 0)[1] == 7.5
    with pytest.raises(ValueError):
        score_requirements(cases, grade, None, 1.5)
    judge.items[0].passes.pop()
    with pytest.raises(ValueError):
        score()
    grade.checks.pop()
    with pytest.raises(ValueError):
        score_requirements(cases, grade, None, 0)
    with pytest.raises(ValueError):
        groups([{"id": "only", "requirement": "-", "critical": False}], set())


def test_compact_json():
    expected = '{"s":"\\u00e7","n":1}\n'
    assert compact_json_equal('{"n":1,"s":"\\u00E7"}\n', expected)
    for bad in [
        expected.strip(),
        expected + " ",
        expected + "\n",
        expected.replace(",", ", "),
        expected.replace("1", "true"),
        expected.replace("1", "1.0"),
        expected.replace("1", '1,"n":1'),
        expected.replace("\\u00e7", "ç"),
    ]:
        assert not compact_json_equal(bad, expected)
