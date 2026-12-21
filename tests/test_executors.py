"""Tests for all 4 SessionExecutor execution modes."""

from __future__ import annotations

import json
from pathlib import Path

from evalcore.adapters.base import SessionTelemetry
from evalcore.config import sha256_text
from evalcore.executors.base import StepExecutionOutput, TurnSpec
from evalcore.executors.modes import get_executor
from evalcore.schemas import MatrixRow, TokenUsage


def _setup_task(root: Path, *, with_turns: bool = True) -> None:
    tdir = root / "tasks" / "T1"
    (tdir / "starter").mkdir(parents=True)
    (tdir / "prompt.md").write_text("Main prompt.\n", encoding="utf-8")
    if with_turns:
        (tdir / "task.yaml").write_text(
            "task_id: T1\nturns:\n  - role: plan\n    prompt: Turn 1 plan\n  - role: implement\n    prompt: Turn 2 impl\n",
            encoding="utf-8",
        )


def test_single_turn_and_multi_turn_same_session(tmp_path: Path) -> None:
    _setup_task(tmp_path, with_turns=True)
    seen: list[TurnSpec] = []

    def fake_runner(spec: TurnSpec, cap_dir: Path) -> StepExecutionOutput:
        seen.append(spec)
        sess = cap_dir / "session.jsonl"
        sess.write_text(json.dumps({"type": "result", "subtype": "success"}) + "\n", encoding="utf-8")
        return StepExecutionOutput(
            exit_code=0,
            agent_seconds=2.5,
            timed_out=False,
            docker_image_id="sha256:abc",
            prompt_sha256=sha256_text(spec.prompt),
            stderr_text="",
            session_jsonl=sess,
            hook_jsonl=None,
            telemetry=SessionTelemetry(
                actual_models=["claude-sonnet-5-5"],
                tokens=TokenUsage(input_tokens=10, output_tokens=5),
                terminal_subtype="success",
                session_id=f"sess-{spec.index}",
            ),
        )

    row_single = MatrixRow(run_id="R1", study_id="s1", phase="main", task_id="T1", condition="A", model="claude-sonnet-5-5", repeat=1, execution_mode="single_turn")
    res_single = get_executor("single_turn").execute(tmp_path, row_single, tmp_path / "att1", step_runner=fake_runner)
    assert len(res_single.turns) == 1
    assert seen[0].persist_session is False

    seen.clear()
    row_same = row_single.model_copy(update={"run_id": "R2", "execution_mode": "multi_turn_same_session"})
    res_same = get_executor("multi_turn_same_session").execute(tmp_path, row_same, tmp_path / "att2", step_runner=fake_runner)
    assert len(res_same.turns) == 2
    assert seen[0].persist_session is True and seen[0].resume_session_id is None
    assert seen[1].persist_session is True and seen[1].resume_session_id == "sess-1"
    assert res_same.total_tokens is not None and res_same.total_tokens.input_tokens == 20


def test_fresh_handoff_and_two_stage_modes(tmp_path: Path) -> None:
    _setup_task(tmp_path, with_turns=True)
    seen: list[TurnSpec] = []

    def fake_runner(spec: TurnSpec, cap_dir: Path) -> StepExecutionOutput:
        seen.append(spec)
        sess = cap_dir / "session.jsonl"
        sess.write_text(json.dumps({"type": "result", "subtype": "success"}) + "\n", encoding="utf-8")
        handoff: Path | None = None
        if spec.index == 1 and "HANDOFF.md" in spec.prompt:
            handoff = cap_dir / "ws_handoff.md"
            handoff.write_text("# Handoff\nDone step 1\n", encoding="utf-8")
        return StepExecutionOutput(
            exit_code=0,
            agent_seconds=1.5,
            timed_out=False,
            docker_image_id="sha256:abc",
            prompt_sha256=sha256_text(spec.prompt),
            stderr_text="",
            session_jsonl=sess,
            hook_jsonl=None,
            telemetry=SessionTelemetry(
                actual_models=[spec.model or "claude-sonnet-5-5"],
                tokens=TokenUsage(input_tokens=5, output_tokens=3),
                terminal_subtype="success",
                session_id=f"fresh-{spec.index}",
            ),
            handoff_path=handoff,
        )

    row_handoff = MatrixRow(run_id="R3", study_id="s1", phase="main", task_id="T1", condition="A", model="claude-sonnet-5-5", repeat=1, execution_mode="multi_turn_fresh_handoff")
    res_handoff = get_executor("multi_turn_fresh_handoff").execute(tmp_path, row_handoff, tmp_path / "att3", step_runner=fake_runner)
    assert len(res_handoff.turns) == 2
    assert all(s.persist_session is False and s.resume_session_id is None for s in seen)
    assert "HANDOFF.md" in seen[0].prompt
    assert "Read `HANDOFF.md` first" in seen[1].prompt
    assert res_handoff.turns[0].handoff_path is not None and res_handoff.turns[0].handoff_path.is_file()

    seen.clear()
    row_two = MatrixRow(
        run_id="R4",
        study_id="s1",
        phase="main",
        task_id="T1",
        condition="A",
        model="claude-sonnet-5-5",
        repeat=1,
        execution_mode="two_stage",
        stage2={"provider": "codex", "model": "gpt-5.3-codex", "workspace_mode": "ro", "prompt": "Review code"},
    )
    res_two = get_executor("two_stage").execute(tmp_path, row_two, tmp_path / "att4", step_runner=fake_runner)
    assert len(res_two.turns) == 2
    assert seen[0].role == "produce" and seen[0].readonly_workspace is False
    assert seen[1].role == "verify_review" and seen[1].readonly_workspace is True
    assert seen[1].provider == "codex" and seen[1].model == "gpt-5.3-codex"
