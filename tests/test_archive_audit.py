"""Self-contained regression cases. All inputs are invented, no weekly repos required."""

import json
import sys
from pathlib import Path

import pytest

from evalcore.audit import audit_archive, main
from evalcore.audit_signals import blind_signals, calibration_signals, has_red_green_evidence


def put(path: Path, obj: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj))


def change(path: Path, **updates) -> None:
    put(path, json.loads(path.read_text()) | updates)


def create(root, *, phase="main", k=4, infra=()):
    rows = []
    mapping = {}
    gates = {
        "G1_CONTRACT_BUILD": True,
        "G2_CRITICAL_CORRECTNESS": True,
        "G3_CRITICAL_SAFETY_RULES": True,
    }
    for i in range(1, k + 1):
        rid = f"example-{i}"
        slot = root / "runs" / rid
        row = {
            "study_id": "demo",
            "run_id": rid,
            "task_id": "task",
            "phase": phase,
            "provider": "test",
            "model": "example",
            "condition": "control",
            "repeat": i,
        }
        rows.append(row)
        status = "infra_error" if i in infra else "completed"
        put(
            slot / "manifest.json",
            {
                "row": row,
                "study_id": "demo",
                "run_id": rid,
                "status": status,
                "docker_image_id": "image",
                "attempt_id": "first",
            },
        )
        put(
            slot / "grade.json",
            {"run_id": rid, "task_id": "task", "status": "graded", "gates": gates, "checks": []},
        )
        put(slot / "trace.json", {"run_id": rid})
        put(slot / "attempts/first/capture/session.jsonl", {"type": "example"})
        (slot / "capture").symlink_to("attempts/first/capture", target_is_directory=True)
        put(
            slot / "scorecard.json",
            dict(**row, status=status, gates=gates, passed=True, product_score=8),
        )
        mapping[rid] = f"code{i}"
        put(
            slot / "judge.json",
            {"run_id": rid, "blind_code": mapping[rid], "complete": True, "judge_model": "judge"},
        )
        for pass_no in (1, 2):
            base = root / "blind/jev_raw" / f"code{i}.pass{pass_no}"
            put(
                Path(f"{base}.request.json"),
                {"state": "patch", "questions": {"q": {}}, "model": "judge"},
            )
            put(Path(f"{base}.response.json"), {"answers": {"q": {}}, "model": "judge"})
    put(root / "blind/blind-key.json", mapping)
    write_plan(root, rows)
    return rows


def write_plan(root, rows):
    put(root / "freeze.lock.json", {"matrix": rows, "study_id": "demo", "docker_image_id": "image"})
    (root / "matrix.jsonl").write_text("".join(json.dumps(row) + "\n" for row in rows))


def test_recount_and_report_mismatch(tmp_path):
    create(tmp_path, infra=(4,))
    put(
        tmp_path / "final_analysis.json",
        {"table1_valid": {"control": {"passes": 3, "n": 3, "pass4_full": 1, "pass4_cells": 1}}},
    )

    def snapshot():
        return {
            p: (p.stat().st_mtime_ns, p.read_bytes()) for p in tmp_path.rglob("*") if p.is_file()
        }

    before = snapshot()
    report = audit_archive(tmp_path)
    assert snapshot() == before
    assert report["excluded"] == ["example-4"]
    assert report["conditions"]["control"] == {
        "passes": 3,
        "valid": 3,
        "consistent": 0,
        "complete": 0,
        "incomplete": 1,
    }
    assert {d["field"] for d in report["discrepancies"]} == {"pass4_full", "pass4_cells"}


@pytest.mark.parametrize("k", [1, 3, 4, 6])
def test_complete_cell_uses_its_own_frozen_denominator(tmp_path, k):
    create(tmp_path, k=k)
    assert audit_archive(tmp_path)["conditions"]["control"]["consistent"] == 1


@pytest.mark.parametrize("status", ["timeout", "budget_exhausted"])
def test_model_failure_is_retained(tmp_path, status):
    create(tmp_path)
    slot = tmp_path / "runs/example-1"
    change(slot / "manifest.json", status=status)
    change(slot / "scorecard.json", status=status, passed=False, product_score=3)
    assert audit_archive(tmp_path)["conditions"]["control"] == {
        "passes": 3,
        "valid": 4,
        "consistent": 0,
        "complete": 1,
        "incomplete": 0,
    }


@pytest.mark.parametrize(
    "case",
    [
        "duplicate_repeat",
        "duplicate_id",
        "gap",
        "empty",
        "drift",
        "missing",
        "extra",
        "traversal",
        "bad_capture",
        "outside",
    ],
)
def test_invalid_archive_rejected(tmp_path, case):
    root = tmp_path / "study"
    rows = create(root)
    capture = root / "runs/example-1/capture/session.jsonl"
    if case == "duplicate_repeat":
        rows[0]["repeat"] = 2
    elif case == "duplicate_id":
        rows[0]["run_id"] = rows[1]["run_id"]
    elif case == "gap":
        rows[0]["repeat"] = 5
        change(root / "runs/example-1/manifest.json", row=rows[0])
        change(root / "runs/example-1/scorecard.json", repeat=5)
    elif case == "empty":
        rows.clear()
    elif case == "missing":
        capture.unlink()
    elif case == "extra":
        (root / "runs/extra").mkdir()
    elif case == "bad_capture":
        capture.write_bytes(b"")
    elif case == "outside":
        other = tmp_path / "outside"
        capture.rename(other)
        capture.symlink_to(other)
    elif case == "traversal":
        rows[0]["run_id"] = "../outside"
    write_plan(root, rows)
    if case == "drift":
        (root / "matrix.jsonl").write_text("")
    with pytest.raises(ValueError):
        audit_archive(root)


@pytest.mark.parametrize(
    "filename,updates",
    [
        ("manifest", {"status": "pending"}),
        ("manifest", {"docker_image_id": "swapped"}),
        ("grade", {"status": "grader_error"}),
        ("trace", {"run_id": "wrong"}),
        ("scorecard", {"model": "swapped"}),
        ("scorecard", {"passed": None}),
        ("scorecard", {"product_score": float("nan")}),
        ("scorecard", {"condition": "other"}),
        ("judge", {"complete": False}),
        ("judge", {"blind_code": "wrong"}),
    ],
)
def test_corrupt_slot_rejected(tmp_path, filename, updates):
    create(tmp_path, k=1)
    change(tmp_path / "runs/example-1" / f"{filename}.json", **updates)
    with pytest.raises(ValueError):
        audit_archive(tmp_path)


def test_even_second_pass_comments_are_scanned(tmp_path):
    create(tmp_path, k=1)
    change(tmp_path / "blind/jev_raw/code1.pass2.request.json", state='"""See AGENTS.md"""')
    assert audit_archive(tmp_path)["flags"] == {
        "rule_filename": ["example-1"],
        "judge_state_changed": ["example-1"],
    }
    assert blind_signals("# CLAUDE.md", "# CLAUDE.md") == {"rule_filename"}
    assert blind_signals("agentsXmd", "agentsXmd") == set()


def test_calibration_diagnostics_do_not_pool_opposite_profiles(tmp_path):
    rows = create(tmp_path, phase="calibration", k=8)
    for i, row in enumerate(rows):
        slot = tmp_path / "runs" / row["run_id"]
        row.update(model="alpha" if i < 4 else "beta", repeat=i % 4 + 1)
        change(slot / "manifest.json", row=row)
        change(slot / "scorecard.json", **row, product_score=10 if i < 4 else 3, passed=i < 4)
    write_plan(tmp_path, rows)
    first, second = audit_archive(tmp_path)["cells"]
    assert "ceiling_candidate" in first["signals"]
    assert "floor_candidate" in second["signals"]
    assert "review_violation_measurement" in calibration_signals([10] * 4, violations=4)
    assert "review_gate_cap" in calibration_signals([5] * 4)
    assert "no_observations" in calibration_signals([])
    assert "small_sample" in calibration_signals([5, 7])


def bash(identifier, command, result):
    call = {"type": "tool_use", "name": "Bash", "id": identifier, "input": {"command": command}}
    response = {"type": "tool_result", "tool_use_id": identifier, "content": result}
    return [
        json.dumps({"type": role, "message": {"content": [block]}})
        for role, block in [("assistant", call), ("user", response)]
    ]


def test_tdd_replay_requires_linked_results_and_order():
    cmd = "cat >> tests/test_demo.py <<'EOF'\nassert f() == 2\nEOF\npytest -q"
    test = bash("a", cmd, "1 failed")
    fix = bash("b", "python - <<'EOF'\nopen('src/a.py','w').write(s)\nEOF\npytest", "2 passed")
    assert has_red_green_evidence(test + fix)
    assert not has_red_green_evidence(fix + test)
    assert not has_red_green_evidence(test + fix[:1])
    assert not has_red_green_evidence([test[0], *fix, test[1]])
    for invalid in [
        bash("a", cmd, "1 passed"),
        bash("a", cmd, "[GUARDRAIL_BLOCK:x] 1 failed"),
        bash("a", cmd.replace("f() == 2", "False"), "1 failed"),
    ]:
        assert not has_red_green_evidence(invalid + fix)


def test_cli_distinguishes_invalid_from_review_and_success(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["audit", str(tmp_path)])
    create(tmp_path, k=1)
    assert main() == 0
    change(tmp_path / "blind/jev_raw/code1.pass2.request.json", state="RUN-003")
    assert main() == 1
    (tmp_path / "runs/example-1/scorecard.json").write_text("private invalid input")
    assert main() == 2
    captured = capsys.readouterr()
    assert "private invalid input" not in captured.err + captured.out


def test_uniform_failure_prompts_review_without_changing_scores(tmp_path):
    create(tmp_path)
    for i in range(1, 5):
        slot = tmp_path / "runs" / f"example-{i}"
        gates = json.loads((slot / "grade.json").read_text())["gates"]
        gates["G2_CRITICAL_CORRECTNESS"] = False
        change(
            slot / "grade.json",
            gates=gates,
            checks=[
                {
                    "id": "payment_rounding",
                    "dimension": "correctness_completeness",
                    "critical": True,
                    "passed": False,
                }
            ],
        )
        change(slot / "scorecard.json", gates=gates, passed=False, product_score=5)
    report = audit_archive(tmp_path)
    assert len(report["flags"]["universal_failure/task/payment_rounding"]) == 4
    assert report["conditions"]["control"]["passes"] == 0


def test_unresolved_gate_or_false_success_is_invalid(tmp_path):
    create(tmp_path, k=1)
    slot = tmp_path / "runs/example-1"
    gates = json.loads((slot / "grade.json").read_text())["gates"]
    for state in (None, False):
        gates["G2_CRITICAL_CORRECTNESS"] = state
        change(slot / "grade.json", gates=gates)
        change(slot / "scorecard.json", gates=gates)
        with pytest.raises(ValueError):
            audit_archive(tmp_path)


def test_gate2_requires_exact_coverage_and_consistent_identity(tmp_path):
    rows = create(tmp_path, phase="calibration")
    records = [
        json.loads((tmp_path / "runs" / row["run_id"] / "scorecard.json").read_text())
        | {"target_violated": True, "product_score": 10}
        for row in rows
    ]
    report = tmp_path / "gate2_report.json"
    put(report, {"runs": records, "study_id": "demo"})
    assert "review_violation_measurement" in audit_archive(tmp_path)["cells"][0]["signals"]
    for broken in (
        records[:-1],
        records + [records[0]],
        records[:-1] + [records[-1] | {"task_id": "bad"}],
    ):
        change(report, runs=broken)
        with pytest.raises(ValueError):
            audit_archive(tmp_path)


def test_capture_from_different_attempt_is_invalid(tmp_path):
    create(tmp_path, k=1)
    slot = tmp_path / "runs/example-1"
    put(slot / "attempts/second/capture/session.jsonl", {"type": "other"})
    change(slot / "manifest.json", attempt_id="second")
    with pytest.raises(ValueError, match="selected attempt"):
        audit_archive(tmp_path)
