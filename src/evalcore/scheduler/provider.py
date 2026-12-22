"""ProviderScheduler: intra-provider sequential (`workers=1`) + inter-provider parallel."""

from __future__ import annotations

import json
import os
import threading
import time
import uuid
from collections import defaultdict
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from evalcore.adapters.registry import get_adapter
from evalcore.capture import render_transcript_markdown
from evalcore.config import estimate_api_equivalent_cost, load_study_spec
from evalcore.evidence import seal, verify
from evalcore.executors.base import SessionRunResult
from evalcore.executors.modes import get_executor
from evalcore.scheduler.notifier import WebhookNotifier
from evalcore.scheduler.window import ActiveWindow
from evalcore.schemas import MatrixRow, RunManifest, RunStatus, TurnManifest


class QuotaExhaustedError(RuntimeError):
    """Raised when a provider subscription/API quota rejects an attempt."""

    def __init__(
        self, message: str, *, retry_after_seconds: int = 900, provider: str = "claude"
    ) -> None:
        super().__init__(message)
        self.retry_after_seconds = retry_after_seconds
        self.provider = provider


class AuthRequiredError(RuntimeError):
    """Raised when a provider's isolated OAuth/API volume is unsigned or expired."""

    def __init__(self, message: str, *, provider: str = "claude") -> None:
        super().__init__(message)
        self.provider = provider


class ActiveWindowClosedError(RuntimeError):
    """Raised when current wall-clock time is outside `--active-window` and auto-wait is off."""

    def __init__(self, message: str, *, wait_seconds: int) -> None:
        super().__init__(message)
        self.wait_seconds = wait_seconds


def atomic_write_json(path: Path, payload_text: str) -> None:
    """Crash-safe atomic write via temp file + fsync + `os.replace`."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_name(f".{path.name}.tmp.{os.getpid()}.{threading.get_ident()}")
    with tmp_path.open("w", encoding="utf-8") as fh:
        fh.write(payload_text)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp_path, path)


def _models_match_requested(requested: str, observed: list[str]) -> bool:
    """Allow exact model ID or dated snapshot variants matching `requested`."""
    return (not observed) or all(
        m == requested or m.startswith(f"{requested}-") for m in observed
    )


def _classify_run_status(
    row: MatrixRow, res: SessionRunResult
) -> tuple[RunStatus, str | None]:
    if res.timed_out:
        return "timeout", f"Container exceeded timeout ({row.timeout_seconds}s)"
    if res.terminal_subtype == "error_max_turns":
        return "budget_exhausted", f"Reached max_turns ({row.max_turns})"
    if (
        (row.execution_mode != "two_stage" or (row.stage2 or {}).get("sdd"))
        and res.actual_models
        and not _models_match_requested(row.model, res.actual_models)
    ):
        return (
            "infra_error",
            f"Model mismatch: requested {row.model}, observed {res.actual_models}",
        )
    if res.exit_code == 0 and res.terminal_subtype in ("success", None) and not res.result_is_error:
        return "completed", None
    if res.result_is_error:
        return (
            "infra_error",
            f"result_error: {(res.result_message or res.terminal_subtype or 'unknown')[:200]}",
        )
    if res.exit_code != 0:
        return "infra_error", f"exit_code={res.exit_code}, subtype={res.terminal_subtype}"
    return "completed", None


RunExecutorFn = Callable[[Path, MatrixRow, Path], SessionRunResult]


class ProviderScheduler:
    """Runs matrix rows sequentially per provider (`workers=1`) and in parallel across providers."""

    def __init__(
        self,
        *,
        auto_wait: bool = False,
        active_window: ActiveWindow | None = None,
        limit: int | None = None,
        only_task: str | None = None,
        only_provider: str | None = None,
        only_model: str | None = None,
        only_block: str | None = None,
        retry_infra_errors: bool = False,
        notifier: WebhookNotifier | None = None,
        now_fn: Callable[[], datetime] | None = None,
        sleep_fn: Callable[[float], None] | None = None,
        run_fn: RunExecutorFn | None = None,
    ) -> None:
        self.auto_wait = auto_wait
        self.active_window = active_window
        self.limit = limit
        self.only_task = only_task
        self.only_provider = only_provider
        self.only_model = only_model
        self.only_block = only_block
        self.retry_infra_errors = retry_infra_errors
        self.notifier = notifier or WebhookNotifier()
        self.now_fn = now_fn or (lambda: datetime.now().astimezone())
        self.sleep_fn = sleep_fn or time.sleep
        self.run_fn = run_fn

    def _should_skip_slot(self, manifest_path: Path) -> bool:
        if not manifest_path.is_file():
            return False
        existing = RunManifest.model_validate_json(manifest_path.read_text(encoding="utf-8"))
        verify(manifest_path.parent, existing)
        return not (self.retry_infra_errors and existing.status == "infra_error")

    def execute_matrix(
        self,
        root: Path,
        study_id: str,
        matrix: list[MatrixRow],
        *,
        cli_versions: dict[str, str] | None = None,
        claude_cli_version: str | None = None,
    ) -> dict[str, Any]:
        sdir = root / "artifacts" / study_id
        runs_dir = sdir / "runs"
        runs_dir.mkdir(parents=True, exist_ok=True)
        spec = load_study_spec(root)
        study_cfg = spec.get("studies", {}).get(study_id, {})

        pending_by_provider: dict[str, list[MatrixRow]] = defaultdict(list)
        for row in matrix:
            if self.only_task and row.task_id != self.only_task:
                continue
            if self.only_provider and row.provider != self.only_provider:
                continue
            if self.only_model and row.model != self.only_model:
                continue
            if self.only_block and row.block != self.only_block:
                continue
            slot = runs_dir / row.run_id
            if self._should_skip_slot(slot / "manifest.json"):
                continue
            pending_by_provider[row.provider].append(row)

        if not pending_by_provider:
            return {"dispatched": 0, "providers": []}

        counter_lock = threading.Lock()
        dispatched = 0
        stop_requested = threading.Event()

        def _claim_slot() -> bool:
            nonlocal dispatched
            with counter_lock:
                if stop_requested.is_set():
                    return False
                if self.limit is not None and dispatched >= self.limit:
                    return False
                dispatched += 1
                return True

        def _release_unclaimed_slot() -> None:
            nonlocal dispatched
            with counter_lock:
                if dispatched > 0:
                    dispatched -= 1

        def _run_provider_queue(provider: str, rows: list[MatrixRow]) -> list[str]:
            import fcntl

            lock_file = sdir / f".run-{provider}.lock"
            completed_ids: list[str] = []
            adapter = get_adapter(provider)

            with lock_file.open("a", encoding="utf-8") as lfh:
                try:
                    fcntl.flock(lfh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError as exc:
                    raise RuntimeError(
                        f"Another criterialoop worker is already active for {study_id}:{provider}."
                    ) from exc

                try:
                    pause = sdir / f"quota-{provider}.json"
                    for row in rows:
                        if stop_requested.is_set():
                            break
                        if not _claim_slot():
                            break

                        try:
                            if self.auto_wait and pause.is_file():
                                remaining = json.loads(pause.read_text())["until"] - time.time()
                                if remaining > 0:
                                    self.sleep_fn(remaining)
                                pause.unlink()
                            # Respect --active-window before starting each run
                            while self.active_window is not None:
                                now = self.now_fn()
                                if self.active_window.is_active(now):
                                    break
                                wait_s = self.active_window.seconds_until_open(now)
                                if not self.auto_wait:
                                    _release_unclaimed_slot()
                                    stop_requested.set()
                                    raise ActiveWindowClosedError(
                                        f"Outside active window {self.active_window.raw}; "
                                        f"opens in {wait_s}s.",
                                        wait_seconds=wait_s,
                                    )
                                self.notifier.notify(
                                    "window_paused",
                                    f"criterialoop paused ({study_id})",
                                    f"[{provider}] Outside window {self.active_window.raw}; sleeping {wait_s}s.",
                                )
                                self.sleep_fn(wait_s)

                            slot = runs_dir / row.run_id
                            manifest_path = slot / "manifest.json"
                            if self._should_skip_slot(manifest_path):
                                _release_unclaimed_slot()
                                continue

                            while True:
                                attempt_id = (
                                    f"attempt-{datetime.now(UTC).strftime('%Y%m%dT%H%M%SZ')}-{uuid.uuid4().hex}"
                                )
                                attempt_dir = slot / "attempts" / attempt_id
                                attempt_dir.mkdir(parents=True, exist_ok=False)
                                started = datetime.now(UTC)
                                print(
                                    f"[START] {row.run_id} | {provider}/{row.model} | "
                                    f"{row.task_id} | cond={row.condition} | mode={row.execution_mode} | rep={row.repeat}",
                                    flush=True,
                                )

                                if self.run_fn is not None:
                                    res = self.run_fn(root, row, attempt_dir)
                                else:
                                    executor = get_executor(row.execution_mode)
                                    res = executor.execute(root, row, attempt_dir)

                                session_jsonl = res.combined_session_jsonl
                                hook_jsonl = res.combined_hook_jsonl

                                auth_err = adapter.detect_auth_failure(session_jsonl, res.stderr_text)
                                rejected, wait_secs = adapter.detect_quota_rejection(
                                    session_jsonl, res.stderr_text
                                )
                                if rejected and not auth_err:
                                    atomic_write_json(
                                        attempt_dir / "quota_rejected.json",
                                        json.dumps(
                                            {
                                                "provider": provider,
                                                "wait_seconds": wait_secs,
                                                "stderr": res.stderr_text[:500],
                                            },
                                            indent=2,
                                        ),
                                    )
                                    if self.auto_wait:
                                        self.notifier.notify(
                                            "quota_paused",
                                            f"criterialoop quota pause ({provider})",
                                            f"[{row.run_id}] Quota hit; sleeping {wait_secs}s before clean retry.",
                                        )
                                        atomic_write_json(
                                            pause, json.dumps({"until": time.time() + wait_secs})
                                        )
                                        self.sleep_fn(wait_secs)
                                        pause.unlink()
                                        if self.active_window is not None:
                                            now = self.now_fn()
                                            if not self.active_window.is_active(now):
                                                self.sleep_fn(self.active_window.seconds_until_open(now))
                                        continue
                                    _release_unclaimed_slot()
                                    raise QuotaExhaustedError(
                                        f"Quota hit for {provider} on {row.run_id}. Resume with --resume.",
                                        retry_after_seconds=wait_secs,
                                        provider=provider,
                                    )

                                if auth_err:
                                    atomic_write_json(
                                        attempt_dir / "auth_failed.json",
                                        json.dumps(
                                            {
                                                "provider": provider,
                                                "reason": auth_err,
                                                "stderr": res.stderr_text[:500],
                                            },
                                            indent=2,
                                        ),
                                    )
                                    _release_unclaimed_slot()
                                    raise AuthRequiredError(
                                        f"{provider} auth failed on {row.run_id} ({auth_err}). "
                                        f"Run `criterialoop docker-login --provider {provider}` and resume.",
                                        provider=provider,
                                    )

                                status, failure_reason = _classify_run_status(row, res)
                                estimates = [
                                    estimate_api_equivalent_cost(
                                        root, t.model, t.telemetry.tokens, provider=t.provider
                                    )
                                    for t in res.turns
                                ]
                                est_cost = (
                                    sum(estimates)
                                    if estimates and None not in estimates and status == "completed"
                                    else None
                                )
                                cap_root = attempt_dir / "capture"
                                capture_files = (
                                    sorted(
                                        str(p.relative_to(attempt_dir))
                                        for p in cap_root.rglob("*")
                                        if p.is_file()
                                    )
                                    if cap_root.is_dir()
                                    else []
                                )
                                turn_manifests = [
                                    TurnManifest(
                                        turn_index=t.turn_index,
                                        role=t.role,
                                        session_id=t.session_id,
                                        provider=t.provider,
                                        model=t.model,
                                        status="timeout" if t.timed_out else "completed",
                                        exit_code=t.exit_code,
                                        agent_seconds=t.agent_seconds,
                                        tokens=t.telemetry.tokens,
                                        handoff_file=(
                                            str(t.handoff_path.relative_to(attempt_dir))
                                            if t.handoff_path and t.handoff_path.is_file()
                                            else None
                                        ),
                                        capture_relpath=str(t.capture_dir.relative_to(attempt_dir)),
                                    )
                                    for t in res.turns
                                ]
                                session_ids = [
                                    t.session_id for t in res.turns if t.session_id
                                ]

                                manifest = RunManifest(
                                    run_id=row.run_id,
                                    study_id=study_id,
                                    attempt_id=attempt_id,
                                    row=row,
                                    status=status,
                                    started_utc=started,
                                    ended_utc=datetime.now(UTC),
                                    agent_seconds=res.total_agent_seconds,
                                    exit_code=res.exit_code,
                                    terminal_subtype=res.terminal_subtype,
                                    actual_models=res.actual_models,
                                    effort_requested=row.effort
                                    or str(study_cfg.get("effort", "medium")),
                                    docker_image_id=res.docker_image_id,
                                    cli_version=(cli_versions or {}).get(provider)
                                    or (claude_cli_version if provider == "claude" else None),
                                    subscription_billed=provider != "gemini",
                                    claude_cli_version=claude_cli_version,
                                    provider=provider,
                                    execution_mode=row.execution_mode,
                                    session_ids=session_ids,
                                    turns=turn_manifests,
                                    prompt_sha256=res.prompt_sha256,
                                    preload_sha256=res.preload_sha256,
                                    tokens=res.total_tokens,
                                    api_equivalent_cost_usd=est_cost,
                                    failure_reason=failure_reason,
                                    capture_files=capture_files,
                                    injection_metadata=res.injection_record.metadata,
                                )

                                prompt_file = cap_root / "prompt.txt"
                                prompt_text = (
                                    prompt_file.read_text(encoding="utf-8")
                                    if prompt_file.is_file()
                                    else ""
                                )
                                transcript_md = render_transcript_markdown(
                                    manifest,
                                    prompt_text,
                                    session_jsonl,
                                    hook_jsonl if hook_jsonl and hook_jsonl.is_file() else None,
                                )
                                cap_root.mkdir(parents=True, exist_ok=True)
                                (cap_root / "transcript.md").write_text(
                                    transcript_md, encoding="utf-8"
                                )

                                for sub in ("capture", "deliverables", "workspace_final"):
                                    src_sub = attempt_dir / sub
                                    if not src_sub.exists():
                                        src_sub.mkdir(parents=True, exist_ok=True)
                                    target = slot / sub
                                    if target.is_symlink():
                                        target.unlink()
                                    if target.exists():
                                        raise ValueError("Refusing to reuse a non-link attempt directory")
                                    target.symlink_to(src_sub.relative_to(slot))

                                seal(attempt_dir, manifest)
                                verify(slot, manifest)
                                # A retry must never inherit evaluation of an earlier attempt.
                                for name in ("grade", "judge", "scorecard", "trace"):
                                    (slot / f"{name}.json").unlink(missing_ok=True)

                                atomic_write_json(
                                    manifest_path, manifest.model_dump_json(indent=2) + "\n"
                                )
                                completed_ids.append(row.run_id)
                                print(
                                    f"[DONE]  {row.run_id} | status={status} | {res.total_agent_seconds:.1f}s | "
                                    f"turns={len(turn_manifests)}",
                                    flush=True,
                                )
                                break
                        except (QuotaExhaustedError, AuthRequiredError, ActiveWindowClosedError):
                            raise
                        except Exception:
                            _release_unclaimed_slot()
                            raise
                finally:
                    fcntl.flock(lfh.fileno(), fcntl.LOCK_UN)
            return completed_ids

        providers = sorted(pending_by_provider)
        completed_all: list[str] = []
        with ThreadPoolExecutor(max_workers=len(providers)) as pool:
            futs = {
                pool.submit(_run_provider_queue, prov, pending_by_provider[prov]): prov
                for prov in providers
            }
            for fut in as_completed(futs):
                completed_all.extend(fut.result())

        progress = {
            "study_id": study_id,
            "updated_utc": datetime.now(UTC).isoformat(),
            "dispatched_this_call": len(completed_all),
            "providers": providers,
        }
        atomic_write_json(sdir / "progress.json", json.dumps(progress, indent=2) + "\n")
        if completed_all:
            self.notifier.notify(
                "run_completed",
                f"criterialoop finished batch ({study_id})",
                f"Completed {len(completed_all)} run(s) across {', '.join(providers)}.",
                extra=progress,
            )
        return {"dispatched": len(completed_all), "providers": providers, "run_ids": completed_all}
