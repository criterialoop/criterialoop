"""Tests for schemas, matrix generation, task subset filtering, and freeze lock."""

from __future__ import annotations

from collections import Counter
from pathlib import Path

import pytest
import yaml

from evalcore.config import (
    NON_DISTRACTOR_SKILLS,
    build_matrix,
    render_user_prompt,
    resolve_orthogonal_distractors,
)
from evalcore.runner import freeze_study, load_or_verify_freeze


def _write_yaml(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")


def test_matrix_subset_filter_multi_provider_and_orthogonality(tmp_path: Path) -> None:
    _write_yaml(
        tmp_path / "specs" / "skill-registry.yaml",
        {
            "skills": {
                "xlsx": {"domain": "office"},
                "pdf": {"domain": "office"},
                "remotion": {"domain": "video"},
                "frontend": {"domain": "ui"},
                "postgres": {"domain": "db"},
                "playwright": {"domain": "browser"},
                "acme-a": {"domain": "custom_a"},
                "acme-b": {"domain": "custom_b"},
                "systematic-debugging": {"domain": "discipline", "allow_as_distractor": False},
                "test-driven-development": {"domain": "discipline", "allow_as_distractor": False},
            }
        },
    )
    _write_yaml(
        tmp_path / "specs" / "study.yaml",
        {
            "schema_version": 1,
            "studies": {
                "cal": {
                    "title": "Calibration Subset",
                    "seed": 123,
                    "phase": "calibration",
                    "conditions": ["A"],
                    "repetitions": 2,
                    "tasks": ["T2"],
                    "models": ["claude-sonnet-5-5"],
                },
                "main": {
                    "title": "Main Multi-Provider",
                    "seed": 456,
                    "phase": "main",
                    "conditions": ["A", "B", "C1"],
                    "repetitions": 4,
                    "models": [
                        {"id": "claude-sonnet-5-5", "provider": "claude", "effort": "medium"},
                        {"id": "gpt-5.3-codex", "provider": "codex", "effort": "high"},
                    ],
                    "c2_ablation": {"enabled": True, "tasks": ["T1"], "repetitions": 3},
                },
            },
            "runtime": {"docker_image": "evalcore-base:latest", "distractor_count_per_task": 5},
            "judge": {"model": "jev-1.14.0"},
            "tasks": [
                {"id": "T1", "archetype": "tool_craft", "target_skill": "xlsx"},
                {"id": "T2", "archetype": "workflow_discipline", "target_skill": "test-driven-development"},
            ],
        },
    )

    cal = build_matrix(tmp_path, "cal")
    assert len(cal) == 2
    assert {r.task_id for r in cal} == {"T2"}
    assert {r.condition for r in cal} == {"A"}

    main = build_matrix(tmp_path, "main")
    # 2 tasks * 3 conds * 2 models * 4 reps + 1 c2 task * 2 models * 3 reps = 48 + 6 = 54
    assert len(main) == 54
    assert Counter(r.provider for r in main) == {"claude": 27, "codex": 27}
    for row in main:
        if row.condition in ("B", "C1"):
            assert len(row.installed_skills) == 6
            assert row.target_skill in row.installed_skills
            distractors = set(row.installed_skills) - {row.target_skill}
            assert not (distractors & NON_DISTRACTOR_SKILLS)
        elif row.condition == "C2":
            assert row.preload_skill == row.target_skill


def test_distractor_validator_blocks_spillover() -> None:
    bad_registry = {
        "skills": {"a": {"domain": "x"}, "systematic-debugging": {"domain": "y"}},
        "task_distractors": {"T": ["systematic-debugging", "b", "c", "d", "e"]},
    }
    with pytest.raises(ValueError, match="non-orthogonal discipline"):
        resolve_orthogonal_distractors("T", "a", bad_registry, count=5)


def test_unknown_task_subset_raises_and_freeze_detects_drift(tmp_path: Path) -> None:
    _write_yaml(
        tmp_path / "specs" / "study.yaml",
        {
            "studies": {
                "bad": {"seed": 1, "phase": "calibration", "tasks": ["MISSING"], "models": ["claude-sonnet-5-5"]},
                "good": {"seed": 2, "phase": "calibration", "conditions": ["A"], "repetitions": 1, "models": ["claude-sonnet-5-5"]},
            },
            "runtime": {"docker_image": "evalcore-base:latest"},
            "judge": {"model": "jev-1.14.0"},
            "tasks": [{"id": "T1", "archetype": "general"}],
        },
    )
    (tmp_path / "tasks" / "T1").mkdir(parents=True)
    (tmp_path / "tasks" / "T1" / "prompt.md").write_text("Do X.\n", encoding="utf-8")

    with pytest.raises(ValueError, match="unknown task"):
        build_matrix(tmp_path, "bad")

    lock = freeze_study(tmp_path, "good", allow_missing_image=True)
    assert len(lock.matrix) == 1
    assert load_or_verify_freeze(tmp_path, "good").study_id == "good"

    # Mutate prompt after freeze -> must raise drift error
    (tmp_path / "tasks" / "T1" / "prompt.md").write_text("Changed!\n", encoding="utf-8")
    with pytest.raises(ValueError, match="drifted"):
        load_or_verify_freeze(tmp_path, "good")


def test_prompt_policy_preserves_ab_c2_parity() -> None:
    base = "Implement feature X."
    assert render_user_prompt(base, "A", "xlsx") == render_user_prompt(base, "B", "xlsx")
    assert render_user_prompt(base, "A", "xlsx") == render_user_prompt(base, "C2", "xlsx")
    assert "invoke the `xlsx` skill" in render_user_prompt(base, "C1", "xlsx")
