"""Research-only prerequisites. Older standalone studies keep their original workflow."""

import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path

from evalcore.anchor_check import require_anchors, review_anchors
from evalcore.config import build_matrix, load_study_spec, load_yaml, sha256_file
from evalcore.evidence import load_result
from evalcore.grader_utils import verify_task_references
from evalcore.judge import calibrate_task_anchors
from evalcore.research import Plan, specification
from evalcore.sandbox import docker_image_id, resolve_docker_image
from evalcore.scheduler.provider import atomic_write_json

DECISIONS = ("approve", "exception", "reject", "revise", "repeat", "exclude")
ACCEPT = {"approve", "exception"}


def digest(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True, allow_nan=False).encode()).hexdigest()


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def read(file):
    require(file.is_file() and not file.is_symlink(), f"Missing or unsafe {file.name}")
    return json.loads(file.read_text())


def plan_for(root):
    plan = Plan.model_validate(load_yaml(root / "specs/plan.yaml"))
    require(
        specification(plan) == load_study_spec(root),
        "Plan and study differ. Regenerate in a fresh directory.",
    )
    return plan


def smoke(root):
    from evalcore.config import load_rubric_spec
    from evalcore.evaluation import validate_task
    from evalcore.preflight import check_python_shells, inspect_cli
    from evalcore.profiles import validate_profiles
    from evalcore.runner import collect_study_hashes

    plan = plan_for(root)
    validate_profiles(plan)
    require(plan.version == 2, "Use the original runtime for a legacy study")
    product = load_rubric_spec(root)["product_scoring"]
    require(
        product["method"] == (plan.scoring or "local_checks")
        and (not plan.scoring or product.get("jev_points") == (1.5 if plan.judge else 0))
        and product["scale_max"] == 10
        and product["pass_cut_score"] == 7
        and product["gate_failure_score_cap"] == 5,
        "Research rubric differs from the registered scoring rule",
    )
    image = docker_image_id(resolve_docker_image(root))
    require(image, "Build the Docker image before smoke")
    check_python_shells(image)
    versions = {}
    for provider in sorted({p.provider for p in plan.profiles}):
        state, version = inspect_cli(image, provider)
        require(state == "present", f"Missing or unverified {provider} CLI in the study image")
        if version:
            versions[provider] = version
    inputs = digest(collect_study_hashes(root))
    for sid, key in ((plan.pilot, "pilot"), (plan.main, "main")):
        require(len(build_matrix(root, sid)) == plan.costs[key], "Matrix count mismatch")
    for tid in plan.task_ids:
        task = root / "tasks" / tid
        require((task / "grader/cases.json").is_file(), "Research requires isolated case grading")
        require((task / "reference/alternate").is_dir(), "Provide an alternative solution")
        validate_task(task, plan)
        require(
            not plan.judge or len(list((task / "anchors").glob("*/expected.yaml"))) == 4,
            "Expected four judge anchors",
        )
        cases = json.loads((task / "grader/cases.json").read_text())["cases"]
        original = [
            c for c in cases if not c["id"].startswith("change_") and c.get("critical", True)
        ]
        if plan.sdd:
            require(len({c["gate"] for c in original}) == 3, "Original checks must cover all gates")
            require(
                any(c["id"].startswith("change_") and c.get("critical", True) for c in cases),
                "Missing change assertions",
            )
    if plan.functional_pilot:
        ok, checks = verify_task_references(root, quality_examples=True)
        require(
            all(c["ok"] for c in checks if c["case"].startswith("quality/")),
            "Kalite örnekleri bütün işlevsel testleri geçmeli.",
        )
    else:
        ok, checks = verify_task_references(root)
    require(
        ok
        and all(
            any(c["task_id"] == t and c["case"] == "alternate" for c in checks)
            for t in plan.task_ids
        ),
        "Reference smoke failed",
    )
    anchors = []
    if plan.judge:
        require(review_anchors(root)["state"] != "invalid", "Check judge examples and evidence")
        ready, anchors = calibrate_task_anchors(root, dry_run=True)
        require(ready and len(anchors) == len(plan.task_ids) * 4, "Blind packaging smoke failed")
    require(
        inputs == digest(collect_study_hashes(root))
        and docker_image_id(resolve_docker_image(root)) == image,
        "Smoke inputs changed",
    )
    data = {
        "inputs": inputs,
        "image": image,
        "checks": checks,
        "dry_anchors": len(anchors),
        "cli_versions": versions,
        "ready": True,
    }
    atomic_write_json(root / "artifacts/smoke.json", json.dumps(data, indent=2) + "\n")
    return data


def evidence(root, plan):
    from evalcore.runner import verified_runs

    folder = root / "artifacts" / plan.pilot
    inventory = {"freeze": sha256_file(folder / "freeze.lock.json")}
    for slot, manifest in verified_runs(root, plan.pilot, complete=True):
        stages = {}
        for name in ("grade", "trace", "scorecard") + (("judge",) if plan.judge else ()):
            stages[name] = hashlib.sha256(load_result(slot, name, manifest)).hexdigest()
        inventory[manifest.run_id] = [manifest.evidence_sha256, stages]
    require(len(inventory) == 1 + plan.costs["pilot"], "Incomplete or excluded pilot observations")
    if plan.judge and plan.version == 2:
        inventory["anchors"] = require_anchors(root)
    if plan.needs_review:
        inventory["review"] = sha256_file(folder / "review/human-decisions.json")
    return digest(inventory)


def record_report(root, report):
    plan = plan_for(root)
    require(report["study"] == plan.pilot and not report["archived"], "Expected live pilot")
    require({t["task"] for t in report["tasks"]} == set(plan.task_ids), "Incomplete task coverage")
    bundle = {"report": report, "evidence": evidence(root, plan)}
    token = digest(bundle)
    folder = root / "artifacts" / plan.pilot
    archive = folder / "calibration-reports" / f"{token}.json"
    if not archive.exists():
        atomic_write_json(archive, json.dumps(bundle, indent=2, ensure_ascii=False) + "\n")
    atomic_write_json(
        folder / "calibration.json", json.dumps(bundle, indent=2, ensure_ascii=False) + "\n"
    )
    return token


def allowed(task, action):
    if action == "approve":
        require(
            not task["review_required"],
            "Outstanding warnings require a justified exception or revision",
        )
    elif action == "exception":
        require(
            task["review_required"]
            and not task["holds"]
            and task["action"] not in {"coverage", "execution", "measurement", "sample", "pilot"},
            "Hard hold cannot be waived. Resolve the evidence or repeat the pilot.",
        )
    else:
        require(action in DECISIONS, "Unknown decision")


def history(root, plan):
    folder = root / "artifacts" / plan.pilot
    bundle = read(folder / "calibration.json")
    token = digest(bundle)
    require(read(folder / "calibration-reports" / f"{token}.json") == bundle, "Changed report")
    require(bundle["evidence"] == evidence(root, plan), "Pilot changed. Re-evaluate and review.")
    report = bundle["report"]
    tasks = {t["task"]: t for t in report["tasks"]}
    require(
        not report["archived"]
        and report["study"] == plan.pilot
        and set(tasks) == set(plan.task_ids),
        "Wrong review scope",
    )
    latest = {}
    journal = folder / "reviews"
    previous = None
    files = sorted(journal.glob("*.json"))
    for i, path in enumerate(files, 1):
        entry = read(path)
        require(
            path.name == f"{i:06d}.json"
            and entry["previous"] == previous
            and entry["sha256"] == digest(entry["decision"]),
            "Broken decision history",
        )
        previous = digest(entry)
        item = entry["decision"]
        if item["report"] == token:
            require(item["reviewer"].strip() and item["reason"].strip(), "Missing attribution")
            task = tasks[item["task"]]
            allowed(task, item["action"])
            latest[item["task"]] = item["action"]
    return token, tasks, latest, journal, previous, len(files)


def review(root, token, task, action, reviewer, reason):
    plan = plan_for(root)
    actual, tasks, latest, journal, previous, count = history(root, plan)
    require(token == actual and task in tasks, "Unknown task or stale report")
    require(reviewer.strip() and reason.strip(), "Reviewer and reason required")
    allowed(tasks[task], action)
    item = {
        "task": task,
        "action": action,
        "reviewer": reviewer.strip(),
        "reason": reason.strip(),
        "utc": datetime.now(UTC).isoformat(),
        "report": token,
    }
    entry = {"previous": previous, "decision": item, "sha256": digest(item)}
    journal.mkdir(exist_ok=True)
    with (journal / f"{count + 1:06d}.json").open("x") as stream:
        json.dump(entry, stream, indent=2, ensure_ascii=False)
    latest[task] = action
    return {"recorded": item, "pending": [t for t in tasks if latest.get(t) not in ACCEPT]}


def prerequisites(root: Path, study_id, image_id, hashes):
    if "research" not in load_study_spec(root) and not (root / "specs/plan.yaml").exists():
        return None
    from evalcore.profiles import validate_profiles

    plan = plan_for(root)
    validate_profiles(plan)
    data = read(root / "artifacts/smoke.json")
    require(
        image_id
        and data["image"] == image_id
        and data["inputs"] == digest(hashes)
        and data["ready"] is True,
        "Run research-smoke against this plan and Docker image",
    )
    if study_id == plan.pilot:
        return digest(data)
    require(study_id == plan.main, "Unrecognized study")
    from evalcore.runner import load_or_verify_freeze

    pilot = load_or_verify_freeze(root, plan.pilot)
    require(pilot.docker_image_id == image_id, "Pilot and main image differ")
    token, tasks, latest, _, head, _ = history(root, plan)
    pending = [t for t in tasks if latest.get(t) not in ACCEPT]
    require(not pending, f"Calibration approval missing for {pending}")
    return digest([data, token, head])
