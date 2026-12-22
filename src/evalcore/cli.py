"""Unified CLI (`criterialoop`) for criterialoop."""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

import yaml

from evalcore.adapters.registry import get_adapter
from evalcore.anchor_check import require_anchors, review_anchors
from evalcore.approval import DECISIONS, record_report, review, smoke
from evalcore.calibration import Policy, decide, observation
from evalcore.calibration_replay import replay
from evalcore.calibration_report import markdown
from evalcore.config import (
    build_matrix,
    load_experiment_plugin,
    load_skill_registry,
    load_study_spec,
    project_root,
)
from evalcore.evidence import load_result
from evalcore.grader_utils import verify_task_references
from evalcore.judge import calibrate_task_anchors, ensure_blind_mapping, judge_run_with_jev
from evalcore.project_setup import create
from evalcore.reporting import generate_reports
from evalcore.research import wizard
from evalcore.review_ui import generate_blind_review_ui
from evalcore.runner import (
    freeze_study,
    grade_study,
    load_or_verify_freeze,
    run_study,
    score_study,
    study_dir,
    study_status,
    trace_study,
    verified_runs,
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
from evalcore.schemas import GradeResult, RunManifest, TraceSummary


def cmd_reliability(args):
    from evalcore.reliability import final_report, markdown

    try:
        result = final_report(project_root())
        print(
            json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False)
            if args.json
            else markdown(result)
        )
        return 0
    except ImportError:
        print("Install criterialoop[design] for inference.", file=sys.stderr)
        return 2
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, yaml.YAMLError):
        print("Analiz durdu. Doğrulanmış ana deney ve rapor kayıtları gerekli.", file=sys.stderr)
        return 2


def cmd_design(args):
    from evalcore.design import load_design
    from evalcore.design_view import explain, export_page

    try:
        plan, result = load_design(
            project_root(), metric=args.metric, effect=args.effect, target=args.power
        )
        if args.html:
            export_page(args.html, plan, result, args.with_example)
        print(
            json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False)
            if args.json
            else explain(result)
        )
        return 0
    except ImportError:
        print("Install criterialoop[design] for power calculations.", file=sys.stderr)
        return 2
    except (ValueError, KeyError, TypeError, RuntimeError, OSError, yaml.YAMLError) as exc:
        print(
            f"Tasarım hesabı durdu ({type(exc).__name__}). Planı ve kalibrasyon kayıtlarını doğrulayın.",
            file=sys.stderr,
        )
        return 2


def cmd_research(args):
    try:
        if args.command == "research-wizard":
            plan = wizard(args.plan, args.template, not args.batch)
            from evalcore.profiles import validate_profiles

            validate_profiles(plan)
            if args.dest:
                create(plan, args.dest, args.plan.resolve().parent)
            result = plan.costs
        elif args.command == "research-providers":
            from evalcore.approval import plan_for
            from evalcore.preflight import dashboard

            root = project_root()
            result = dashboard(root, plan_for(root))
        elif args.command == "research-smoke":
            result = smoke(project_root())
        else:
            result = review(
                project_root(), args.report, args.task, args.decision, args.reviewer, args.reason
            )
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return 0
    except (ValueError, TypeError, KeyError, RuntimeError, OSError, yaml.YAMLError) as exc:
        print(f"Research blocked. {exc}", file=sys.stderr)
        return 2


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
            grader = "grader/cases.json" if (tdir/"grader/cases.json").is_file() else "grader/grade.py"
            for req in ("task.yaml", "prompt.md", grader):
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
            if "evaluation" in spec and not spec.get("judge"):
                continue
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
        gemini_cli_version=args.gemini_version,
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
    status = {"credential_ready": ok} if args.provider == "gemini" else {"logged_in": ok}
    print(json.dumps({"provider": args.provider, "volume": volume, **status, **info}, indent=2))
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
    spec = load_study_spec(root)
    if "research" in spec and not spec.get("judge"):
        print("Jev kapalı. Hakem değerlendirmesi uygulanmıyor.")
        return 0
    if "evaluation" in spec:
        require_anchors(root)
    sdir = study_dir(root, args.study)
    runs_dir = sdir / "runs"
    if not runs_dir.is_dir():
        print("No completed runs to judge.")
        return 0

    run_ids = sorted(slot.name for slot, _ in verified_runs(root,args.study,complete=True))
    mapping = ensure_blind_mapping(sdir, run_ids)
    human_path = sdir / "review" / "human-decisions.json"
    human_decisions = (
        json.loads(human_path.read_text(encoding="utf-8")) if "evaluation" not in spec and human_path.is_file() else {}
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
    if getattr(args, "functional", False):
        from evalcore.functional import functional_report

        print(json.dumps(functional_report(root, args.study), ensure_ascii=False, indent=2))
        return 0
    try:
        outputs = generate_reports(root, args.study)
    except ModuleNotFoundError as exc:
        if exc.name not in ("scipy", "numpy"):
            raise
        print("Install criterialoop[design] for inference.", file=sys.stderr)
        return 2
    for k, v in outputs.items():
        print(f"  {k}: {v}")
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    root = project_root()
    print(json.dumps(study_status(root, args.study), indent=2))
    return 0


def _live_calibration(args: argparse.Namespace) -> dict:
    root = project_root()
    rows = load_or_verify_freeze(root, args.study).matrix
    if not rows or any(r.phase != "calibration" for r in rows):
        raise ValueError("Expected a calibration study")
    policy = Policy.model_validate(load_study_spec(root).get("calibration_gate", {}))
    cards = {c.run_id: c for c in score_study(root, args.study)}
    records = {}
    checkpoints = set()
    for slot, manifest in verified_runs(root, args.study, complete=True):
        grade = GradeResult.model_validate_json(load_result(slot, "grade", manifest))
        trace = TraceSummary.model_validate_json(load_result(slot, "trace", manifest))
        if manifest.row.condition_spec.get("plan_before_code"):
            checkpoint = grade.solution_performance.get("sdd", {})
            if (
                checkpoint.get("pre_code_checkpoint") is not True
                or len(checkpoint.get("carried_files", [])) != 3
            ):
                checkpoints.add(manifest.row.task_id)
        records[manifest.run_id] = observation(
            manifest.row, cards[manifest.run_id], grade, trace, policy
        )
    references = {}
    if args.verify_references:
        tasks = sorted({r.task_id for r in rows})
        _, checks = verify_task_references(root, tasks)
        for task in tasks:
            subset = [r for r in checks if r["task_id"] == task]
            references[task] = (
                any(r["case"] == "gold" for r in subset)
                and sum(r["case"].startswith("neg:") for r in subset) >= 2
                and all(r["ok"] for r in subset)
            )
    report = decide(rows, records, policy, references=references)
    for item in report["tasks"]:
        if item["task"] in checkpoints:
            item["holds"].append("sdd_checkpoint")
            item["review_required"] = True
            report["ok"] = False
    return report


def cmd_check_calibration(args: argparse.Namespace) -> int:
    try:
        if args.command == "replay-calibration":
            result = replay(
                args.archives,
                Policy.model_validate(yaml.safe_load(args.policy.read_text(encoding="utf-8"))),
            )
            reports = result
        else:
            result = _live_calibration(args)
            if args.verify_references and "research" in load_study_spec(project_root()):
                result["report_id"] = record_report(project_root(), result)
            reports = [result]
        if args.format == "markdown":
            print("\n".join(markdown(r) for r in reports))
        else:
            print(json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False))
        return 0 if all(r["archived"] or r["ok"] for r in reports) else 1
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, yaml.YAMLError) as exc:
        print(
            f"Calibration blocked ({type(exc).__name__}). Check plan, policy and evidence.",
            file=sys.stderr,
        )
        return 2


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


def check_examples(root, spec, *, offline):
    if "evaluation" not in spec or not spec.get("judge"):
        return review_anchors(root)
    sid = spec["research"]["pilot"]
    load_or_verify_freeze(root, sid)
    if offline:
        return review_anchors(root)

    import fcntl

    # Two simultaneous starts must not dispatch the same requests twice.
    with (study_dir(root, sid) / "freeze.lock.json").open() as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        report = review_anchors(root)
        if report["state"] == "pending":
            calibrate_task_anchors(root)
            report = review_anchors(root)
        return report


def cmd_calibrate_anchors(args: argparse.Namespace) -> int:
    root = project_root()
    spec = load_study_spec(root)
    if args.offline or ("evaluation" in spec and spec.get("judge") and not args.dry_run):
        from evalcore.spending import SpendStop

        if args.force or args.task or args.dry_run:
            print("Tüm kayıtları incelemek için --force, --task ve --dry-run seçeneklerini kaldır.",
                  file=sys.stderr)
            return 2
        try:
            report = check_examples(root, spec, offline=args.offline)
        except SpendStop:
            raise
        except (OSError, ValueError, KeyError, TypeError, RuntimeError, yaml.YAMLError):
            # Do not expose credentials, provider error bodies or the private payload.
            print("Teknik hata. Plan kilidini ve kayıtları çevrimdışı incele.", file=sys.stderr)
            report = {"state": "invalid", "items": []}
        print(json.dumps(report, ensure_ascii=False))
        return {"disabled": 0, "passed": 0, "failed": 1}.get(report["state"], 2)
    if "research" in spec and not spec.get("judge"):
        print("Jev kapalı. Hakem kalibrasyonu uygulanmıyor.")
        return 0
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
        prog="criterialoop",
        description="criterialoop: reproducible benchmark harness for AI agent research",
    )
    sub = p.add_subparsers(dest="command", required=True)

    from evalcore.studio import register_studio
    from evalcore.terminal import register as register_terminal

    register_studio(sub)
    register_terminal(sub)
    inference = sub.add_parser(
        "research-reliability", help="Recompute paired main-study reliability"
    )
    inference.add_argument("--json", action="store_true")
    inference.set_defaults(func=cmd_reliability)
    design_cmd = sub.add_parser(
        "research-design",
        help="Plan independent questions and repetitions from verified calibration",
    )
    design_cmd.add_argument("--metric", choices=["success", "seconds"])
    design_cmd.add_argument(
        "--effect", type=float, help="Minimum meaningful difference in seconds or percentage points"
    )
    design_cmd.add_argument("--power", type=float)
    design_cmd.add_argument(
        "--html", type=Path, help="Write a self-contained interactive planning page"
    )
    design_cmd.add_argument(
        "--with-example",
        action="store_true",
        help="Add an explicitly synthetic example to the page",
    )
    design_cmd.add_argument("--json", action="store_true")
    design_cmd.set_defaults(func=cmd_design)
    rw = sub.add_parser("research-wizard", help="Draft or resume a weekly research plan")
    rw.add_argument("--plan", type=Path, required=True)
    rw.add_argument("--dest", type=Path)
    rw.add_argument("--template", choices=["sdd", "verifier"], default="sdd")
    rw.add_argument("--batch", action="store_true")
    providers = sub.add_parser("research-providers", help="Offline provider and price checks")
    providers.set_defaults(func=cmd_research)
    smoke_cmd = sub.add_parser("research-smoke", help="Offline references and blind packaging")
    review_cmd = sub.add_parser(
        "review-calibration", help="Record an attributed decision for one task"
    )
    for name in ("report", "task", "reason", "reviewer"):
        review_cmd.add_argument("--" + name, required=True)
    review_cmd.add_argument("--decision", choices=DECISIONS, required=True)
    for cmd in (rw, smoke_cmd, review_cmd):
        cmd.set_defaults(func=cmd_research)
    ie = sub.add_parser("init-experiment", help="Scaffold a new weekly research repository")
    ie.add_argument("name", help="Experiment name / folder name")
    ie.add_argument("--dir", type=str, default=None, help="Target directory path")
    ie.add_argument(
        "--template",
        choices=sorted(TEMPLATES),
        default="generic",
        help="Experiment condition template",
    )
    ie.add_argument("--core-dep", type=str, default=None, help="Override criterialoop PEP 508 dep")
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
    dbb.add_argument("--gemini-version", default=None)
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

    from evalcore.review_pack import MODES
    from evalcore.review_pack import command as review_pack
    rpkg = sub.add_parser("review-pack", help="Export a separate offline blind review ZIP")
    source = rpkg.add_mutually_exclusive_group(required=True)
    source.add_argument("--study")
    source.add_argument("--catalog", help="Local JSON catalog of prepared evidence")
    rpkg.add_argument("--modes", nargs="+", choices=MODES, required=True)
    rpkg.add_argument("--output", required=True)
    rpkg.add_argument("--render-trusted", action="store_true", help="Open trusted local catalog files with LibreOffice/Poppler")
    rpkg.set_defaults(func=review_pack)

    ru = sub.add_parser("review-ui", help="Generate an offline blind review of qualitative or visual criteria")
    ru.add_argument("--study", required=True)
    ru.add_argument("--include-text", action="store_true", help="Also include unresolved text items")
    ru.set_defaults(func=cmd_review_ui)

    rp = sub.add_parser("report", help="Generate bilingual RAPOR.md / REPORT.md + HTML + CSV")
    rp.add_argument("--study", required=True)
    rp.add_argument("--functional", action="store_true", help="Read only the verified SDD pilot checks and timings, without a quality score")
    rp.set_defaults(func=cmd_report)

    st = sub.add_parser("status", help="Show progress counters for a study")
    st.add_argument("--study", default="main-v1")
    st.set_defaults(func=cmd_status)

    cc = sub.add_parser("check-calibration", help="Diagnose frozen pilot cells and suggest revisions")
    cc.add_argument("--study", required=True)
    cc.add_argument("--verify-references", action="store_true", help="Run trusted gold and negative fixtures")
    replay_cmd = sub.add_parser("replay-calibration", help="Inspect historical pilots without running experiment code")
    replay_cmd.add_argument("archives", type=Path, nargs="+")
    replay_cmd.add_argument("--policy", required=True, type=Path)
    for command in (cc, replay_cmd):
        command.add_argument("--format", choices=["json", "markdown"], default="json")
        command.set_defaults(func=cmd_check_calibration)

    vt = sub.add_parser("verify-tasks", help="Verify all task graders against gold & negative references")
    vt.add_argument("--task", type=str, default=None)
    vt.set_defaults(func=cmd_verify_tasks)

    ca = sub.add_parser("calibrate-anchors", help="Run 2-pass blind Jev calibration on task anchors")
    ca.add_argument("--task", type=str, default=None)
    ca.add_argument("--dry-run", action="store_true")
    ca.add_argument("--force", action="store_true")
    ca.add_argument("--offline", action="store_true", help="Inspect saved responses only, without sending requests")
    ca.set_defaults(func=cmd_calibrate_anchors)

    return p


def main(argv: list[str] | None = None) -> None:
    parser = build_parser()
    args = parser.parse_args(argv)
    from evalcore.spending import SpendStop

    try:
        raise SystemExit(args.func(args))
    except SpendStop as exc:
        print(exc, file=sys.stderr)
        raise SystemExit(78) from exc


if __name__ == "__main__":
    main()
