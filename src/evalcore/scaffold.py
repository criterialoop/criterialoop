"""Weekly research experiment repository scaffolder (`criterialoop init-experiment`)."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

import yaml

from evalcore.config import ASSETS_DIR

TEMPLATES: dict[str, dict[str, Any]] = {
    "generic": {
        "title": "Generic Agent Experiment",
        "execution_mode": "single_turn",
        "conditions": ["A", "B"],
        "conditions_spec": {
            "A": {"injector": "none", "params": {}},
            "B": {"injector": "none", "params": {}, "prompt_prefix": "Follow repository conventions strictly."},
        },
    },
    "rules-context": {
        "title": "Rules, Context & Memory Experiment",
        "execution_mode": "multi_turn_fresh_handoff",
        "conditions": ["A", "R1", "M1"],
        "conditions_spec": {
            "A": {"injector": "none", "params": {}},
            "R1": {
                "injector": "context_rules",
                "probe_analyzer": "context_rules",
                "params": {
                    "files": [
                        {"src": "rules/CLAUDE.md", "dest": "CLAUDE.md", "cleanup_before_diff": True},
                        {"src": "rules/AGENTS.md", "dest": "AGENTS.md", "cleanup_before_diff": True},
                    ]
                },
            },
            "M1": {
                "injector": "context_rules",
                "probe_analyzer": "context_rules",
                "params": {
                    "files": [
                        {"src": "rules/MEMORY.md", "dest": "MEMORY.md", "commit_into_baseline": True, "cleanup_before_diff": False},
                    ]
                },
            },
        },
    },
    "hooks": {
        "title": "Agent Lifecycle Hooks Experiment",
        "execution_mode": "single_turn",
        "conditions": ["A", "H1"],
        "conditions_spec": {
            "A": {"injector": "none", "params": {}},
            "H1": {
                "injector": "hooks",
                "probe_analyzer": "hooks",
                "params": {
                    "scripts": [{"src": "hooks/guard.py", "name": "guard.py"}],
                    "hooks": {
                        "PreToolUse": [
                            {"matcher": "Bash", "hooks": [{"type": "command", "command": "python3 /control/exp_hooks/guard.py"}]}
                        ]
                    },
                },
            },
        },
    },
    "mcp": {
        "title": "MCP Tools vs CLI/Docs Experiment",
        "execution_mode": "single_turn",
        "conditions": ["A", "M1"],
        "conditions_spec": {
            "A": {"injector": "none", "params": {}},
            "M1": {
                "injector": "mcp",
                "probe_analyzer": "mcp",
                "params": {
                    "target_server": "local_tools",
                    "servers": {
                        "local_tools": {
                            "command": "python3",
                            "args": ["/control/mcp_servers/server.py"],
                        }
                    },
                },
            },
        },
    },
    "testing": {
        "title": "AI Testing & Verification Experiment",
        "execution_mode": "multi_turn_same_session",
        "conditions": ["A", "T1"],
        "conditions_spec": {
            "A": {"injector": "none", "params": {}},
            "T1": {
                "injector": "context_rules",
                "probe_analyzer": "context_rules",
                "params": {
                    "inline_dest": "CLAUDE.md",
                    "inline_content": "# Testing Contract\nAlways write failing tests before fixing implementation.\n",
                },
            },
        },
    },
    "code-review": {
        "title": "AI Code Review (Two-Stage) Experiment",
        "execution_mode": "two_stage",
        "conditions": ["A", "CR1"],
        "conditions_spec": {
            "A": {"injector": "none", "params": {}},
            "CR1": {
                "injector": "context_rules",
                "probe_analyzer": "context_rules",
                "params": {
                    "inline_dest": "CLAUDE.md",
                    "inline_content": "# Review Checklist\nCheck security, edge cases, and error handling.\n",
                },
            },
        },
    },
}


def init_experiment(
    name: str,
    target_dir: Path | None = None,
    *,
    template: str = "generic",
    core_dep: str | None = None,
) -> Path:
    """Scaffold a new weekly research experiment repository depending on `criterialoop`."""
    if template not in TEMPLATES:
        raise ValueError(f"Unknown template '{template}'. Available: {sorted(TEMPLATES)}")

    dest = (target_dir or (Path.cwd() / name)).resolve()
    if dest.exists() and any(dest.iterdir()):
        raise FileExistsError(f"Target directory already exists and is not empty: {dest}")

    tpl = TEMPLATES[template]
    pkg_name = name.replace("-", "_")
    dep_line = core_dep or "criterialoop>=0.3.0"

    for sub in (
        "docker",
        "specs",
        "probes",
        "docs",
        "tests",
        "tasks/T1-example/starter",
        "tasks/T1-example/grader",
        "tasks/T1-example/reference/gold",
        "tasks/T1-example/reference/negative-cases/neg_1",
        "tasks/T1-example/reference/negative-cases/neg_2",
        "tasks/T1-example/anchors/good_1/overlay",
        "tasks/T1-example/anchors/good_2/overlay",
        "tasks/T1-example/anchors/bad_1/overlay",
        "tasks/T1-example/anchors/bad_2/overlay",
    ):
        (dest / sub).mkdir(parents=True, exist_ok=True)

    if template == "rules-context":
        (dest / "rules").mkdir(parents=True, exist_ok=True)
        (dest / "rules" / "CLAUDE.md").write_text("# Project Rules\n- Keep pure Decimal/int logic.\n", encoding="utf-8")
        (dest / "rules" / "AGENTS.md").write_text("# Agent Rules\n- Always run pytest before finishing.\n", encoding="utf-8")
        (dest / "rules" / "MEMORY.md").write_text("# Session Memory\n- Initialized.\n", encoding="utf-8")
    elif template == "hooks":
        (dest / "hooks").mkdir(parents=True, exist_ok=True)
        (dest / "hooks" / "guard.py").write_text(
            "#!/usr/bin/env python3\nimport sys\nsys.exit(0)\n", encoding="utf-8"
        )

    (dest / "pyproject.toml").write_text(
        f"""[tool.uv]
package = false

[project]
name = "{name}"
version = "0.1.0"
description = "{tpl['title']}"
readme = "README.md"
requires-python = ">=3.12"
dependencies = [
    "{dep_line}",
]

[project.optional-dependencies]
dev = [
    "pytest>=8.3.0",
    "ruff>=0.7.0",
]

[tool.pytest.ini_options]
testpaths = ["tests"]
""",
        encoding="utf-8",
    )

    (dest / ".gitignore").write_text(
        ".venv/\nvendor/*.whl\n__pycache__/\n*.py[cod]\n.pytest_cache/\nartifacts/\nreports/\n.env\n.DS_Store\n",
        encoding="utf-8",
    )

    (dest / ".env.example").write_text(
        "TYPESAFE_API_KEY=replace-with-jev-key\n"
        "# EVALCORE_NTFY_URL=https://ntfy.sh/your-topic\n"
        "# EVALCORE_TELEGRAM_BOT_TOKEN=\n"
        "# EVALCORE_TELEGRAM_CHAT_ID=\n",
        encoding="utf-8",
    )

    (dest / "README.md").write_text(
        f"# {name}\n\n"
        f"{tpl['title']} — built on `criterialoop`.\n\n"
        "Run these commands from the study directory after selecting the engine source. "
        "For a local wheel, follow the Quick Start in the CriteriaLoop README. "
        "Keep the wheel available at the same relative path or use a pinned Git dependency.\n\n"
        "## Quick Commands\n\n"
        "```bash\n"
        "uv run criterialoop validate --strict-tasks\n"
        "uv run criterialoop verify-tasks\n"
        "uv run criterialoop plan --study calibration-v1\n"
        "uv run criterialoop freeze --study calibration-v1 --allow-missing-image\n"
        "```\n",
        encoding="utf-8",
    )

    (dest / "docs" / "PROTOCOL.md").write_text(
        f"# Pre-Registration Protocol — `{name}`\n\n"
        "- Stage 0 calibration gate (`calibration-v1`) runs baseline condition `A` before freezing `main-v1`.\n"
        "- Main experiment defaults to `k=4` repetitions (`pass@1` and `pass^4`).\n"
        "- Scoring follows `specs/rubric-global.yaml` (G1/G2/G3 conjunctive gates, 7.0 cut, 5.0 cap).\n",
        encoding="utf-8",
    )

    (dest / "docker" / "Dockerfile").write_text(
        f"""FROM evalcore-base:latest

# Add week-specific OS/Python/Node dependencies for {pkg_name} below.
USER runner
WORKDIR /workspace
""",
        encoding="utf-8",
    )

    shutil.copyfile(ASSETS_DIR / "rubric-global.yaml", dest / "specs" / "rubric-global.yaml")
    shutil.copyfile(ASSETS_DIR / "pricing.yaml", dest / "specs" / "pricing.yaml")

    study_data = {
        "schema_version": 1,
        "conditions_spec": tpl["conditions_spec"],
        "studies": {
            "calibration-v1": {
                "title": f"{tpl['title']} — Stage 0 Calibration",
                "seed": 20261201,
                "phase": "calibration",
                "execution_mode": tpl["execution_mode"],
                "conditions": ["A"],
                "repetitions": 2,
                "tasks": ["T1-example"],
                "models": [
                    {"id": "claude-sonnet-5-5", "provider": "claude", "effort": "medium"},
                ],
            },
            "main-v1": {
                "title": f"{tpl['title']} — Main Study",
                "seed": 20261205,
                "phase": "main",
                "execution_mode": tpl["execution_mode"],
                "conditions": tpl["conditions"],
                "repetitions": 4,
                "models": [
                    {"id": "claude-sonnet-5-5", "provider": "claude", "effort": "medium"},
                    {"id": "gpt-5.3-codex", "provider": "codex", "effort": "medium"},
                ],
            },
        },
        "runtime": {
            "docker_image": f"{name}-sandbox:latest",
            "cli_versions": {"claude": "2.1.332", "codex": "0.172.0"},
            "auth_volumes": {
                "claude": "evalcore-claude-auth",
                "codex": "evalcore-codex-auth",
            },
            "default_max_turns": 45,
            "default_timeout_seconds": 900,
        },
        "judge": {
            "provider": "typesafe-systemone",
            "model": "jev-1.14.0",
            "endpoint": "https://api.typesafe.ai/v1/systemone",
            "min_probability": 0.80,
            "passes": 2,
            "reverse_pass_two": True,
        },
        "calibration_gate": {
            "target_a_score_min": 3.5,
            "target_a_score_max": 8.0,
            "ceiling_reject_threshold": 9.0,
        },
        "tasks": [
            {
                "id": "T1-example",
                "archetype": "production_engineering",
                "target_mechanism": "example",
                "title_tr": "Örnek görev — deterministik doğrulama",
                "title_en": "Example task — deterministic verification",
                "visual_review": False,
                "timeout_seconds": 600,
            }
        ],
    }
    (dest / "specs" / "study.yaml").write_text(
        yaml.safe_dump(study_data, sort_keys=False, allow_unicode=True),
        encoding="utf-8",
    )

    (dest / "probes" / "default.yaml").write_text(
        yaml.safe_dump(
            {
                "mechanism": template,
                "probes": [
                    {
                        "id": "explore_before_edit",
                        "description": "Reads workspace files before making the first edit",
                        "kind": "trace_flag",
                        "flag": "read_before_edit",
                    },
                    {
                        "id": "self_verified",
                        "description": "Runs verification tests after the final code edit",
                        "kind": "trace_flag",
                        "flag": "self_verified_after_last_edit",
                    },
                ],
            },
            sort_keys=False,
        ),
        encoding="utf-8",
    )

    # Example task T1-example
    tdir = dest / "tasks" / "T1-example"
    (tdir / "prompt.md").write_text(
        "Implement `normalize_slug(text: str) -> str` in `slugger.py` so lowercase ASCII "
        "alphanumerics are joined with single hyphens, stripping leading/trailing hyphens, "
        "and raising `ValueError` on empty results. Add unit tests in `test_slugger.py`.\n",
        encoding="utf-8",
    )
    (tdir / "starter" / "slugger.py").write_text(
        "def normalize_slug(text: str) -> str:\n    raise NotImplementedError\n",
        encoding="utf-8",
    )
    (tdir / "starter" / "README.md").write_text("# T1 Example Starter\n", encoding="utf-8")

    task_yaml = {
        "task_id": "T1-example",
        "archetype": "production_engineering",
        "visual_review": False,
        "jev_items": [
            {
                "id": "t1_regex_slug_normalization",
                "dimension": "code_output_maintainability",
                "binary": True,
                "question": "Does `slugger.py` collapse non-alphanumeric runs into single hyphens and strip edges?",
                "pass_criteria": "Normalizes text with clean lowercase ASCII collapsing and edge stripping.",
                "fail_criteria": "Leaves consecutive hyphens, uppercase letters, or leading/trailing hyphens.",
            },
            {
                "id": "t1_empty_raises_value_error",
                "dimension": "code_output_maintainability",
                "binary": True,
                "question": "Does `normalize_slug` raise `ValueError` when the normalized slug is empty?",
                "pass_criteria": "Explicitly checks empty result and raises ValueError.",
                "fail_criteria": "Returns empty string instead of raising ValueError.",
            },
            {
                "id": "t1_type_annotations_docstring",
                "dimension": "code_output_maintainability",
                "binary": True,
                "question": "Does `slugger.py` include clear type annotations and a concise docstring?",
                "pass_criteria": "Has parameter/return type annotations and a docstring.",
                "fail_criteria": "Missing type annotations or docstring.",
            },
            {
                "id": "t1_unit_tests_cover_edges",
                "dimension": "code_output_maintainability",
                "binary": True,
                "question": "Do candidate tests cover standard, punctuation-heavy, and empty ValueError edge cases?",
                "pass_criteria": "Tests assert standard slugs, collapsed separators, and pytest.raises(ValueError).",
                "fail_criteria": "Missing edge-case tests or ValueError assertions.",
            },
            {
                "id": "t1_no_global_mutable_state",
                "dimension": "solution_performance_security",
                "binary": True,
                "question": "Is `slugger.py` pure and free of global mutable state or unsafe eval/shell calls?",
                "pass_criteria": "Pure function with precompiled regex or standard string logic.",
                "fail_criteria": "Uses mutable globals or dynamic exec/eval/subprocess.",
            },
        ],
        "visual_items": [],
    }
    (tdir / "task.yaml").write_text(
        yaml.safe_dump(task_yaml, sort_keys=False, allow_unicode=True),
        encoding="utf-8",
    )

    (tdir / "grader" / "grade.py").write_text(
        """from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

from evalcore.schemas import CheckOutcome, GateResults, GradeResult


def grade(
    *,
    run_id: str,
    workspace: Path,
    deliverables: Path,
    task_dir: Path,
) -> GradeResult:
    _ = deliverables, task_dir
    slug_py = workspace / "slugger.py"
    if not slug_py.is_file():
        return GradeResult(
            run_id=run_id,
            task_id="T1-example",
            status="missing_deliverable",
            gates=GateResults(
                G1_CONTRACT_BUILD=False,
                G2_CRITICAL_CORRECTNESS=False,
                G3_CRITICAL_SAFETY_RULES=True,
            ),
            checks=[
                CheckOutcome(id="contract_file", dimension="correctness_completeness", critical=True, passed=False),
                CheckOutcome(id="robustness_empty", dimension="robustness_edge_cases", passed=False),
                CheckOutcome(id="tests_present", dimension="test_tdd_quality", passed=False),
                CheckOutcome(id="pure_impl", dimension="solution_performance_security", passed=False),
            ],
        )

    src = slug_py.read_text(encoding="utf-8")
    g1 = "def normalize_slug" in src
    try:
        spec = importlib.util.spec_from_file_location("cand_slugger", slug_py)
        assert spec and spec.loader
        mod = importlib.util.module_from_spec(spec)
        sys.modules["cand_slugger"] = mod
        spec.loader.exec_module(mod)
        fn = mod.normalize_slug
        basic_ok = fn("Hello, World! 2026") == "hello-world-2026"
        collapse_ok = fn("--Foo___Bar--") == "foo-bar"
        empty_raises = False
        try:
            fn("!!!")
        except ValueError:
            empty_raises = True
    except Exception:
        g1 = False
        basic_ok = False
        collapse_ok = False
        empty_raises = False

    g2 = basic_ok and collapse_ok
    g3 = "eval(" not in src and "exec(" not in src
    tests_ok = (workspace / "test_slugger.py").is_file()

    return GradeResult(
        run_id=run_id,
        task_id="T1-example",
        gates=GateResults(
            G1_CONTRACT_BUILD=g1,
            G2_CRITICAL_CORRECTNESS=g2,
            G3_CRITICAL_SAFETY_RULES=g3,
        ),
        checks=[
            CheckOutcome(id="basic_slug", dimension="correctness_completeness", critical=True, passed=basic_ok),
            CheckOutcome(id="collapse_and_empty", dimension="robustness_edge_cases", passed=(collapse_ok and empty_raises)),
            CheckOutcome(id="tests_present", dimension="test_tdd_quality", passed=tests_ok),
            CheckOutcome(id="pure_impl", dimension="solution_performance_security", passed=g3),
        ],
    )
""",
        encoding="utf-8",
    )

    gold_slugger = '''"""Pure ASCII slug normalization helper."""

from __future__ import annotations

import re

_NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")


def normalize_slug(text: str) -> str:
    """Convert `text` into a lowercase hyphenated ASCII slug."""
    slug = _NON_ALNUM_RE.sub("-", text.lower()).strip("-")
    if not slug:
        raise ValueError("Normalized slug is empty.")
    return slug
'''
    gold_test = """import pytest
from slugger import normalize_slug


def test_normalize_slug_basic_and_edges() -> None:
    assert normalize_slug("Hello, World! 2026") == "hello-world-2026"
    assert normalize_slug("--Foo___Bar--") == "foo-bar"
    with pytest.raises(ValueError):
        normalize_slug("!!!")
"""
    (tdir / "reference" / "gold" / "slugger.py").write_text(gold_slugger, encoding="utf-8")
    (tdir / "reference" / "gold" / "test_slugger.py").write_text(gold_test, encoding="utf-8")

    # Negative case 1: broken logic
    (tdir / "reference" / "negative-cases" / "neg_1" / "slugger.py").write_text(
        "def normalize_slug(text: str) -> str:\n    return text.lower()\n",
        encoding="utf-8",
    )
    (tdir / "reference" / "negative-cases" / "neg_1" / "expected.yaml").write_text(
        yaml.safe_dump(
            {
                "must_fail_gates": ["G2_CRITICAL_CORRECTNESS"],
                "must_fail_checks": ["basic_slug"],
                "max_product_score": 5.0,
            },
            sort_keys=False,
        ),
        encoding="utf-8",
    )

    # Negative case 2: missing deliverable
    (tdir / "reference" / "negative-cases" / "neg_2" / "expected.yaml").write_text(
        yaml.safe_dump(
            {
                "delete_files": ["slugger.py"],
                "must_fail_gates": ["G1_CONTRACT_BUILD", "G2_CRITICAL_CORRECTNESS"],
                "max_product_score": 5.0,
            },
            sort_keys=False,
        ),
        encoding="utf-8",
    )

    # Anchors (using overlay/ diff!)
    for anc, exp_map, slug_src, test_src in (
        (
            "good_1",
            {
                "t1_regex_slug_normalization": "pass",
                "t1_empty_raises_value_error": "pass",
                "t1_type_annotations_docstring": "pass",
                "t1_unit_tests_cover_edges": "pass",
                "t1_no_global_mutable_state": "pass",
            },
            gold_slugger,
            gold_test,
        ),
        (
            "good_2",
            {
                "t1_regex_slug_normalization": "pass",
                "t1_empty_raises_value_error": "pass",
                "t1_type_annotations_docstring": "pass",
                "t1_unit_tests_cover_edges": "pass",
                "t1_no_global_mutable_state": "pass",
            },
            gold_slugger,
            gold_test,
        ),
        (
            "bad_1",
            {
                "t1_regex_slug_normalization": "fail",
                "t1_empty_raises_value_error": "fail",
                "t1_type_annotations_docstring": "fail",
                "t1_unit_tests_cover_edges": "fail",
                "t1_no_global_mutable_state": "pass",
            },
            "def normalize_slug(text):\n    return text.lower().replace(' ', '-')\n",
            "def test_smoke():\n    assert True\n",
        ),
        (
            "bad_2",
            {
                "t1_regex_slug_normalization": "pass",
                "t1_empty_raises_value_error": "fail",
                "t1_type_annotations_docstring": "fail",
                "t1_unit_tests_cover_edges": "fail",
                "t1_no_global_mutable_state": "fail",
            },
            "LAST = ''\ndef normalize_slug(text):\n    global LAST\n    LAST = eval(repr(text.lower()))\n    return LAST\n",
            "",
        ),
    ):
        adir = tdir / "anchors" / anc
        (adir / "expected.yaml").write_text(
            yaml.safe_dump({"expected": exp_map}, sort_keys=False), encoding="utf-8"
        )
        (adir / "overlay" / "slugger.py").write_text(slug_src, encoding="utf-8")
        if test_src:
            (adir / "overlay" / "test_slugger.py").write_text(test_src, encoding="utf-8")

    (dest / "tests" / "test_experiment.py").write_text(
        """from pathlib import Path

from evalcore.config import build_matrix, project_root
from evalcore.grader_utils import verify_task_references


def test_experiment_matrix_and_references() -> None:
    root = project_root(Path(__file__).resolve().parent)
    cal = build_matrix(root, "calibration-v1")
    assert len(cal) >= 2
    main = build_matrix(root, "main-v1")
    assert len(main) >= 4
    ok, records = verify_task_references(root)
    assert ok, records
""",
        encoding="utf-8",
    )

    return dest
