"""Study freeze, multi-provider scheduler orchestration, grading, tracing, and scoring."""

from __future__ import annotations

import json
import re
import time
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

from evalcore.adapters.registry import get_adapter
from evalcore.approval import prerequisites
from evalcore.config import (
    build_matrix,
    load_experiment_plugin,
    load_rubric_spec,
    load_study_spec,
    sha256_file,
)
from evalcore.evidence import load_result, save_result, verify
from evalcore.grading import isolated_grade
from evalcore.judge import load_task_judge_items
from evalcore.sandbox import (
    docker_image_id,
    python_profile,
    resolve_auth_volume,
    resolve_docker_image,
)
from evalcore.scheduler.notifier import WebhookNotifier
from evalcore.scheduler.provider import AuthRequiredError, ProviderScheduler
from evalcore.scheduler.window import ActiveWindow
from evalcore.schemas import (
    FreezeLock,
    GradeResult,
    JudgeResult,
    RunManifest,
    ScoreCard,
    TraceSummary,
)
from evalcore.scoring import compute_scorecard
from evalcore.trace_analyzer import analyze_trace


def study_dir(root: Path, study_id: str) -> Path:
    if not re.fullmatch(r"[\w-][\w.-]*", study_id):
        raise ValueError("Invalid study identifier")
    return root / "artifacts" / study_id


def collect_study_hashes(root: Path) -> dict[str, str]:
    hashes = {"@core/docker/python-path.sh": sha256_file(python_profile())}
    # Pin the code interpreting the records as well as the weekly inputs.
    package = Path(__file__).parent
    for pattern in ("*.py", "assets/*.yaml"):
        for source in sorted(package.rglob(pattern)):
            hashes["@core/" + source.relative_to(package).as_posix()] = sha256_file(source)
    for path in [
        *root.glob("*.py"),
        root / "pyproject.toml",
        root / "uv.lock",
        root / "PROTOCOL.md",
        root / "SOURCES.md",
    ]:
        if path.is_symlink():
            raise ValueError("Unpinned input link")
        if path.is_file():
            hashes[path.name] = sha256_file(path)
    for rel_dir in (
        "specs",
        "skills",
        "tasks",
        "docker",
        "rules",
        "memory",
        "hooks",
        "mcp",
        "probes",
        "injectors",
        "runners",
        "analysis",
        "scripts",
    ):
        base = root / rel_dir
        if base.is_symlink():
            raise ValueError("Unpinned study directory")
        if not base.is_dir():
            continue
        for p in sorted(base.rglob("*")):
            if p.is_symlink():
                raise ValueError(f"Unpinned symlink in study inputs: {p}")
            if (
                not p.is_file()
                or p.name == ".DS_Store"
                or ".pytest_cache" in p.parts
                or "__pycache__" in p.parts
                or "node_modules" in p.parts
            ):
                continue
            hashes[str(p.relative_to(root))] = sha256_file(p)
    return hashes


def freeze_study(root: Path, study_id: str, *, allow_missing_image: bool = False) -> FreezeLock:
    spec = load_study_spec(root)
    sdir = study_dir(root, study_id)
    sdir.mkdir(parents=True, exist_ok=True)
    lock_path = sdir / "freeze.lock.json"

    rows = build_matrix(root, study_id)
    if not rows or len({r.run_id for r in rows}) != len(rows):
        raise ValueError("Expected a non-empty plan with unique IDs")
    for row in rows:
        if not all(
            re.fullmatch(r"[\w-][\w.-]*", x) for x in [row.run_id, row.task_id, row.provider]
        ):
            raise ValueError("Invalid matrix identifier")
    runtime = spec.get("runtime", {})
    image = resolve_docker_image(root)
    img_id = docker_image_id(image)
    if img_id is None and not allow_missing_image:
        raise RuntimeError(
            f"Cannot freeze study '{study_id}': Docker image '{image}' is not built."
        )

    cli_versions: dict[str, str] = dict(runtime.get("cli_versions") or {})
    if runtime.get("claude_cli_version") and "claude" not in cli_versions:
        cli_versions["claude"] = str(runtime["claude_cli_version"])
    if runtime.get("codex_cli_version") and "codex" not in cli_versions:
        cli_versions["codex"] = str(runtime["codex_cli_version"])

    lock = FreezeLock(
        study_id=study_id,
        created_utc=datetime.now(UTC),
        seed=int(spec["studies"][study_id]["seed"]),
        docker_image=image,
        docker_image_id=img_id,
        cli_versions=cli_versions,
        claude_cli_version=cli_versions.get("claude"),
        codex_cli_version=cli_versions.get("codex"),
        judge_model=None
        if "evaluation" in spec and not spec.get("judge")
        else str((spec.get("judge") or {}).get("model", "jev-1.14.0")),
        file_hashes=collect_study_hashes(root),
        matrix=rows,
    )

    lock.prerequisite_sha256 = prerequisites(root, study_id, img_id, lock.file_hashes)

    if lock.prerequisite_sha256:
        from evalcore.approval import read

        lock.cli_versions.update(read(root / "artifacts/smoke.json").get("cli_versions", {}))

    if lock_path.is_file():
        existing = FreezeLock.model_validate_json(lock_path.read_text(encoding="utf-8"))
        if existing.file_hashes != lock.file_hashes or existing.matrix != lock.matrix:
            raise ValueError(
                f"Frozen study '{study_id}' inputs changed after freeze! "
                "Start a new study version instead of modifying frozen inputs."
            )
        if existing.docker_image_id != img_id or existing.docker_image != image:
            raise ValueError("Frozen Docker image changed")
        return load_or_verify_freeze(root, study_id)

    lock_path.write_text(lock.model_dump_json(indent=2) + "\n", encoding="utf-8")
    (sdir / "freeze.lock.sha256").write_text(sha256_file(lock_path) + "\n")
    with (sdir / "matrix.jsonl").open("w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(row.model_dump_json() + "\n")
    return lock


def load_or_verify_freeze(root: Path, study_id: str) -> FreezeLock:
    lock_path = study_dir(root, study_id) / "freeze.lock.json"
    if not lock_path.is_file():
        raise FileNotFoundError(
            f"Study '{study_id}' is not frozen yet. Run `criterialoop freeze --study {study_id}` first."
        )
    checksum = lock_path.with_suffix(".sha256")
    if not checksum.is_file() or checksum.read_text().strip() != sha256_file(lock_path):
        raise ValueError(
            "Missing or changed freeze seal. Use the archive auditor for historical data."
        )
    lock = FreezeLock.model_validate_json(lock_path.read_text(encoding="utf-8"))
    plan = [
        json.loads(line) for line in (lock_path.parent / "matrix.jsonl").read_text().splitlines()
    ]
    if (
        lock.study_id != study_id
        or not plan
        or plan != [r.model_dump(mode="json") for r in lock.matrix]
        or build_matrix(root, study_id) != lock.matrix
    ):
        raise ValueError("Empty or changed frozen plan")
    current_hashes = collect_study_hashes(root)
    if current_hashes != lock.file_hashes:
        changed = sorted(
            k
            for k in set(current_hashes) | set(lock.file_hashes)
            if current_hashes.get(k) != lock.file_hashes.get(k)
        )
        raise ValueError(
            f"Frozen inputs drifted for '{study_id}' ({len(changed)} files changed, e.g. {changed[:5]})."
        )
    if (
        prerequisites(root, study_id, lock.docker_image_id, current_hashes)
        != lock.prerequisite_sha256
    ):
        raise ValueError("Study prerequisites changed after freeze")
    return lock


def run_study(
    root: Path,
    study_id: str,
    *,
    auto_wait: bool = False,
    active_window: str | None = None,
    limit: int | None = None,
    only_task: str | None = None,
    only_provider: str | None = None,
    only_model: str | None = None,
    only_block: str | None = None,
    retry_infra_errors: bool = False,
    notifier: WebhookNotifier | None = None,
    skip_auth_check: bool = False,
) -> dict[str, int]:
    """Execute frozen matrix using ProviderScheduler with per-provider sequential auth safety."""
    lock = load_or_verify_freeze(root, study_id)
    spec = load_study_spec(root)
    if "evaluation" in spec and spec.get("judge"):
        from evalcore.anchor_check import functional_allowed, require_anchors, review_anchors
        from evalcore.approval import plan_for

        if spec["evaluation"].get("functional_pilot") and study_id == plan_for(root).pilot:
            if not functional_allowed(review_anchors(root)["state"]):
                raise ValueError("Eksik veya bozuk hakem kaydını inceleyin.")
        else:
            require_anchors(root)
    load_experiment_plugin(root)
    sdir = study_dir(root, study_id)
    image = resolve_docker_image(root)

    if not lock.docker_image_id or docker_image_id(image) != lock.docker_image_id:
        raise ValueError("Frozen Docker image unavailable or changed")
    image = lock.docker_image_id
    if not skip_auth_check:
        providers = sorted(
            {
                r.provider
                for r in lock.matrix
                if (not only_task or r.task_id == only_task)
                and (not only_provider or r.provider == only_provider)
                and (not only_model or r.model == only_model)
                and (not only_block or r.block == only_block)
            }
        )
        for prov in providers:
            adapter = get_adapter(prov)
            vol = resolve_auth_volume(root, prov, adapter)
            logged_in, _ = adapter.check_auth_volume(image, vol, lock_dir=sdir)
            if not logged_in:
                raise AuthRequiredError(
                    f"{prov} auth volume '{vol}' is not signed in. "
                    f"Run `criterialoop docker-login --provider {prov}` first.",
                    provider=prov,
                )

    from evalcore.spending import execution_options

    window_obj = ActiveWindow.parse(active_window) if active_window else None
    scheduler = ProviderScheduler(
        auto_wait=auto_wait or execution_options(root)["auto_wait"],
        active_window=window_obj,
        limit=limit,
        only_task=only_task,
        only_provider=only_provider,
        only_model=only_model,
        only_block=only_block,
        retry_infra_errors=retry_infra_errors,
        notifier=notifier,
    )
    scheduler.execute_matrix(
        root,
        study_id,
        lock.matrix,
        cli_versions=lock.cli_versions,
        claude_cli_version=lock.claude_cli_version,
    )
    return study_status(root, study_id)


def verified_runs(
    root: Path, study_id: str, *, complete: bool = False
) -> Iterator[tuple[Path, RunManifest]]:
    lock = load_or_verify_freeze(root, study_id)
    runs = study_dir(root, study_id) / "runs"
    ids = {r.run_id for r in lock.matrix}
    if len(ids) != len(lock.matrix) or (
        runs.exists() and any(p.name not in ids for p in runs.iterdir() if p.is_dir())
    ):
        raise ValueError("Unexpected or duplicate run")
    for row in lock.matrix:
        slot = runs / row.run_id
        mpath = slot / "manifest.json"
        if not mpath.is_file() and not complete:
            continue
        manifest = RunManifest.model_validate_json(mpath.read_bytes())
        if manifest.row != row or manifest.docker_image_id != lock.docker_image_id:
            raise ValueError("Run did not use the frozen plan or image")
        verify(slot, manifest)
        if manifest.status == "infra_error":
            continue
        if manifest.status not in {"completed", "timeout", "budget_exhausted"}:
            raise ValueError("Unresolved run")
        yield slot, manifest


def grade_study(root: Path, study_id: str, *, force: bool = False) -> int:
    """Grade selected sealed attempts offline. Infrastructure failures stop evaluation."""
    count = 0
    for slot, manifest in verified_runs(root, study_id):
        if (slot / "grade.json").exists() and not force:
            load_result(slot, "grade", manifest)
            continue
        started = time.monotonic()
        task = root / "tasks" / manifest.row.task_id
        result = isolated_grade(task, slot / "attempts" / manifest.attempt_id, manifest)
        if (manifest.row.stage2 or {}).get("sdd"):
            from evalcore.sdd import measure_change

            result.solution_performance["sdd"] = measure_change(
                task, slot / "attempts" / manifest.attempt_id, manifest, result
            )
        result.grader_seconds = round(time.monotonic() - started, 3)
        verify(slot, manifest)
        save_result(slot, "grade", result.model_dump_json(indent=2) + "\n")
        count += 1
    return count


def _resolve_probes_path(root: Path, manifest: RunManifest) -> Path | None:
    if manifest.row.target_skill:
        p = root / "skills" / manifest.row.target_skill / "probes.yaml"
        if p.is_file():
            return p
    task_probes = root / "tasks" / manifest.row.task_id / "probes.yaml"
    if task_probes.is_file():
        return task_probes
    if manifest.row.target_mechanism:
        mech_probes = root / "probes" / f"{manifest.row.target_mechanism}.yaml"
        if mech_probes.is_file():
            return mech_probes
    default_probes = root / "probes" / "default.yaml"
    if default_probes.is_file():
        return default_probes
    return None


def trace_study(root: Path, study_id: str) -> int:
    """Run trace analyzer + 3-layer mechanism probes on every captured run."""
    load_experiment_plugin(root)
    count = 0
    for slot, manifest in verified_runs(root, study_id):
        cap = (slot / "capture").resolve()
        probes = _resolve_probes_path(root, manifest)
        hook_path = cap / "hook-events.jsonl"
        summary = analyze_trace(
            manifest,
            cap / "session.jsonl",
            patch_path=cap / "workspace.patch",
            transcript_path=cap / "transcript.md",
            deliverables_dir=(slot / "deliverables").resolve(),
            probes_path=probes,
            hook_events_path=hook_path if hook_path.is_file() else None,
        )
        save_result(slot, "trace", summary.model_dump_json(indent=2) + "\n")
        count += 1
    return count


def score_study(root: Path, study_id: str) -> list[ScoreCard]:
    """Compute canonical ScoreCards for every run in the study."""
    rubric = load_rubric_spec(root)
    spec = load_study_spec(root)
    visual_tasks = {t["id"] for t in spec.get("tasks", []) if t.get("visual_review")}
    from evalcore.approval import read
    from evalcore.config import load_yaml
    from evalcore.evaluation import review_cards, review_results, validate_advice, validate_grade

    policy = spec.get("evaluation")
    if policy and policy.get("functional_pilot"):
        from evalcore.anchor_check import require_anchors

        require_anchors(root)
    human = {}
    if policy and policy["human"]:
        folder = study_dir(root, study_id)
        cards_to_review = review_cards(root, study_id)
        decisions = read(folder / "review/human-decisions.json")
        results = review_results(cards_to_review, decisions)
        mapping = read(folder / "blind/blind-key.json")
        human = {rid: results[code] for rid, code in mapping.items()}
    cards: list[ScoreCard] = []
    for slot, manifest in verified_runs(root, study_id, complete=True):
        grade = GradeResult.model_validate_json(load_result(slot, "grade", manifest))
        trace = TraceSummary.model_validate_json(load_result(slot, "trace", manifest))
        judge = (
            JudgeResult.model_validate_json(load_result(slot, "judge", manifest))
            if (slot / "judge.json").is_file()
            else None
        )
        expected = {
            item["id"]
            for group in load_task_judge_items(root, manifest.row.task_id)
            for item in group
        }
        if policy:
            validate_grade(root / "tasks" / manifest.row.task_id, grade)
            if spec["judge"]:
                items = load_yaml(root / "tasks" / manifest.row.task_id / "task.yaml")["jev_items"]
                validate_advice(judge, manifest, items, spec["judge"]["model"])
            elif judge is not None or expected:
                raise ValueError("Unexpected judge evidence for local evaluation")
        elif expected:
            if not judge or not judge.complete:
                raise ValueError("Missing or incomplete judgment")
            items = [*judge.items, *judge.visual_items]
            if (
                len(items) != len(expected)
                or {x.item_id for x in items} != expected
                or any(x.score_fraction is None or x.needs_human_review for x in items)
            ):
                raise ValueError("Incomplete judge evidence")
        if (
            manifest.status in {"timeout", "budget_exhausted"}
            and judge is not None
            and not judge.complete
        ):
            raise ValueError("Unresolved judgment on non-completion")
        manifest.grader_seconds = grade.grader_seconds
        if grade.task_id != manifest.row.task_id or any(
            x.run_id != manifest.run_id for x in (grade, trace, judge) if x
        ):
            raise ValueError("Mixed evaluation identities")
        weights = (
            rubric["product_scoring"]["visual_artifact_weights"]
            if manifest.row.task_id in visual_tasks
            else rubric["product_scoring"].get("default_weights")
        )
        card = compute_scorecard(
            manifest,
            grade,
            trace,
            judge,
            rubric,
            task_weights_override=weights,
            requirements=read(root / "tasks" / manifest.row.task_id / "grader/cases.json")["cases"]
            if policy and policy["scoring"] == "requirements"
            else None,
        )
        if human:
            card.human_passed = human[manifest.run_id]
            if not card.human_passed and card.passed is True:
                card.passed = False
        save_result(slot, "scorecard", card.model_dump_json(indent=2) + "\n")
        cards.append(card)
    return cards


def study_status(root: Path, study_id: str) -> dict[str, int]:
    sdir = study_dir(root, study_id)
    lock_path = sdir / "freeze.lock.json"
    planned = (
        len(FreezeLock.model_validate_json(lock_path.read_text(encoding="utf-8")).matrix)
        if lock_path.is_file()
        else len(build_matrix(root, study_id))
    )
    runs_dir = sdir / "runs"
    counts = {
        "planned": planned,
        "completed": 0,
        "infra_error": 0,
        "graded": 0,
        "traced": 0,
        "judged": 0,
    }
    if runs_dir.is_dir():
        for slot in runs_dir.iterdir():
            if (slot / "manifest.json").is_file():
                status = RunManifest.model_validate_json(
                    (slot / "manifest.json").read_bytes()
                ).status
                if status == "infra_error":
                    counts["infra_error"] += 1
                    continue
                if status in {"completed", "timeout", "budget_exhausted"}:
                    counts["completed"] += 1
            if (slot / "grade.json").is_file():
                counts["graded"] += 1
            if (slot / "trace.json").is_file():
                counts["traced"] += 1
            if (slot / "judge.json").is_file():
                counts["judged"] += 1
    return counts
