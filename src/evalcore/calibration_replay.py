"""Read archived pilots without importing any code from the experiment."""

from collections import defaultdict
from datetime import datetime
from pathlib import Path
from statistics import mean

import yaml

from evalcore.audit import audit_archive, index, load_plan, read, require
from evalcore.calibration import Policy, decide, observation
from evalcore.config import sha256_file
from evalcore.schemas import GradeResult, ScoreCard, TraceSummary


def _deterministic_score(grade, rubric):
    """Reconstruct the legacy pre-judge score over active dimensions only."""
    weights = rubric["default_weights"]
    values = defaultdict(list)
    for check in grade.checks:
        value = check.score_fraction if check.score_fraction is not None else check.passed
        if value is not None:
            require(0 <= value <= 1, "Invalid check score")
            values[check.dimension].append(float(value))
    active = sum(weights.get(k, 0) for k in values)
    require(active > 0 and rubric["scale_max"] == 10, "Unknown deterministic scale")
    raw = round(10 * sum(weights.get(k, 0) * mean(v) for k, v in values.items()) / active, 2)
    score = min(raw, rubric["gate_failure_score_cap"]) if grade.gates.any_failed else raw
    return raw, score


def replay(archives: list[Path], policy: Policy) -> list[dict]:
    require(bool(archives), "No pilots supplied")
    last_time = None
    reports = []
    revisions = defaultdict(int)
    previous = {}
    for path in archives:
        root = path.resolve()
        lock, rows = load_plan(root)
        require(rows[0].phase == "calibration", "Main data cannot be used for calibration")
        require(not (root / "freeze.lock.sha256").exists(), "Use check-calibration for sealed runs")
        require(not any(r["study"] == rows[0].study_id for r in reports), "Repeated study")
        require(root.parent == archives[0].resolve().parent, "Mixed experiments")
        timestamp = datetime.fromisoformat(lock["created_utc"])
        require(last_time is None or timestamp > last_time, "Supply pilots in chronological order")
        last_time = timestamp
        audit = audit_archive(root)
        gate = None
        if (root / "gate2_report.json").exists():
            gate = index(read(root, "gate2_report.json")["runs"])
        hashes = lock["file_hashes"]
        rubric_path = root.parent.parent / "specs/rubric-global.yaml"
        require(sha256_file(rubric_path) == hashes["specs/rubric-global.yaml"], "Rubric drift")
        rubric = yaml.safe_load(rubric_path.read_text())["product_scoring"]
        for task in sorted({r.task_id for r in rows}):
            version = {k: v for k, v in hashes.items() if k.startswith(f"tasks/{task}/")}
            require(bool(version), "Missing task version")
            if task in previous and version != previous[task]:
                revisions[task] += 1
            previous[task] = version
        effective = policy.model_copy(update={"revisions": dict(revisions)})
        records = {}
        for row in rows:
            rid = row.run_id
            if rid in audit["excluded"]:
                continue
            prefix = f"runs/{rid}/"
            grade = GradeResult.model_validate(read(root, prefix + "grade.json"), strict=True)
            trace = TraceSummary.model_validate(read(root, prefix + "trace.json"), strict=True)
            if gate is None:
                card = ScoreCard.model_validate(read(root, prefix + "scorecard.json"), strict=True)
                expected = (
                    min(card.raw_product_score, rubric["gate_failure_score_cap"])
                    if card.gates.any_failed
                    else card.raw_product_score
                )
                require(
                    card.product_score == expected
                    and card.passed
                    == (
                        card.status == "completed"
                        and card.gates.all_passed
                        and expected >= rubric["pass_cut_score"]
                    ),
                    "Archived score or pass drift",
                )
                violation = None
            else:
                record = gate[rid]
                raw, score = _deterministic_score(grade, rubric)
                require(score == record["product_score"], "Deterministic score drift")
                require(record["tdd_red_before_green"] == trace.tdd_red_before_green, "Trace drift")
                violation = record["target_violated"]
                card = ScoreCard(
                    **row.model_dump(),
                    status=record["status"],
                    gates=grade.gates,
                    product_score=score,
                    raw_product_score=raw,
                    gate_capped=raw > score,
                    agent_seconds=read(root, prefix + "manifest.json").get("agent_seconds"),
                )
            records[rid] = observation(
                row,
                card,
                grade,
                trace,
                effective,
                deterministic=gate is not None,
                violation=violation,
            )
        report = decide(
            rows,
            records,
            effective,
            deterministic=gate is not None,
            flags=audit["flags"],
            archived=True,
        )
        require(not reports or report["basis"] == reports[0]["basis"], "Mixed score bases")
        report["freeze_sha256"] = sha256_file(root / "freeze.lock.json")
        report["flags"] = audit["flags"]
        for c in report["cells"]:
            original = next(
                x
                for x in audit["cells"]
                if all(
                    x[k] == c[k]
                    for k in ("condition", "model", "task", "effort", "mode", "provider")
                )
            )
            require(
                c["mean"] == original["mean"]
                and c["n"] == original["valid"]
                and c["passes"] == original.get("passes")
                and c["violations"] == original["violations"],
                "Audit and replay disagree",
            )
        reports.append(report)
    return reports
