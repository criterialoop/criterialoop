"""End-to-end tests for init-experiment scaffolder, CLI, visual-only review UI, and reports."""

from __future__ import annotations

import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest

from evalcore.cli import main as cli_main
from evalcore.reporting import generate_reports
from evalcore.review_ui import generate_blind_review_ui
from evalcore.runner import freeze_study
from evalcore.scaffold import init_experiment
from evalcore.schemas import (
    GateResults,
    GradeResult,
    JudgeItemResult,
    JudgeResult,
    MatrixRow,
    RunManifest,
    TraceSummary,
)


def test_scaffold_validate_freeze_verify_and_report(tmp_path: Path, monkeypatch) -> None:
    exp_dir = init_experiment("week-hooks", target_dir=tmp_path / "week-hooks", template="hooks")
    assert (exp_dir / "docker" / "Dockerfile").is_file()
    assert "FROM evalcore-base:latest" in (exp_dir / "docker" / "Dockerfile").read_text(encoding="utf-8")

    monkeypatch.chdir(exp_dir)
    with pytest.raises(SystemExit) as exc1:
        cli_main(["validate", "--strict-tasks"])
    assert exc1.value.code == 0

    with pytest.raises(SystemExit) as exc2:
        cli_main(["verify-tasks"])
    assert exc2.value.code == 0

    lock = freeze_study(exp_dir, "calibration-v1", allow_missing_image=True)
    assert len(lock.matrix) == 2

    # Run the scaffolded experiment's own pytest file via current interpreter
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", "-q"],
        cwd=exp_dir,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr

    # Seed one completed run and verify visual-only review UI + bilingual reports
    sdir = exp_dir / "artifacts" / "main-v1"
    rdir = sdir / "runs" / "RUN-001"
    prev_dir = rdir / "deliverables" / "_previews"
    prev_dir.mkdir(parents=True)
    (prev_dir / "screen.png").write_bytes(b"PNG")

    manifest = RunManifest(
        run_id="RUN-001",
        study_id="main-v1",
        attempt_id="att-1",
        row=MatrixRow(
            run_id="RUN-001",
            study_id="main-v1",
            phase="main",
            task_id="T1-example",
            condition="H1",
            provider="codex",
            model="gpt-5.3-codex",
            repeat=1,
        ),
        status="completed",
        started_utc=datetime.now(UTC),
        agent_seconds=10.0,
        provider="codex",
    )
    (rdir / "manifest.json").write_text(manifest.model_dump_json(), encoding="utf-8")
    (rdir / "grade.json").write_text(
        GradeResult(
            run_id="RUN-001",
            task_id="T1-example",
            gates=GateResults(G1_CONTRACT_BUILD=True, G2_CRITICAL_CORRECTNESS=True, G3_CRITICAL_SAFETY_RULES=True),
            visual_previews=["deliverables/_previews/screen.png"],
        ).model_dump_json(),
        encoding="utf-8",
    )
    (rdir / "trace.json").write_text(
        TraceSummary(run_id="RUN-001", provider="codex", mechanism_type="hooks", mechanism_exposure="triggered_target").model_dump_json(),
        encoding="utf-8",
    )
    (rdir / "judge.json").write_text(
        JudgeResult(
            run_id="RUN-001",
            blind_code="abcd1234",
            judge_model="jev-1.14.0",
            items=[
                JudgeItemResult(
                    item_id="text_q",
                    dimension="code_output_maintainability",
                    question="Should NOT appear in visual-only UI",
                    needs_human_review=True,
                )
            ],
            visual_items=[
                JudgeItemResult(
                    item_id="vis_q",
                    dimension="visual_design",
                    question="Visual layout clean?",
                    needs_human_review=True,
                )
            ],
            complete=False,
        ).model_dump_json(),
        encoding="utf-8",
    )

    ui_html = generate_blind_review_ui(sdir, root=exp_dir, visual_only=True).read_text(encoding="utf-8")
    assert "Visual layout clean?" in ui_html
    assert "Should NOT appear in visual-only UI" not in ui_html

    outs = generate_reports(exp_dir, "main-v1")
    for p in outs.values():
        assert p.is_file()
    assert "Exposure → Adherence → Delta" in outs["rapor_md"].read_text(encoding="utf-8")
    assert "gpt-5.3-codex" in outs["report_md"].read_text(encoding="utf-8")
