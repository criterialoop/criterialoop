"""Offline consistency checks for frozen single-study archives, independent of live grading."""

import argparse
import json
import re
import sys
from collections import defaultdict
from pathlib import Path
from statistics import mean

from evalcore.audit_signals import blind_signals, calibration_signals, has_red_green_evidence
from evalcore.config import sha256_file
from evalcore.evidence import load_result, verify
from evalcore.schemas import GradeResult, MatrixRow, RunManifest, ScoreCard


def require(condition: bool, message: str) -> None:
    if not condition:
        raise ValueError(message)


def safe_file(root: Path, name: str) -> Path:
    path = (root / name).resolve()
    require(path.is_relative_to(root) and path.is_file(), "Missing or external evidence file")
    return path


def read(root: Path, name: str) -> dict:
    data = json.loads(safe_file(root, name).read_text(encoding="utf-8"))
    require(isinstance(data, dict), "Expected a JSON object")
    return data


def index(rows: list[dict]) -> dict[str, dict]:
    result = {}
    for row in rows:
        key = row["run_id"]
        require(bool(re.fullmatch(r"[\w-]+", key)), "Invalid run ID")
        require(key not in result, "Duplicate run ID")
        result[key] = row
    return result


def load_plan(root: Path) -> tuple[dict, list[MatrixRow]]:
    lock = read(root, "freeze.lock.json")
    if (root / "freeze.lock.sha256").exists():
        require(
            safe_file(root, "freeze.lock.sha256").read_text().strip()
            == sha256_file(root / "freeze.lock.json"),
            "Freeze digest changed",
        )
    plan = [json.loads(line) for line in safe_file(root, "matrix.jsonl").read_text().splitlines()]
    require(bool(plan) and plan == lock["matrix"], "Empty or changed matrix")
    ids = index(plan)
    runs = (root / "runs").resolve()
    require(runs.is_relative_to(root) and runs.is_dir(), "Invalid run directory")
    require(
        {p.name for p in runs.iterdir() if p.is_dir()} == set(ids), "Unexpected or missing runs"
    )
    rows = [MatrixRow.model_validate(item, strict=True) for item in plan]
    seen = set()
    for r in rows:
        require(r.study_id == lock["study_id"] and r.phase == rows[0].phase, "Mixed studies")
        key = (cell(r), r.repeat)
        require(r.repeat > 0 and key not in seen, "Duplicate or invalid repeat")
        seen.add(key)
    return lock, rows


def cell(r: MatrixRow) -> tuple[str, ...]:
    return r.task_id, r.condition, r.provider, r.model, r.effort, r.execution_mode


def inspect_judge(root: Path, rid: str, code: str) -> set[str]:
    judge = read(root, f"runs/{rid}/judge.json")
    require(judge["run_id"] == rid and judge["blind_code"] == code, "Judge identity mismatch")
    require(judge["complete"] is True and bool(re.fullmatch(r"[\w-]+", code)), "Invalid judge")
    states = []
    questions = []
    for number in (1, 2):
        prefix = f"blind/jev_raw/{code}.pass{number}"
        request = read(root, prefix + ".request.json")
        response = read(root, prefix + ".response.json")
        require(request["model"] == response["model"] == judge["judge_model"], "Judge mismatch")
        require(
            request["questions"] and request["questions"].keys() == response["answers"].keys(),
            "Missing answers",
        )
        questions.append(set(request["questions"]))
        require(bool(request["state"].strip()), "Empty judge state")
        states.append(request["state"])
    require(questions[0] == questions[1], "Judge questions differ between passes")
    return blind_signals(*states)


def audit_archive(directory: Path) -> dict:
    """Recount planned and valid slots. Fail closed on incomplete or ambiguous evidence."""
    root = directory.resolve()
    lock, rows = load_plan(root)
    main = rows[0].phase == "main"
    gate = None
    if not main and (root / "gate2_report.json").exists():
        report = read(root, "gate2_report.json")
        gate = index(report["runs"])
        require(report["study_id"] == lock["study_id"], "Wrong calibration study")
        require(set(gate) == {r.run_id for r in rows}, "Incomplete calibration")
    local = "judge_model" in lock and lock["judge_model"] is None
    mapping = read(root, "blind/blind-key.json") if gate is None and not local else {}
    require(len(set(mapping.values())) == len(mapping), "Reused blind code")
    critical_failures = defaultdict(list)
    flags = defaultdict(list)
    excluded = []
    planned = defaultdict(list)
    observed = defaultdict(list)
    for r, original in zip(rows, lock["matrix"], strict=True):
        rid = r.run_id
        planned[cell(r)].append(r.repeat)
        prefix = f"runs/{rid}/"
        manifest = read(root, prefix + "manifest.json")
        require(manifest["row"] == original and manifest["run_id"] == rid, "Manifest mismatch")
        require(manifest["study_id"] == r.study_id, "Wrong manifest study")
        require(manifest["docker_image_id"] == lock["docker_image_id"], "Image mismatch")
        if (root / "freeze.lock.sha256").exists() or manifest.get("evidence_sha256"):
            sealed = RunManifest.model_validate(manifest)
            slot = root / prefix
            verify(slot, sealed)
            if sealed.status != "infra_error":
                for stage in ("trace", "grade", "judge", "scorecard"):
                    if (slot / f"{stage}.json").exists():
                        load_result(slot, stage, sealed)
        status = manifest["status"]
        if status == "infra_error":
            excluded.append(rid)
            continue
        require(status in {"completed", "timeout", "budget_exhausted"}, "Unresolved run")
        grade = read(root, prefix + "grade.json")
        trace = read(root, prefix + "trace.json")
        require(trace["run_id"] == grade["run_id"] == rid, "Mismatched evaluation evidence")
        graded = GradeResult.model_validate(grade, strict=True)
        require(graded.task_id == r.task_id and graded.status != "grader_error", "Bad grade")
        require(None not in graded.gates.model_dump().values(), "Unresolved gate")
        for check in graded.checks:
            if check.critical and check.passed is False:
                critical_failures[r.task_id, check.id].append(rid)
        capture = safe_file(root, prefix + "capture/session.jsonl")
        require(capture.stat().st_size > 0, "Empty capture")
        attempt = manifest["attempt_id"]
        require(
            bool(re.fullmatch(r"[\w.-]+", attempt)) and attempt not in {".", ".."},
            "Invalid attempt ID",
        )
        expected = root / prefix / "attempts" / attempt / "capture/session.jsonl"
        require(capture == expected, "Capture does not belong to selected attempt")
        if gate is None:
            record = read(root, prefix + "scorecard.json")
            card = ScoreCard.model_validate(record, strict=True)
            require(card.passed is not None and card.study_id == r.study_id, "Unscored run")
            require(
                card.condition == r.condition and card.execution_mode == r.execution_mode,
                "Wrong condition",
            )
            require(not card.passed or graded.gates.all_passed, "Passed with failed gate")
            require(status == "completed" or not card.passed, "Non-completion marked successful")
            if local:
                require(manifest.get("evidence_sha256") and not (root / prefix / "judge.json").exists(),
                        "Unexpected local evidence")
            else:
                for signal in sorted(inspect_judge(root, rid, mapping[rid])):
                    flags[signal].append(rid)
        else:
            record = gate[rid]
            require(type(record["target_violated"]) is bool, "Missing violation decision")
        for key in ("run_id", "task_id", "model", "provider", "repeat"):
            require(record[key] == original[key], "Mismatched result identity")
        require(record["status"] == status and record["gates"] == grade["gates"], "Result drift")
        score = record["product_score"]
        require(type(score) in (float, int) and 0 <= score <= 10, "Invalid product score")
        observed[cell(r)].append(record)
        if any(
            c["id"] == "tdd_red_before_green_order" and c["passed"] is False
            for c in grade["checks"]
        ):
            with capture.open(encoding="utf-8") as stream:
                if has_red_green_evidence(stream):
                    flags["review_tdd_order"].append(rid)

    require(len(excluded) < len(rows), "No valid observations")
    cells = aggregate_cells(planned, observed, main=main, deterministic=gate is not None)
    # A uniformly failing critical check can indicate an over-specific grader.
    # Flag for independent review, never silently drop the row or change its score.
    totals = defaultdict(int)
    for entry in cells:
        totals[entry["task"]] += entry["valid"]
    for (task, check_id), ids in critical_failures.items():
        if len(set(ids)) == totals[task] and totals[task] >= 4:
            flags[f"universal_failure/{task}/{check_id}"] = sorted(set(ids))
    result = {
        "study": lock["study_id"],
        "planned": len(rows),
        "valid": len(rows) - len(excluded),
        "excluded": sorted(excluded),
        "flags": dict(flags),
        "cells": cells,
    }
    if main:
        result["conditions"] = summarize(cells)
        if (root / "final_analysis.json").is_file():
            published = read(root, "final_analysis.json")
            result["discrepancies"] = compare_summary(result, published)
    return result


def aggregate_cells(
    planned: dict, observed: dict, *, main: bool, deterministic: bool
) -> list[dict]:
    cells = []
    for key, repeats in sorted(planned.items()):
        records = observed[key]
        n = len(records)
        k = len(repeats)
        require(sorted(repeats) == list(range(1, k + 1)), "Non-contiguous repeat plan")
        scores = [x["product_score"] for x in records]
        item = dict(zip(("task", "condition", "provider", "model", "effort", "mode"), key))
        item.update(planned=k, valid=n, mean=round(mean(scores), 4) if scores else None)
        if not deterministic:
            item["passes"] = sum(x["passed"] for x in records)
        if not main:
            violations = sum(x["target_violated"] for x in records) if deterministic else None
            item["violations"] = violations
            item["signals"] = calibration_signals(
                scores,
                capped=sum(x.get("gate_capped", False) for x in records),
                violations=violations,
            )
            if n != k:
                item["signals"].append("incomplete")
        cells.append(item)

    return cells


def summarize(cells: list[dict]) -> dict:
    """Use the frozen number of distinct repeats. Empty cells stay visible."""
    summary = {}
    for condition in sorted({c["condition"] for c in cells}):
        group = [c for c in cells if c["condition"] == condition]
        complete = [c for c in group if c["valid"] == c["planned"]]
        summary[condition] = {
            "valid": sum(c["valid"] for c in group),
            "passes": sum(c["passes"] for c in group),
            "complete": len(complete),
            "incomplete": len(group) - len(complete),
            "consistent": sum(c["passes"] == c["planned"] for c in complete),
        }
    return summary


def compare_summary(result: dict, published: dict) -> list[dict]:
    """Compare the optional legacy table1_valid report without modifying it."""
    discrepancies = []
    table = published["table1_valid"]
    require(set(table) == set(result["conditions"]), "Condition coverage mismatch")
    for field, key in (("valid_count", "valid"), ("raw_count", "planned")):
        if field in published and published[field] != result[key]:
            discrepancies.append(
                {"field": field, "reported": published[field], "recounted": result[key]}
            )
    for condition, observed in result["conditions"].items():
        fields = {"n": "valid", "passes": "passes"}
        if all(c["planned"] == 4 for c in result["cells"] if c["condition"] == condition):
            fields.update(pass4_full="consistent", pass4_cells="complete")
        for field, key in fields.items():
            old = table[condition][field]
            if old != observed[key]:
                discrepancies.append(
                    {
                        "condition": condition,
                        "field": field,
                        "reported": old,
                        "recounted": observed[key],
                    }
                )
    return discrepancies


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path, help="Frozen artifacts/<study> directory")
    args = parser.parse_args()
    try:
        result = audit_archive(args.archive)
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RuntimeError) as exc:
        # Avoid echoing raw candidate text from JSON or schema validation exceptions.
        print(
            f"Archive rejected ({type(exc).__name__}). Check the plan and evidence.",
            file=sys.stderr,
        )
        return 2
    print(json.dumps(result, indent=2, allow_nan=False))
    review = result["flags"] or result["excluded"] or result.get("discrepancies")
    return int(bool(review) or any(c.get("signals") for c in result["cells"]))


if __name__ == "__main__":
    sys.exit(main())
