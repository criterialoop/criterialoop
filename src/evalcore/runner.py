"""Study freeze, multi-provider scheduler orchestration, grading, tracing, and scoring."""

from __future__ import annotations

import importlib.util
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from evalcore.adapters.registry import get_adapter
from evalcore.config import (
    build_matrix,
    load_experiment_plugin,
    load_rubric_spec,
    load_study_spec,
    sha256_file,
)
from evalcore.sandbox import docker_image_id, resolve_auth_volume, resolve_docker_image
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
    return root / "artifacts" / study_id


def collect_study_hashes(root: Path) -> dict[str, str]:
    hashes: dict[str, str] = {}
    exp_py = root / "experiment.py"
    if exp_py.is_file():
        hashes["experiment.py"] = sha256_file(exp_py)
    for rel_dir in ("specs", "skills", "tasks", "docker", "rules", "memory", "hooks", "mcp", "probes"):
        base = root / rel_dir
        if not base.is_dir():
            continue
        for p in sorted(base.rglob("*")):
            if (
                not p.is_file()
                or p.name.startswith(".")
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
        judge_model=str((spec.get("judge") or {}).get("model", "jev-1.14.0")),
        file_hashes=collect_study_hashes(root),
        matrix=rows,
    )

    if lock_path.is_file():
        existing = FreezeLock.model_validate_json(lock_path.read_text(encoding="utf-8"))
        if existing.file_hashes != lock.file_hashes or existing.matrix != lock.matrix:
            raise ValueError(
                f"Frozen study '{study_id}' inputs changed after freeze! "
                "Start a new study version instead of modifying frozen inputs."
            )
        return existing

    lock_path.write_text(lock.model_dump_json(indent=2) + "\n", encoding="utf-8")
    with (sdir / "matrix.jsonl").open("w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(row.model_dump_json() + "\n")
    return lock


def load_or_verify_freeze(root: Path, study_id: str) -> FreezeLock:
    lock_path = study_dir(root, study_id) / "freeze.lock.json"
    if not lock_path.is_file():
        raise FileNotFoundError(
            f"Study '{study_id}' is not frozen yet. Run `evalcore freeze --study {study_id}` first."
        )
    lock = FreezeLock.model_validate_json(lock_path.read_text(encoding="utf-8"))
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
    load_experiment_plugin(root)
    lock = load_or_verify_freeze(root, study_id)
    sdir = study_dir(root, study_id)
    image = resolve_docker_image(root)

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
                    f"Run `evalcore docker-login --provider {prov}` first.",
                    provider=prov,
                )

    window_obj = ActiveWindow.parse(active_window) if active_window else None
    scheduler = ProviderScheduler(
        auto_wait=auto_wait,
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


def _load_grader_module(root: Path, task_id: str) -> Any:
    grader_py = root / "tasks" / task_id / "grader" / "grade.py"
    if not grader_py.is_file():
        raise FileNotFoundError(f"Missing grader script for {task_id}: {grader_py}")
    spec = importlib.util.spec_from_file_location(f"grader_{task_id}", grader_py)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Cannot load grader module: {grader_py}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def grade_study(root: Path, study_id: str, *, force: bool = False) -> int:
    """Run independent deterministic graders for every completed/timed-out run."""
    runs_dir = study_dir(root, study_id) / "runs"
    if not runs_dir.is_dir():
        return 0
    graded_count = 0
    for slot in sorted(runs_dir.iterdir()):
        mpath = slot / "manifest.json"
        gpath = slot / "grade.json"
        if not mpath.is_file() or (gpath.is_file() and not force):
            continue
        manifest = RunManifest.model_validate_json(mpath.read_text(encoding="utf-8"))
        workspace = (slot / "workspace_final").resolve()
        started = time.monotonic()
        try:
            mod = _load_grader_module(root, manifest.row.task_id)
            result: GradeResult = mod.grade(
                run_id=manifest.run_id,
                workspace=workspace,
                deliverables=(slot / "deliverables").resolve(),
                task_dir=root / "tasks" / manifest.row.task_id,
            )
            result.grader_seconds = round(time.monotonic() - started, 3)
        except Exception as exc:  # noqa: BLE001
            result = GradeResult(
                run_id=manifest.run_id,
                task_id=manifest.row.task_id,
                status="grader_error",
                grader_seconds=round(time.monotonic() - started, 3),
                error_detail=f"{type(exc).__name__}: {exc}",
            )
        gpath.write_text(result.model_dump_json(indent=2) + "\n", encoding="utf-8")
        manifest.grader_seconds = result.grader_seconds
        mpath.write_text(manifest.model_dump_json(indent=2) + "\n", encoding="utf-8")
        graded_count += 1
    return graded_count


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
    runs_dir = study_dir(root, study_id) / "runs"
    if not runs_dir.is_dir():
        return 0
    count = 0
    for slot in sorted(runs_dir.iterdir()):
        mpath = slot / "manifest.json"
        if not mpath.is_file():
            continue
        manifest = RunManifest.model_validate_json(mpath.read_text(encoding="utf-8"))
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
        (slot / "trace.json").write_text(summary.model_dump_json(indent=2) + "\n", encoding="utf-8")
        count += 1
    return count


def score_study(root: Path, study_id: str) -> list[ScoreCard]:
    """Compute canonical ScoreCards for every run in the study."""
    rubric = load_rubric_spec(root)
    spec = load_study_spec(root)
    visual_tasks = {t["id"] for t in spec.get("tasks", []) if t.get("visual_review")}
    runs_dir = study_dir(root, study_id) / "runs"
    cards: list[ScoreCard] = []
    if not runs_dir.is_dir():
        return cards

    for slot in sorted(runs_dir.iterdir()):
        mpath = slot / "manifest.json"
        if not mpath.is_file():
            continue
        manifest = RunManifest.model_validate_json(mpath.read_text(encoding="utf-8"))
        grade = (
            GradeResult.model_validate_json((slot / "grade.json").read_text(encoding="utf-8"))
            if (slot / "grade.json").is_file()
            else None
        )
        trace = (
            TraceSummary.model_validate_json((slot / "trace.json").read_text(encoding="utf-8"))
            if (slot / "trace.json").is_file()
            else None
        )
        judge = (
            JudgeResult.model_validate_json((slot / "judge.json").read_text(encoding="utf-8"))
            if (slot / "judge.json").is_file()
            else None
        )
        weights = (
            rubric["product_scoring"]["visual_artifact_weights"]
            if manifest.row.task_id in visual_tasks
            else rubric["product_scoring"]["default_weights"]
        )
        card = compute_scorecard(manifest, grade, trace, judge, rubric, task_weights_override=weights)
        (slot / "scorecard.json").write_text(card.model_dump_json(indent=2) + "\n", encoding="utf-8")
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
    counts = {"planned": planned, "completed": 0, "graded": 0, "traced": 0, "judged": 0}
    if runs_dir.is_dir():
        for slot in runs_dir.iterdir():
            if (slot / "manifest.json").is_file():
                counts["completed"] += 1
            if (slot / "grade.json").is_file():
                counts["graded"] += 1
            if (slot / "trace.json").is_file():
                counts["traced"] += 1
            if (slot / "judge.json").is_file():
                counts["judged"] += 1
    return counts
