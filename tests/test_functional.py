import json

import pytest
from pydantic import ValidationError

from evalcore import approval, evaluation
from evalcore.anchor_check import functional_allowed
from evalcore.config import load_yaml
from evalcore.functional import functional_report
from evalcore.research import Plan, create, example, new_draft, specification


def test_separate_pilot_is_explicit_and_sdd_only(tmp_path):
    for template in ("verifier", "sdd"):
        for judge in (None, "jev-1.14.0"):
            plan = example(template, judge=judge)
            plan.scoring = "requirements"
            assert "functional_pilot" not in plan.model_dump()
            assert "functional_pilot" not in specification(plan)["evaluation"]
            if template != "sdd" or not judge:
                with pytest.raises(ValidationError):
                    Plan.model_validate(dict(plan.model_dump(), functional_pilot=True))
    plan = new_draft("sdd")
    root = tmp_path / "default"
    create(plan, root, tmp_path)
    with pytest.raises(ValueError, match="işlevsel"):
        functional_report(root, plan.pilot)


def test_controlled_criteria_and_runbook(tmp_path):
    plan = example("sdd", judge="jev-1.14.0")
    plan.scoring = "requirements"
    plan.functional_pilot = True
    root = tmp_path / "pilot"
    create(plan, root, tmp_path)
    assert approval.plan_for(root) == plan
    assert not plan.needs_review
    manual = (root / "README.md").read_text()
    assert (
        manual.index("--functional")
        < manual.index("calibrate-anchors")
        < manual.index("evalcore judge")
    )
    with pytest.raises(ValueError, match="işlevsel"):
        functional_report(root, plan.main)
    task = root / "tasks" / plan.task_ids[0]
    cases = task / "grader/cases.json"
    checks = json.loads(cases.read_text())
    checks["cases"][0]["requirement"] = load_yaml(task / "task.yaml")["jev_items"][0]["id"]
    cases.write_text(json.dumps(checks))
    with pytest.raises(ValueError, match="kalite"):
        evaluation.validate_task(task, plan)


def test_evidence_states():
    for state in ("pending", "passed", "failed"):
        assert functional_allowed(state)
    for state in ("incomplete", "invalid", "disabled", "missing", None):
        assert not functional_allowed(state)
