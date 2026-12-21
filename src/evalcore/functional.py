"""Read-only measurements for a predeclared SDD pilot, separate from final scores."""

from pathlib import Path

from evalcore.anchor_check import functional_allowed, review_anchors
from evalcore.approval import plan_for, read, require
from evalcore.evaluation import validate_grade
from evalcore.evidence import load_result
from evalcore.requirements import groups
from evalcore.schemas import GradeResult, TraceSummary


def functional_report(root: Path, sid: str) -> dict:
    from evalcore.runner import verified_runs

    plan = plan_for(root)
    require(plan.functional_pilot and sid == plan.pilot, "Bu plan işlevsel pilot için açılmadı.")
    rows = []
    for slot, m in verified_runs(root, sid, complete=True):
        grade = GradeResult.model_validate_json(load_result(slot, "grade", m))
        trace = TraceSummary.model_validate_json(load_result(slot, "trace", m))
        require(
            grade.status == "graded"
            and m.run_id == grade.run_id == trace.run_id
            and grade.task_id == m.row.task_id
            and all(c.passed is not None and c.score_fraction is None for c in grade.checks),
            "Incomplete functional evidence",
        )
        task = root / "tasks" / m.row.task_id
        validate_grade(task, grade)
        s = grade.solution_performance.get("sdd", {})
        initial = s.get("initial_checks", {})
        final = {c.id: c.passed for c in grade.checks}
        change = {k: v for k, v in final.items() if k.startswith("change_")}
        require(
            initial
            and change
            and set(initial) == final.keys() - change.keys()
            and all(type(v) is bool for v in initial.values())
            and s.get("final_checks") == final,
            "Inconsistent SDD evidence",
        )
        local = groups(read(task / "grader/cases.json")["cases"], set())
        met = sum(all(final[k] for k in ids) for ids in local.values())
        complete = m.status == "completed"
        regressions = sorted(k for k, v in initial.items() if v and not final[k])
        rows.append(
            {
                "run": m.run_id,
                "task": m.row.task_id,
                "provider": m.row.provider,
                "model": m.row.model,
                "arm": m.row.condition,
                "status": m.status,
                "initial_pass": all(initial.values()),
                "change_pass": complete and all(change.values()),
                "regressions": regressions if complete else None,
                "preserved_success": complete and all(initial.values()) and all(final.values()),
                "mandatory_pass": complete and grade.gates.all_passed,
                "requirements_met": met,
                "requirements_total": len(local),
                "local_points": round(8.5 * met / len(local), 4) if complete else None,
                "planning_seconds": s["planning_seconds"],
                "initial_seconds": s["initial_seconds"],
                "change_seconds": s["change_seconds"],
                "pre_code_checkpoint": s["pre_code_checkpoint"],
            }
        )
    require(len(rows) == plan.costs["pilot"], "Incomplete pilot matrix")
    state = review_anchors(root)["state"]
    require(functional_allowed(state), "Eksik veya bozuk hakem kaydı.")
    return {
        "study": sid,
        "scope": "functional_only",
        "calibration": state,
        "local_max": 8.5,
        "full_successes": sum(r["preserved_success"] for r in rows),
        "with_regression": sum(bool(r["regressions"]) for r in rows),
        "incomplete": sum(r["status"] != "completed" for r in rows),
        "runs": rows,
    }
