"""No provider sessions needed for these SDD checks."""

import json
from types import SimpleNamespace

import pytest

from evalcore import sdd

LINE = "Keep the original behavior at the upper bound."
COMMON = "A generic line shared by several documents."


def test_followup_context_is_study_wide(tmp_path):
    policy = tmp_path / "specs/sdd-context.txt"
    policy.parent.mkdir()
    args = (tmp_path, "initial", "later", "delta")
    assert sdd.change_prompt(*args) == "initial\n\nlater\ndelta"
    policy.write_text("change-only\n")
    assert sdd.change_prompt(*args) == "later\ndelta"
    policy.write_text("unknown")
    with pytest.raises(ValueError):
        sdd.change_prompt(*args)


@pytest.fixture
def capture(tmp_path):
    initial = tmp_path / "initial/workspace_final"
    initial.mkdir(parents=True)
    (initial / "SPEC.md").write_text(LINE + "\n" + COMMON)
    (initial / "PLAN.md").write_text(COMMON + "\nPrepare a different set of examples.")
    (initial / "TASKS.md").write_text("short")
    (tmp_path / "stages/change").mkdir(parents=True)
    return tmp_path


def evidence(capture, provider, events):
    log = capture / "stages/change/session.jsonl"
    log.write_text("".join(json.dumps(event) + "\n" for event in events))
    data = sdd.document_evidence(capture, provider, sdd.FILES, True)
    assert LINE not in json.dumps(data)
    return data


def command(text, code=0):
    return {
        "type": "item.completed",
        "item": {
            "id": "read",
            "type": "command_execution",
            "command": "cat *.md",
            "aggregated_output": text,
            "status": "completed",
            "exit_code": code,
        },
    }


@pytest.mark.parametrize("text,code", [("SPEC.md", 0), (COMMON, 0), (LINE, 1), (LINE, None)])
def test_name_shared_text_and_failed_or_incomplete_reads(capture, text, code):
    data = evidence(capture, "codex", [command(text, code)])
    assert all(d["content"] == "insufficient" for d in data.values())


def test_codex_result_and_edit_order(capture):
    edit = {
        "type": "item.completed",
        "item": {
            "id": "write",
            "type": "file_change",
            "changes": [{"path": "main.py"}],
        },
    }
    for events, early in [
        ([command(LINE), edit], True),
        ([edit, command(LINE)], False),
        ([command(LINE)], None),
    ]:
        data = evidence(capture, "codex", events)
        assert data["SPEC.md"] == {"content": "observed", "before_first_edit": early}
        assert data["PLAN.md"]["content"] == "insufficient"
    assert evidence(capture, "codex", [edit])["SPEC.md"]["content"] == "not_observed"
    assert evidence(capture, "codex", [])["SPEC.md"]["content"] == "insufficient"


def test_claude_result_must_arrive_before_edit(capture):
    def use(name):
        return {
            "type": "assistant",
            "message": {
                "content": [
                    {
                        "type": "tool_use",
                        "name": name,
                        "id": name,
                        "input": {"file_path": "SPEC.md"},
                    }
                ]
            },
        }

    result = {
        "type": "user",
        "message": {
            "content": [{"type": "tool_result", "tool_use_id": "Read", "content": "1→" + LINE}]
        },
    }
    events = [use("Read"), use("Edit"), result]
    assert evidence(capture, "claude", events)["SPEC.md"]["before_first_edit"] is False
    result["message"]["content"][0]["is_error"] = True
    assert evidence(capture, "claude", events)["SPEC.md"]["content"] == "insufficient"


def test_document_checkpoints_and_preservation(capture, monkeypatch):
    def grade(**outcomes):
        return SimpleNamespace(
            checks=[SimpleNamespace(id=k, passed=v) for k, v in outcomes.items()]
        )

    monkeypatch.setattr(
        sdd, "isolated_grade", lambda *a, **kw: grade(one=True, two=True, three=False)
    )
    task = capture / "task"
    (task / "starter").mkdir(parents=True)
    (capture / "prepared").mkdir()
    (capture / "prepared/SPEC.md").write_text(LINE)
    manifest = SimpleNamespace(
        status="completed",
        provider="codex",
        row=SimpleNamespace(condition_spec={"plan_before_code": True}),
        turns=[
            SimpleNamespace(role=role, status="completed", agent_seconds=1, exit_code=0)
            for role in ("prepare", "implement", "change")
        ],
    )
    evidence(capture, "codex", [command(LINE)])
    attempt = capture / "attempt"
    attempt.mkdir()
    for name in ("initial", "prepared", "stages"):
        (attempt / "capture").mkdir(exist_ok=True)
        (capture / name).rename(attempt / "capture" / name)
    result = sdd.measure_change(
        task, attempt, manifest, grade(one=True, two=False, three=True, change_x=True)
    )
    assert result["prepared_files"] == ["SPEC.md"] and not result["pre_code_checkpoint"]
    assert result["carried_files"] == list(sdd.FILES)
    assert result["retained_checks"] == ["one"] and result["regressions"] == ["two"]
    assert not result["preserved_success"] and result["initial_seconds"] == 2
    lines = sdd.document_summary(
        [dict(result, arm="B", profile=["sample"])], {"arms": ["B"], "profile": ["sample"]}
    )
    assert "içeriği görülen 1" in lines[0] and "koruyan 0" in lines[0]
