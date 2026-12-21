"""Unified CLI (`evalcore`) for agent-eval-core."""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

from evalcore.adapters.registry import get_adapter
from evalcore.config import (
    build_matrix,
    load_experiment_plugin,
    load_skill_registry,
    load_study_spec,
    project_root,
)
from evalcore.grader_utils import verify_task_references
from evalcore.judge import calibrate_task_anchors, ensure_blind_mapping, judge_run_with_jev
from evalcore.reporting import generate_reports
from evalcore.review_ui import generate_blind_review_ui
from evalcore.runner import (
    freeze_study,
    grade_study,
    run_study,
    score_study,
    study_dir,
    study_status,
    trace_study,
)
from evalcore.sandbox import (
    BASE_IMAGE_DEFAULT,
    build_base_image,
    build_sandbox_image,
    resolve_auth_volume,
    resolve_docker_image,
)
from evalcore.scaffold import TEMPLATES, init_experiment
from evalcore.scheduler.notifier import WebhookNotifier
from evalcore.scheduler.provider import (
    ActiveWindowClosedError,
    AuthRequiredError,
    QuotaExhaustedError,
)
from evalcore.schemas import RunManifest
from evalcore.scoring import check_calibration_gate


def cmd_init_experiment(args: argparse.Namespace) -> int:
    target = Path(args.dir) if args.dir else None
    dest = init_experiment(
        args.name,
        target_dir=target,
        template=args.template,
        core_dep=args.core_dep,
    )
    print(f"[CREATED] Experiment skeleton '{args.name}' ({args.template}) at {dest}")
    return 0


def cmd_validate(args: argparse.Namespace) -> int:
    root = project_root()
    spec = load_study_spec(root)
    registry = load_skill_registry(root)
    errors: list[str] = []

    for study_id in spec.get("studies", {}):
        try:
            rows = build_matrix(root, study_id)
            by_cond = Counter(r.condition for r in rows)
            by_prov = Counter(r.provider for r in rows)
            print(
                f"[OK] Study '{study_id}': {len(rows)} planned runs "
                f"(cond={dict(by_cond)}, provider={dict(by_prov)})"
            )
        except Exception as exc:  # noqa: BLE001
            errors.append(f"Study '{study_id}' matrix error: {exc}")

    for sname in registry.get("skills", {}):
        sdir = root / "skills" / sname
        if not (sdir / "SKILL.md").is_file():
            errors.append(f"Missing skills/{sname}/SKILL.md")
        if not (sdir / "probes.yaml").is_file():
            errors.append(f"Missing skills/{sname}/probes.yaml")

    if args.strict_tasks:
        for task in spec.get("tasks", []):
            tid = task["id"]
            tdir = root / "tasks" / tid
            for req in ("task.yaml", "prompt.md", "grader/grade.py"):
                if not (tdir / req).is_file():
                    errors.append(f"Task '{tid}' missing {req}")
            if not (tdir / "starter").is_dir():
                errors.append(f"Task '{tid}' missing starter/ directory")
            if not (tdir / "reference" / "gold").is_dir():
                errors.append(f"Task '{tid}' missing reference/gold/ directory")
            neg_dir = tdir / "reference" / "negative-cases"
            negs = [p for p in neg_dir.iterdir() if p.is_dir()] if neg_dir.is_dir() else []
            if len(negs) < 2:
                errors.append(f"Task '{tid}' requires >= 2 negative cases, found {len(negs)}")
            for ndir in negs:
                if not (ndir / "expected.yaml").is_file():
                    errors.append(f"Task '{tid}' negative case '{ndir.name}' missing expected.yaml")
            anc_dir = tdir / "anchors"
            for req_anc in ("good_1", "good_2", "bad_1", "bad_2"):
                if not (anc_dir / req_anc / "expected.yaml").is_file():
                    errors.append(f"Task '{tid}' missing anchors/{req_anc}/expected.yaml")

    if errors:
        print("\nValidation failed:", file=sys.stderr)
        for err in errors:
            print(f"  - {err}", file=sys.stderr)
        return 1
    print("[OK] All specs, matrix invariants, and task packages validated.")
    return 0


def cmd_plan(args: argparse.Namespace) -> int:
    root = project_root()
    load_experiment_plugin(root)
    rows = build_matrix(root, args.study)
    print(f"Study: {args.study} | Total runs: {len(rows)}")
    print("By condition:", dict(Counter(r.condition for r in rows)))
    print("By provider:", dict(Counter(r.provider for r in rows)))
    print("By task:", dict(Counter(r.task_id for r in rows)))
    print("By model:", dict(Counter(r.model for r in rows)))
    blocks = Counter(r.block for r in rows if r.block)
    if blocks:
        print("By block:", dict(blocks))
    if args.verbose:
        for r in rows:
            blk = f"  block={r.block}" if r.block else ""
            print(
                f"  {r.run_id}  {r.task_id:24s}  cond={r.condition:16s}  "
                f"prov={r.provider:6s}  model={r.model:18s}  mode={r.execution_mode}  rep={r.repeat}{blk}"
            )
    return 0


def cmd_freeze(args: argparse.Namespace) -> int:
    root = project_root()
    lock = freeze_study(root, args.study, allow_missing_image=args.allow_missing_image)
    print(
        f"[FROZEN] Study '{lock.study_id}': {len(lock.matrix)} runs, "
        f"{len(lock.file_hashes)} hashed files, image={lock.docker_image_id or 'unbuilt'}"
    )
    return 0


def cmd_docker_build_base(args: argparse.Namespace) -> int:
    img_id = build_base_image(
        tag=args.tag,
        claude_cli_version=args.claude_version,
        codex_cli_version=args.codex_version,
    )
    print(f"Built base image '{args.tag}': {img_id}")
    return 0


def cmd_docker_login(args: argparse.Namespace) -> int:
    root = project_root()
    adapter = get_adapter(args.provider)
    image = resolve_docker_image(root)
    volume = resolve_auth_volume(root, args.provider, adapter)
    adapter.login_volume(image, volume)
    return 0


def cmd_docker_auth_status(args: argparse.Namespace) -> int:
    root = project_root()
    adapter = get_adapter(args.provider)
    image = resolve_docker_image(root)
    volume = resolve_auth_volume(root, args.provider, adapter)
    ok, info = adapter.check_auth_volume(image, volume)
    print(json.dumps({"provider": args.provider, "volume": volume, "logged_in": ok, **info}, indent=2))
    return 0 if ok else 1


def cmd_run(args: argparse.Namespace) -> int:
    root = project_root()
    notifier = WebhookNotifier(ntfy_url=args.notify_ntfy) if args.notify_ntfy else None
    try:
        st = run_study(
            root,
            args.study,
            auto_wait=args.auto_wait,
            active_window=args.active_window,
            limit=args.limit,
            only_task=args.task,
            only_provider=args.provider,
            only_model=args.model,
            only_block=args.block,
            retry_infra_errors=args.retry_infra_errors,
            notifier=notifier,
        )
        print("Status:", json.dumps(st))
        return 0
    except AuthRequiredError as exc:
        print(f"[AUTH REQUIRED] {exc}", file=sys.stderr)
        return 78
    except QuotaExhaustedError as exc:
        print(f"[QUOTA PAUSE] {exc}", file=sys.stderr)
        return 75
    except ActiveWindowClosedError as exc:
        print(f"[WINDOW PAUSE] {exc}", file=sys.stderr)
        return 76


def cmd_grade(args: argparse.Namespace) -> int:
    root = project_root()
    n = grade_study(root, args.study, force=args.force)
    print(f"[GRADED] {n} runs in '{args.study}'.")
    return 0


def cmd_trace(args: argparse.Namespace) -> int:
    root = project_root()
    n = trace_study(root, args.study)
    print(f"[TRACED] {n} runs in '{args.study}'.")
    return 0


def cmd_judge(args: argparse.Namespace) -> int:
    root = project_root()
    sdir = study_dir(root, args.study)
    runs_dir = sdir / "runs"
    if not runs_dir.is_dir():
        print("No completed runs to judge.")
        return 0

    run_ids = sorted(p.name for p in runs_dir.iterdir() if (p / "manifest.json").is_file())
    mapping = ensure_blind_mapping(sdir, run_ids)
    human_path = sdir / "review" / "human-decisions.json"
    human_decisions = (
        json.loads(human_path.read_text(encoding="utf-8")) if human_path.is_file() else {}
    )

    pending_human = 0
    for rid in run_ids:
        manifest = RunManifest.model_validate_json(
            (runs_dir / rid / "manifest.json").read_text(encoding="utf-8")
        )
        res = judge_run_with_jev(
            root,
            sdir,
            rid,
            manifest.row.task_id,
            mapping[rid],
            dry_run=args.dry_run,
            human_decisions=human_decisions,
        )
        pending_human += sum(1 for x in (*res.items, *res.visual_items) if x.needs_human_review)

    print(f"[JUDGED] {len(run_ids)} runs | Pending blind visual items: {pending_human}")
    return 0


def cmd_review_ui(args: argparse.Namespace) -> int:
    root = project_root()
    out = generate_blind_review_ui(
        study_dir(root, args.study),
        root=root,
        visual_only=not args.include_text,
    )
    print(f"[REVIEW UI] Open in browser: file://{out}")
    return 0


def cmd_report(args: argparse.Namespace) -> int:
    root = project_root()
    outputs = generate_reports(root, args.study)
    for k, v in outputs.items():
        print(f"  {k}: {v}")
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    root = project_root()
    print(json.dumps(study_status(root, args.study), indent=2))
    return 0


def cmd_check_calibration(args: argparse.Namespace) -> int:
    root = project_root()
    spec = load_study_spec(root)
    cards = score_study(root, args.study)
    report = check_calibration_gate(cards, spec.get("calibration_gate"))
    print(json.dumps(report, indent=2))
    return 0 if report["ok"] else 1


def cmd_verify_tasks(args: argparse.Namespace) -> int:
    root = project_root()
    task_ids = [args.task] if args.task else None
    all_ok, records = verify_task_references(root, task_ids)
    for rec in records:
        tag = "PASS" if rec["ok"] else "FAIL"
        print(
            f"[{tag}] {rec['task_id']:24s} | {rec['case']:26s} | "
            f"score={rec['score']} | gates={rec['gates']}"
        )
        for err in rec["errors"]:
            print(f"       -> {err}", file=sys.stderr)
    return 0 if all_ok else 1


def cmd_calibrate_anchors(args: argparse.Namespace) -> int:
    root = project_root()
    task_ids = [args.task] if args.task else None
    all_ok, records = calibrate_task_anchors(
        root, task_ids, dry_run=args.dry_run, force=args.force
    )
    for rec in records:
        tag = "OK" if rec["ok"] else "FAIL"
        probs = ", ".join(
            f"{it['id']}={it.get('min_prob', it.get('status'))}" for it in rec["items"]
        )
        print(f"[{tag}] {rec['task_id']:24s} | {rec['anchor']:8s} | {probs}")
        for err in rec["errors"]:
            print(f"       -> {err}", file=sys.stderr)
    return 0 if all_ok else 1


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="evalcore",
        description="agent-eval-core: reproducible benchmark harness for AI agent research",
    )
    sub = p.add_subparsers(dest="command", required=True)

    ie = sub.add_parser("init-experiment", help="Scaffold a new weekly research repository")
    ie.add_argument("name", help="Experiment name / folder name")
    ie.add_argument("--dir", type=str, default=None, help="Target directory path")
    ie.add_argument(
        "--template",
        choices=sorted(TEMPLATES),
        default="generic",
        help="Experiment condition template",
    )
    ie.add_argument("--core-dep", type=str, default=None, help="Override agent-eval-core PEP 508 dep")
    ie.set_defaults(func=cmd_init_experiment)

    v = sub.add_parser("validate", help="Validate specs, matrix invariants & task packages")
    v.add_argument("--strict-tasks", action="store_true")
    v.set_defaults(func=cmd_validate)

    pl = sub.add_parser("plan", help="Inspect deterministic study matrix")
    pl.add_argument("--study", default="main-v1")
    pl.add_argument("--verbose", action="store_true")
    pl.set_defaults(func=cmd_plan)

    fr = sub.add_parser("freeze", help="Hash-lock study inputs & write freeze.lock.json")
    fr.add_argument("--study", required=True)
    fr.add_argument("--allow-missing-image", action="store_true")
    fr.set_defaults(func=cmd_freeze)

    dbb = sub.add_parser("docker-build-base", help="Build lean Layer-1 evalcore-base image")
    dbb.add_argument("--tag", default=BASE_IMAGE_DEFAULT)
    dbb.add_argument("--claude-version", default=None)
    dbb.add_argument("--codex-version", default=None)
    dbb.set_defaults(func=cmd_docker_build_base)

    db = sub.add_parser("docker-build", help="Build experiment Layer-2 Docker image")
    db.add_argument("--tag", default=None)
    db.set_defaults(func=lambda a: (print("Built:", build_sandbox_image(project_root(), tag=a.tag)), 0)[1])

    dl = sub.add_parser("docker-login", help="Sign in isolated provider Docker auth volume")
    dl.add_argument("--provider", default="claude")
    dl.set_defaults(func=cmd_docker_login)

    das = sub.add_parser("docker-auth-status", help="Check isolated provider Docker auth volume")
    das.add_argument("--provider", default="claude")
    das.set_defaults(func=cmd_docker_auth_status)

    rn = sub.add_parser("run", help="Run frozen matrix with ProviderScheduler")
    rn.add_argument("--study", required=True)
    rn.add_argument("--auto-wait", action="store_true")
    rn.add_argument("--active-window", type=str, default=None, help="HH:MM-HH:MM local time")
    rn.add_argument("--resume", action="store_true", help="Resume from existing manifest.json checkpoints")
    rn.add_argument("--retry-infra-errors", action="store_true")
    rn.add_argument("--limit", type=int, default=None)
    rn.add_argument("--task", type=str, default=None)
    rn.add_argument("--provider", type=str, default=None)
    rn.add_argument("--model", type=str, default=None)
    rn.add_argument("--block", type=str, default=None)
    rn.add_argument("--notify-ntfy", type=str, default=None)
    rn.set_defaults(func=cmd_run)

    gr = sub.add_parser("grade", help="Run deterministic independent graders")
    gr.add_argument("--study", required=True)
    gr.add_argument("--force", action="store_true")
    gr.set_defaults(func=cmd_grade)

    tr = sub.add_parser("trace", help="Analyze session traces, error taxonomy & probes")
    tr.add_argument("--study", required=True)
    tr.set_defaults(func=cmd_trace)

    jd = sub.add_parser("judge", help="Run 2-pass atomic blind Jev evaluation & merge human review")
    jd.add_argument("--study", required=True)
    jd.add_argument("--dry-run", action="store_true")
    jd.set_defaults(func=cmd_judge)

    ru = sub.add_parser("review-ui", help="Generate simplified visual-only blind review HTML gallery")
    ru.add_argument("--study", required=True)
    ru.add_argument("--include-text", action="store_true", help="Also include unresolved text items")
    ru.set_defaults(func=cmd_review_ui)

    rp = sub.add_parser("report", help="Generate bilingual RAPOR.md / REPORT.md + HTML + CSV")
    rp.add_argument("--study", required=True)
    rp.set_defaults(func=cmd_report)

    st = sub.add_parser("status", help="Show progress counters for a study")
    st.add_argument("--study", default="main-v1")
    st.set_defaults(func=cmd_status)

    cc = sub.add_parser("check-calibration", help="Check Stage 0 baseline scores against ceiling gate")
    cc.add_argument("--study", required=True)
    cc.set_defaults(func=cmd_check_calibration)

    vt = sub.add_parser("verify-tasks", help="Verify all task graders against gold & negative references")
    vt.add_argument("--task", type=str, default=None)
    vt.set_defaults(func=cmd_verify_tasks)

    ca = sub.add_parser("calibrate-anchors", help="Run 2-pass blind Jev calibration on task anchors")
    ca.add_argument("--task", type=str, default=None)
    ca.add_argument("--dry-run", action="store_true")
    ca.add_argument("--force", action="store_true")
    ca.set_defaults(func=cmd_calibrate_anchors)

    return p


def main(argv: list[str] | None = None) -> None:
    parser = build_parser()
    args = parser.parse_args(argv)
    raise SystemExit(args.func(args))


if __name__ == "__main__":
    main()
