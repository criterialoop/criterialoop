"""Concrete SessionExecutor implementations for all 4 execution modes."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

from evalcore.config import load_experiment_plugin, load_yaml, render_user_prompt, sha256_text
from evalcore.executors.base import (
    SessionExecutor,
    SessionRunResult,
    StepExecutionOutput,
    StepRunnerFn,
    TurnResult,
    TurnSpec,
)
from evalcore.injectors.base import InjectionContext, InjectionRecord
from evalcore.injectors.registry import build_injector
from evalcore.sandbox import StagedWorkspace, stage_workspace
from evalcore.schemas import ExecutionMode, MatrixRow, TokenUsage


def _load_task_turns(root: Path, row: MatrixRow, injection: InjectionRecord) -> list[dict[str, Any]]:
    task_dir = root / "tasks" / row.task_id
    tyaml = load_yaml(task_dir / "task.yaml")
    turns_cfg = tyaml.get("turns")
    if isinstance(turns_cfg, list) and turns_cfg:
        out: list[dict[str, Any]] = []
        for idx, item in enumerate(turns_cfg, start=1):
            if isinstance(item, str):
                out.append({"index": idx, "role": f"turn_{idx}", "prompt": item})
            elif isinstance(item, dict):
                p_text = str(item.get("prompt") or "")
                if not p_text and item.get("prompt_file"):
                    p_file = task_dir / str(item["prompt_file"])
                    p_text = p_file.read_text(encoding="utf-8")
                out.append({"index": idx, **item, "prompt": p_text})
        if out:
            base = out[0]["prompt"]
            out[0]["prompt"] = render_user_prompt(
                base,
                row.condition,
                row.target_skill,
                prefix=injection.prompt_prefix,
                suffix=injection.prompt_suffix,
            )
            return out

    # Check turns/turn_*.md files
    turns_dir = task_dir / "turns"
    if turns_dir.is_dir():
        turn_files = sorted(p for p in turns_dir.glob("*.md") if p.is_file())
        if turn_files:
            out = []
            for idx, tf in enumerate(turn_files, start=1):
                txt = tf.read_text(encoding="utf-8")
                if idx == 1:
                    txt = render_user_prompt(
                        txt,
                        row.condition,
                        row.target_skill,
                        prefix=injection.prompt_prefix,
                        suffix=injection.prompt_suffix,
                    )
                out.append({"index": idx, "role": tf.stem, "prompt": txt})
            return out

    prompt_file = task_dir / "prompt.md"
    if not prompt_file.is_file():
        raise FileNotFoundError(f"Task '{row.task_id}' missing prompt.md at {prompt_file}")
    base_prompt = prompt_file.read_text(encoding="utf-8")
    rendered = render_user_prompt(
        base_prompt,
        row.condition,
        row.target_skill,
        prefix=injection.prompt_prefix,
        suffix=injection.prompt_suffix,
    )
    return [{"index": 1, "role": "agent", "prompt": rendered}]


def _merge_jsonl_files(sources: list[Path], dest: Path, *, turn_tag: bool = False) -> None:
    if len(sources) == 1 and not turn_tag and sources[0].is_file() and sources[0].resolve() == dest.resolve():
        return
    # Read all source lines into memory first so writing to dest can never truncate an overlapping source
    buffered: list[tuple[int, list[str]]] = []
    for idx, src in enumerate(sources, start=1):
        if not src.is_file():
            continue
        buffered.append((idx, src.read_text(encoding="utf-8", errors="replace").splitlines()))

    dest.parent.mkdir(parents=True, exist_ok=True)
    with dest.open("w", encoding="utf-8") as out_fh:
        for idx, lines in buffered:
            for line in lines:
                line = line.strip()
                if not line:
                    continue
                if turn_tag:
                    try:
                        obj = json.loads(line)
                        if isinstance(obj, dict) and "_evalcore_turn" not in obj:
                            obj["_evalcore_turn"] = idx
                        out_fh.write(json.dumps(obj, ensure_ascii=False) + "\n")
                        continue
                    except json.JSONDecodeError:
                        pass
                out_fh.write(line + "\n")


def _aggregate_session_result(
    *,
    turns: list[TurnResult],
    capture_dir: Path,
    prompt_sha256: str,
    injection: InjectionRecord,
    docker_image_id: str | None,
) -> SessionRunResult:
    session_sources = [t.capture_dir / "session.jsonl" for t in turns]
    combined_session = capture_dir / "session.jsonl"
    _merge_jsonl_files(session_sources, combined_session, turn_tag=(len(turns) > 1))

    hook_sources = [t.capture_dir / "hook-events.jsonl" for t in turns if (t.capture_dir / "hook-events.jsonl").is_file()]
    combined_hooks: Path | None = None
    if hook_sources:
        combined_hooks = capture_dir / "hook-events.jsonl"
        _merge_jsonl_files(hook_sources, combined_hooks, turn_tag=False)

    total_secs = round(sum(t.agent_seconds for t in turns), 3)
    total_tokens: TokenUsage | None = None
    total_cost: float | None = None
    models: list[str] = []
    for t in turns:
        if t.telemetry.tokens is not None:
            total_tokens = (total_tokens or TokenUsage()).add(t.telemetry.tokens)
        if t.telemetry.provider_cost_usd is not None:
            total_cost = round((total_cost or 0.0) + t.telemetry.provider_cost_usd, 6)
        for m in t.telemetry.actual_models:
            if m not in models:
                models.append(m)

    last = turns[-1] if turns else None
    timed_out = any(t.timed_out for t in turns)
    exit_code = next((t.exit_code for t in reversed(turns) if t.exit_code != 0), 0)
    combined_stderr = "\n".join(t.stderr_text for t in turns if t.stderr_text).strip()

    return SessionRunResult(
        turns=turns,
        combined_session_jsonl=combined_session,
        combined_hook_jsonl=combined_hooks,
        total_agent_seconds=total_secs,
        total_tokens=total_tokens if all(t.telemetry.tokens is not None for t in turns) else None,
        total_cost_usd=total_cost,
        docker_image_id=docker_image_id,
        prompt_sha256=prompt_sha256,
        preload_sha256=injection.preload_sha256,
        injection_record=injection,
        stderr_text=combined_stderr,
        timed_out=timed_out,
        exit_code=exit_code,
        actual_models=models,
        terminal_subtype=last.telemetry.terminal_subtype if last else None,
        result_is_error=any(t.telemetry.is_error for t in turns),
        result_message=last.telemetry.result_message if last else None,
    )


def _staged_runner(staged: StagedWorkspace) -> StepRunnerFn:
    def _run(spec: TurnSpec, step_capture: Path) -> StepExecutionOutput:
        out = staged.run_step(
            turn_index=spec.index,
            prompt_text=spec.prompt,
            step_capture_dir=step_capture,
            provider=spec.provider,
            model=spec.model,
            effort=spec.effort,
            max_turns=spec.max_turns,
            timeout_seconds=spec.timeout_seconds,
            persist_session=spec.persist_session,
            resume_session_id=spec.resume_session_id,
            readonly_workspace=spec.readonly_workspace,
            injection_override=spec.injection_override,
        )
        return StepExecutionOutput(
            exit_code=out.exit_code,
            agent_seconds=out.agent_seconds,
            timed_out=out.timed_out,
            docker_image_id=out.docker_image_id,
            prompt_sha256=out.prompt_sha256,
            stderr_text=out.stderr_text,
            session_jsonl=out.session_jsonl,
            hook_jsonl=out.hook_jsonl,
            telemetry=out.telemetry,
        )

    return _run


class SingleTurnExecutor(SessionExecutor):
    mode: ExecutionMode = "single_turn"

    def execute(
        self,
        root: Path,
        row: MatrixRow,
        attempt_dir: Path,
        *,
        step_runner: StepRunnerFn | None = None,
    ) -> SessionRunResult:
        capture_dir = attempt_dir / "capture"
        deliverables_dir = attempt_dir / "deliverables"
        capture_dir.mkdir(parents=True, exist_ok=True)
        deliverables_dir.mkdir(parents=True, exist_ok=True)

        if step_runner is not None:
            injector = build_injector(row.condition_spec)
            ws = attempt_dir / "_mock_ws"
            ctrl = attempt_dir / "_mock_ctrl"
            ws.mkdir(parents=True, exist_ok=True)
            ctrl.mkdir(parents=True, exist_ok=True)
            inj = injector.inject(
                ws, ctrl, InjectionContext(root=root, row=row, condition_spec=row.condition_spec, provider=row.provider)
            )
            turns_cfg = _load_task_turns(root, row, inj)
            prompt_text = turns_cfg[0]["prompt"]
            (capture_dir / "prompt.txt").write_text(prompt_text, encoding="utf-8")
            step_out = step_runner(
                TurnSpec(index=1, role="agent", prompt=prompt_text, provider=row.provider, model=row.model, effort=row.effort),
                capture_dir,
            )
            turn_res = TurnResult(
                turn_index=1,
                role="agent",
                session_id=step_out.telemetry.session_id,
                provider=row.provider,
                model=row.model,
                exit_code=step_out.exit_code,
                timed_out=step_out.timed_out,
                agent_seconds=step_out.agent_seconds,
                telemetry=step_out.telemetry,
                stderr_text=step_out.stderr_text,
                capture_dir=capture_dir,
            )
            return _aggregate_session_result(
                turns=[turn_res],
                capture_dir=capture_dir,
                prompt_sha256=step_out.prompt_sha256,
                injection=inj,
                docker_image_id=step_out.docker_image_id,
            )

        with stage_workspace(root, row, attempt_dir) as staged:
            turns_cfg = _load_task_turns(root, row, staged.injection)
            prompt_text = turns_cfg[0]["prompt"]
            (capture_dir / "prompt.txt").write_text(prompt_text, encoding="utf-8")
            step_out = _staged_runner(staged)(
                TurnSpec(index=1, role="agent", prompt=prompt_text, provider=row.provider, model=row.model, effort=row.effort),
                capture_dir,
            )
            staged.finalize(
                deliverables_dir=deliverables_dir,
                snapshot_dir=attempt_dir / "workspace_final",
                patch_out_path=capture_dir / "workspace.patch",
            )
            turn_res = TurnResult(
                turn_index=1,
                role="agent",
                session_id=step_out.telemetry.session_id,
                provider=row.provider,
                model=row.model,
                exit_code=step_out.exit_code,
                timed_out=step_out.timed_out,
                agent_seconds=step_out.agent_seconds,
                telemetry=step_out.telemetry,
                stderr_text=step_out.stderr_text,
                capture_dir=capture_dir,
            )
            return _aggregate_session_result(
                turns=[turn_res],
                capture_dir=capture_dir,
                prompt_sha256=step_out.prompt_sha256,
                injection=staged.injection,
                docker_image_id=step_out.docker_image_id,
            )


class MultiTurnSameSessionExecutor(SessionExecutor):
    mode: ExecutionMode = "multi_turn_same_session"

    def execute(
        self,
        root: Path,
        row: MatrixRow,
        attempt_dir: Path,
        *,
        step_runner: StepRunnerFn | None = None,
    ) -> SessionRunResult:
        capture_dir = attempt_dir / "capture"
        deliverables_dir = attempt_dir / "deliverables"
        capture_dir.mkdir(parents=True, exist_ok=True)
        deliverables_dir.mkdir(parents=True, exist_ok=True)

        def _run_turns(
            inj: InjectionRecord, runner: StepRunnerFn, workspace_dir: Path | None
        ) -> SessionRunResult:
            _ = workspace_dir
            turns_cfg = _load_task_turns(root, row, inj)
            (capture_dir / "prompt.txt").write_text(
                "\n\n---\n\n".join(t["prompt"] for t in turns_cfg), encoding="utf-8"
            )
            results: list[TurnResult] = []
            session_id: str | None = None
            first_hash = ""
            img_id: str | None = None
            for idx, tcfg in enumerate(turns_cfg, start=1):
                tcap = capture_dir / "turns" / f"turn_{idx:02d}"
                tcap.mkdir(parents=True, exist_ok=True)
                spec = TurnSpec(
                    index=idx,
                    role=str(tcfg.get("role") or f"turn_{idx}"),
                    prompt=str(tcfg["prompt"]),
                    max_turns=tcfg.get("max_turns"),
                    timeout_seconds=tcfg.get("timeout_seconds"),
                    persist_session=True,
                    resume_session_id=session_id if idx > 1 else None,
                    provider=row.provider,
                    model=row.model,
                    effort=row.effort,
                )
                step_out = runner(spec, tcap)
                if idx == 1:
                    first_hash = step_out.prompt_sha256
                    img_id = step_out.docker_image_id
                if step_out.telemetry.session_id:
                    session_id = step_out.telemetry.session_id
                results.append(
                    TurnResult(
                        turn_index=idx,
                        role=spec.role,
                        session_id=session_id,
                        provider=row.provider,
                        model=row.model,
                        exit_code=step_out.exit_code,
                        timed_out=step_out.timed_out,
                        agent_seconds=step_out.agent_seconds,
                        telemetry=step_out.telemetry,
                        stderr_text=step_out.stderr_text,
                        capture_dir=tcap,
                    )
                )
                if step_out.timed_out:
                    break
            return _aggregate_session_result(
                turns=results,
                capture_dir=capture_dir,
                prompt_sha256=first_hash or sha256_text(turns_cfg[0]["prompt"]),
                injection=inj,
                docker_image_id=img_id,
            )

        if step_runner is not None:
            injector = build_injector(row.condition_spec)
            ws = attempt_dir / "_mock_ws"
            ctrl = attempt_dir / "_mock_ctrl"
            ws.mkdir(parents=True, exist_ok=True)
            ctrl.mkdir(parents=True, exist_ok=True)
            inj = injector.inject(
                ws, ctrl, InjectionContext(root=root, row=row, condition_spec=row.condition_spec, provider=row.provider)
            )
            return _run_turns(inj, step_runner, ws)

        with stage_workspace(root, row, attempt_dir) as staged:
            res = _run_turns(staged.injection, _staged_runner(staged), staged.workspace)
            staged.finalize(
                deliverables_dir=deliverables_dir,
                snapshot_dir=attempt_dir / "workspace_final",
                patch_out_path=capture_dir / "workspace.patch",
            )
            return res


class MultiTurnFreshHandoffExecutor(SessionExecutor):
    mode: ExecutionMode = "multi_turn_fresh_handoff"

    def execute(
        self,
        root: Path,
        row: MatrixRow,
        attempt_dir: Path,
        *,
        step_runner: StepRunnerFn | None = None,
    ) -> SessionRunResult:
        capture_dir = attempt_dir / "capture"
        deliverables_dir = attempt_dir / "deliverables"
        capture_dir.mkdir(parents=True, exist_ok=True)
        deliverables_dir.mkdir(parents=True, exist_ok=True)

        cparams = row.condition_spec.get("params") or {}
        handoff_filename = str(cparams.get("handoff_file") or "HANDOFF.md")
        task_yaml = load_yaml(root / "tasks" / row.task_id / "task.yaml")
        raw_breakpoints = cparams.get("handoff_after_turns") or task_yaml.get("handoff_after_turns")
        handoff_after_turns: set[int] | None = (
            {int(x) for x in raw_breakpoints}
            if isinstance(raw_breakpoints, list) and raw_breakpoints
            else None
        )
        custom_write_suffix = str(cparams.get("handoff_prompt_suffix") or "").strip()
        custom_resume_prefix = str(cparams.get("handoff_resume_prefix") or "").strip()

        def _run_turns(
            inj: InjectionRecord,
            runner: StepRunnerFn,
            workspace_dir: Path,
            reset_session_fn: Any = None,
        ) -> SessionRunResult:
            turns_cfg = _load_task_turns(root, row, inj)
            (capture_dir / "prompt.txt").write_text(
                "\n\n---\n\n".join(t["prompt"] for t in turns_cfg), encoding="utf-8"
            )
            results: list[TurnResult] = []
            first_hash = ""
            img_id: str | None = None
            total_turns = len(turns_cfg)
            active_session_id: str | None = None

            for idx, tcfg in enumerate(turns_cfg, start=1):
                tcap = capture_dir / "turns" / f"turn_{idx:02d}"
                tcap.mkdir(parents=True, exist_ok=True)
                prompt = str(tcfg["prompt"]).strip()

                if handoff_after_turns is not None:
                    # Segment-based handoff: resume within a segment, reset ONLY after breakpoint turns.
                    is_post_handoff = (idx - 1) in handoff_after_turns
                    is_handoff_write_turn = idx in handoff_after_turns and idx < total_turns
                    if is_post_handoff:
                        active_session_id = None
                        if reset_session_fn is not None:
                            reset_session_fn()
                        resume_hdr = custom_resume_prefix or (
                            f"A previous independent session left handoff notes at `{handoff_filename}`. "
                            f"Read `{handoff_filename}` first before continuing."
                        )
                        prompt = f"{resume_hdr}\n\n{prompt}"
                    if is_handoff_write_turn:
                        write_tail = custom_write_suffix or (
                            f"Before finishing this turn, write a concise, accurate handoff "
                            f"summary to `/workspace/{handoff_filename}` for the next fresh session."
                        )
                        prompt = f"{prompt}\n\n{write_tail}"
                    persist_session = True
                    resume_id = active_session_id
                else:
                    # Legacy mode: brand-new session on every single turn
                    if idx > 1:
                        resume_hdr = custom_resume_prefix or (
                            f"A previous independent session left handoff notes at `{handoff_filename}`. "
                            f"Read `{handoff_filename}` first before continuing."
                        )
                        prompt = f"{resume_hdr}\n\n{prompt}"
                    if idx < total_turns:
                        write_tail = custom_write_suffix or (
                            f"Before finishing this turn, write a concise, accurate handoff "
                            f"summary to `/workspace/{handoff_filename}` for the next fresh session."
                        )
                        prompt = f"{prompt}\n\n{write_tail}"
                    persist_session = False
                    resume_id = None

                spec = TurnSpec(
                    index=idx,
                    role=str(tcfg.get("role") or f"turn_{idx}"),
                    prompt=prompt + "\n",
                    max_turns=tcfg.get("max_turns"),
                    timeout_seconds=tcfg.get("timeout_seconds"),
                    persist_session=persist_session,
                    resume_session_id=resume_id,
                    provider=row.provider,
                    model=row.model,
                    effort=row.effort,
                )
                step_out = runner(spec, tcap)
                if idx == 1:
                    first_hash = step_out.prompt_sha256
                    img_id = step_out.docker_image_id
                if persist_session and step_out.telemetry.session_id:
                    active_session_id = step_out.telemetry.session_id

                ws_handoff = workspace_dir / handoff_filename
                snap_handoff: Path | None = None
                if ws_handoff.is_file():
                    snap_handoff = tcap / handoff_filename
                    shutil.copyfile(ws_handoff, snap_handoff)
                elif step_out.handoff_path and step_out.handoff_path.is_file():
                    snap_handoff = tcap / handoff_filename
                    shutil.copyfile(step_out.handoff_path, snap_handoff)

                results.append(
                    TurnResult(
                        turn_index=idx,
                        role=spec.role,
                        session_id=step_out.telemetry.session_id,
                        provider=row.provider,
                        model=row.model,
                        exit_code=step_out.exit_code,
                        timed_out=step_out.timed_out,
                        agent_seconds=step_out.agent_seconds,
                        telemetry=step_out.telemetry,
                        stderr_text=step_out.stderr_text,
                        capture_dir=tcap,
                        handoff_path=snap_handoff,
                    )
                )
                if step_out.timed_out:
                    break

            return _aggregate_session_result(
                turns=results,
                capture_dir=capture_dir,
                prompt_sha256=first_hash or sha256_text(turns_cfg[0]["prompt"]),
                injection=inj,
                docker_image_id=img_id,
            )

        if step_runner is not None:
            load_experiment_plugin(root)
            injector = build_injector(row.condition_spec)
            ws = attempt_dir / "_mock_ws"
            ctrl = attempt_dir / "_mock_ctrl"
            ws.mkdir(parents=True, exist_ok=True)
            ctrl.mkdir(parents=True, exist_ok=True)
            inj = injector.inject(
                ws, ctrl, InjectionContext(root=root, row=row, condition_spec=row.condition_spec, provider=row.provider)
            )
            return _run_turns(inj, step_runner, ws)

        with stage_workspace(root, row, attempt_dir) as staged:
            res = _run_turns(
                staged.injection,
                _staged_runner(staged),
                staged.workspace,
                reset_session_fn=staged.reset_ephemeral_session,
            )
            staged.finalize(
                deliverables_dir=deliverables_dir,
                snapshot_dir=attempt_dir / "workspace_final",
                patch_out_path=capture_dir / "workspace.patch",
            )
            return res


class TwoStageExecutor(SessionExecutor):
    mode: ExecutionMode = "two_stage"

    def execute(
        self,
        root: Path,
        row: MatrixRow,
        attempt_dir: Path,
        *,
        step_runner: StepRunnerFn | None = None,
    ) -> SessionRunResult:
        capture_dir = attempt_dir / "capture"
        deliverables_dir = attempt_dir / "deliverables"
        capture_dir.mkdir(parents=True, exist_ok=True)
        deliverables_dir.mkdir(parents=True, exist_ok=True)

        stage2_cfg: dict[str, Any] = dict(row.stage2 or {})
        if stage2_cfg.get("sdd"):
            from evalcore.sdd import execute_change

            return execute_change(root, row, attempt_dir, step_runner)
        task_dir = root / "tasks" / row.task_id
        s2_prompt = str(stage2_cfg.get("prompt") or "")
        if not s2_prompt and stage2_cfg.get("prompt_file"):
            pfile = task_dir / str(stage2_cfg["prompt_file"])
            if pfile.is_file():
                s2_prompt = pfile.read_text(encoding="utf-8")
        if not s2_prompt:
            s2_prompt = (
                "Independently verify and review the workspace changes against the task specification. "
                "Report concrete issues or apply minimal fixes if required.\n"
            )
        s2_readonly = str(stage2_cfg.get("workspace_mode") or "rw") == "ro"
        s2_provider = str(stage2_cfg.get("provider") or row.provider)
        s2_model = str(stage2_cfg.get("model") or row.model)
        s2_effort = str(stage2_cfg.get("effort") or row.effort)
        s2_max_turns = int(stage2_cfg.get("max_turns") or row.max_turns)

        def _run_two(
            inj1: InjectionRecord,
            inj2: InjectionRecord | None,
            runner: StepRunnerFn,
            patch_snapshot_fn: Any,
        ) -> SessionRunResult:
            turns_cfg = _load_task_turns(root, row, inj1)
            p1 = turns_cfg[0]["prompt"]
            (capture_dir / "prompt.txt").write_text(p1, encoding="utf-8")

            s1_cap = capture_dir / "stages" / "stage_01"
            s1_cap.mkdir(parents=True, exist_ok=True)
            out1 = runner(
                TurnSpec(
                    index=1,
                    role="produce",
                    prompt=p1,
                    persist_session=False,
                    provider=row.provider,
                    model=row.model,
                    effort=row.effort,
                ),
                s1_cap,
            )
            if patch_snapshot_fn is not None:
                (s1_cap / "stage1.patch").write_bytes(patch_snapshot_fn())

            s2_cap = capture_dir / "stages" / "stage_02"
            s2_cap.mkdir(parents=True, exist_ok=True)
            out2 = runner(
                TurnSpec(
                    index=2,
                    role=str(stage2_cfg.get("role") or "verify_review"),
                    prompt=s2_prompt,
                    max_turns=s2_max_turns,
                    readonly_workspace=s2_readonly,
                    persist_session=False,
                    provider=s2_provider,
                    model=s2_model,
                    effort=s2_effort,
                    injection_override=inj2,
                ),
                s2_cap,
            )

            t1 = TurnResult(
                turn_index=1,
                role="produce",
                session_id=out1.telemetry.session_id,
                provider=row.provider,
                model=row.model,
                exit_code=out1.exit_code,
                timed_out=out1.timed_out,
                agent_seconds=out1.agent_seconds,
                telemetry=out1.telemetry,
                stderr_text=out1.stderr_text,
                capture_dir=s1_cap,
            )
            t2 = TurnResult(
                turn_index=2,
                role=str(stage2_cfg.get("role") or "verify_review"),
                session_id=out2.telemetry.session_id,
                provider=s2_provider,
                model=s2_model,
                exit_code=out2.exit_code,
                timed_out=out2.timed_out,
                agent_seconds=out2.agent_seconds,
                telemetry=out2.telemetry,
                stderr_text=out2.stderr_text,
                capture_dir=s2_cap,
            )
            return _aggregate_session_result(
                turns=[t1, t2],
                capture_dir=capture_dir,
                prompt_sha256=out1.prompt_sha256,
                injection=inj1,
                docker_image_id=out1.docker_image_id,
            )

        if step_runner is not None:
            injector = build_injector(row.condition_spec)
            ws = attempt_dir / "_mock_ws"
            ctrl = attempt_dir / "_mock_ctrl"
            ws.mkdir(parents=True, exist_ok=True)
            ctrl.mkdir(parents=True, exist_ok=True)
            inj1 = injector.inject(
                ws, ctrl, InjectionContext(root=root, row=row, condition_spec=row.condition_spec, provider=row.provider)
            )
            inj2: InjectionRecord | None = None
            if stage2_cfg.get("condition_spec"):
                s2_spec = dict(stage2_cfg["condition_spec"])
                inj2 = build_injector(s2_spec).inject(
                    ws, ctrl, InjectionContext(root=root, row=row, condition_spec=s2_spec, provider=s2_provider)
                )
            return _run_two(inj1, inj2, step_runner, None)

        with stage_workspace(root, row, attempt_dir) as staged:
            inj2 = None
            if stage2_cfg.get("condition_spec"):
                s2_spec = dict(stage2_cfg["condition_spec"])
                inj2 = build_injector(s2_spec).inject(
                    staged.workspace,
                    staged.control,
                    InjectionContext(root=root, row=row, condition_spec=s2_spec, provider=s2_provider),
                )
            res = _run_two(staged.injection, inj2, _staged_runner(staged), staged.current_patch)
            staged.finalize(
                deliverables_dir=deliverables_dir,
                snapshot_dir=attempt_dir / "workspace_final",
                patch_out_path=capture_dir / "workspace.patch",
            )
            return res


_EXECUTORS: dict[ExecutionMode, SessionExecutor] = {
    "single_turn": SingleTurnExecutor(),
    "multi_turn_same_session": MultiTurnSameSessionExecutor(),
    "multi_turn_fresh_handoff": MultiTurnFreshHandoffExecutor(),
    "two_stage": TwoStageExecutor(),
}


def get_executor(mode: ExecutionMode) -> SessionExecutor:
    if mode not in _EXECUTORS:
        raise KeyError(f"Unknown execution_mode '{mode}'. Available: {sorted(_EXECUTORS)}")
    return _EXECUTORS[mode]
