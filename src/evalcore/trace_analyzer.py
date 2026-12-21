"""Session trace analyzer: 4-class error taxonomy, Bash-write detection & 3-layer probes."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from evalcore.adapters.registry import get_adapter
from evalcore.capture import iter_jsonl
from evalcore.probes.base import ProbeContext
from evalcore.probes.builtin import get_probe_analyzer
from evalcore.schemas import (
    ErrorClass,
    RunManifest,
    ToolErrorEvent,
    TraceSummary,
)
from evalcore.shell_checks import inspect_shell, unwrap

EDIT_TOOLS = frozenset({"Write", "Edit", "MultiEdit", "NotebookEdit"})
READ_TOOLS = frozenset({"Read", "Glob", "Grep", "LS", "Skill"})

INFRA_ERROR_PATTERNS = (
    re.compile(r"\.gitconfig.*operation not permitted", re.IGNORECASE),
    re.compile(r"sandbox.*unavailable|seatbelt|bwrap", re.IGNORECASE),
    re.compile(r"temporary failure in name resolution|econnreset|etimedout", re.IGNORECASE),
    re.compile(r"no space left on device|cannot allocate memory", re.IGNORECASE),
    re.compile(r"permission denied.*(/root|/home|/users)", re.IGNORECASE),
)

EXPECTED_NEGATIVE_CMD_PATTERNS = (
    re.compile(
        r"\b(pytest|unittest|vitest|jest|npm\s+test|pnpm\s+test|node\s+--test)\b",
        re.IGNORECASE,
    ),
    re.compile(r"\b(test\s+-[efdr]|which\s+|command\s+-v)\b", re.IGNORECASE),
)

VERIFY_CMD_PATTERNS = (
    re.compile(
        r"\b(pytest|unittest|vitest|jest|npm\s+(run\s+)?(test|build|lint|typecheck)|"
        r"tsc\b|ruff\b|mypy\b|node\s+(?:render|--test)|pnpm\s+test|ffmpeg|ffprobe|soffice|libreoffice|"
        r"psql\b|EXPLAIN|playwright|curl\s+.*localhost|"
        r"pg_local\.sh\s+test|build_release\.py|recalc\.py|pdftoppm|pdftotext|"
        r"remotion\s+render|python3?\s+build_model\.py)\b",
        re.IGNORECASE,
    ),
)

_HEREDOC_BODY_RE = re.compile(
    r"(<<-?\s*['\"]?([A-Za-z_][A-Za-z0-9_]*)['\"]?[^\n]*\n)(?:.*?\n)\2(?=\s*(?:\n|$))",
    re.DOTALL,
)
_BASH_REDIRECT_RE = re.compile(
    r"(?:^|[;&|\n]\s*)(?:cat|echo|printf)\s+[^|;&\n]*?>>?\s*[\"']?([^\"'\s;|&]+)[\"']?"
)
_BASH_TEE_RE = re.compile(r"\btee\s+(?:-a\s+)?[\"']?([^\"'\s;|&]+)[\"']?")
_BASH_SED_INPLACE_RE = re.compile(
    r"\bsed\s+-i(?:\s+[^\s;|&]+)*\s+[\"']?([^\"'\s;|&]+)[\"']?(?=\s*(?:[;|&]|$))"
)
_PY_OPEN_WRITE_RE = re.compile(r"open\(\s*[\"']([^\"']+)[\"']\s*,\s*[\"'][wa]")
_PY_PATH_WRITE_RE = re.compile(
    r"Path\(\s*[\"']([^\"']+)[\"']\s*\)\.write_(?:text|bytes)\("
)

ASSERTION_FAILURE_PATTERNS = (
    re.compile(
        r"AssertionError|FAILED\s+\(|FAIL\s+|assert\s+.*==|Expected:|expect\(",
        re.IGNORECASE,
    ),
)
SYNTAX_IMPORT_FAILURE_PATTERNS = (
    re.compile(
        r"SyntaxError|ImportError|ModuleNotFoundError|Cannot find module|TS\d{4}",
        re.IGNORECASE,
    ),
)


def _classify_error(
    tool_name: str,
    tool_input: dict[str, Any],
    result_text: str,
    seen_signatures: dict[str, int],
    has_edited_production_code: bool,
) -> tuple[ErrorClass, str]:
    """Classify a tool error into the 4-class AERA-aligned error taxonomy."""
    for pat in INFRA_ERROR_PATTERNS:
        if pat.search(result_text):
            return "infra_sandbox", f"infra:{pat.pattern[:40]}"

    cmd = str(tool_input.get("command") or "")
    if tool_name == "Bash" and any(p.search(cmd) for p in EXPECTED_NEGATIVE_CMD_PATTERNS):
        is_assertion = any(p.search(result_text) for p in ASSERTION_FAILURE_PATTERNS)
        is_syntax = any(p.search(result_text) for p in SYNTAX_IMPORT_FAILURE_PATTERNS)
        if is_assertion and not is_syntax:
            return "expected_negative", "expected_test_assertion_fail"
        if re.search(r"\b(test\s+-[efdr]|which\s+|command\s+-v)\b", cmd):
            return "expected_negative", "expected_probe_check"

    norm_err = re.sub(r"\s+", " ", result_text.strip())[:120].lower()
    target = str(tool_input.get("file_path") or tool_input.get("path") or cmd[:60]).lower()
    signature = f"{tool_name}|{target}|{norm_err[:80]}"
    prior_count = seen_signatures.get(signature, 0)
    seen_signatures[signature] = prior_count + 1

    if prior_count >= 1:
        return "repeated_or_unverified_error", f"repeated({prior_count + 1}x): {norm_err[:100]}"

    _ = has_edited_production_code
    return "recoverable_agent_error", norm_err[:140]


def _is_doc_only_path(path_str: str) -> bool:
    return path_str.strip().lower().endswith(".md")


def _extract_bash_written_paths(cmd: str) -> tuple[list[str], int]:
    """Return `(written_workspace_paths, last_write_char_pos)` for file edits performed via Bash."""
    if not cmd.strip():
        return [], -1

    shell_headers = _HEREDOC_BODY_RE.sub(lambda m: m[1].ljust(len(m[0])), cmd)
    raw_matches: list[tuple[str, int]] = []
    for pat in (_BASH_REDIRECT_RE, _BASH_TEE_RE, _BASH_SED_INPLACE_RE):
        for m in pat.finditer(shell_headers):
            raw_matches.append((m.group(1), m.end()))
    for pat in (_PY_OPEN_WRITE_RE, _PY_PATH_WRITE_RE):
        for m in pat.finditer(cmd):
            raw_matches.append((m.group(1), m.end()))

    paths: list[str] = []
    last_pos = -1
    for p, end_pos in raw_matches:
        cleaned = p.strip().strip("'\"")
        if not cleaned or cleaned.startswith(("/tmp/", "/dev/", "-")):
            continue
        paths.append(cleaned)
        last_pos = max(last_pos, end_pos)
    return paths, last_pos


def _is_test_path(path_str: str) -> bool:
    low = path_str.lower()
    return (
        "test" in low
        or "spec." in low
        or "__tests__" in low
        or low.endswith(("_test.py", ".test.ts", ".test.tsx", ".test.js", ".test.mjs"))
    )


def analyze_trace(
    manifest: RunManifest,
    session_jsonl: Path,
    *,
    patch_path: Path | None = None,
    transcript_path: Path | None = None,
    deliverables_dir: Path | None = None,
    probes_path: Path | None = None,
    hook_events_path: Path | None = None,
) -> TraceSummary:
    """Analyze a single run's session.jsonl (Claude or Codex) into structured process & mechanism metrics."""
    adapter = get_adapter(manifest.provider)
    events = adapter.normalize_events(session_jsonl)
    hook_events = iter_jsonl(hook_events_path) if hook_events_path else []

    tool_uses: dict[str, dict[str, Any]] = {}
    tool_counts: dict[str, int] = {}
    turns = 0
    total_tool_calls = 0

    first_edit_turn: int | None = None
    read_steps_before_first_edit = 0
    edited_files: list[str] = []
    prod_edited = False
    red_test_before_prod_edit = False
    green_test_after_prod_edit = False
    last_edit_seq: float | None = None
    last_code_edit_seq: float | None = None
    last_verify_seq: float | None = None
    last_sample_seq: float | None = None
    masked_errors = 0
    missing_python = 0
    check_counts: dict[str, int] = {}

    error_events: list[ToolErrorEvent] = []
    seen_error_sigs: dict[str, int] = {}
    last_error_seq: int | None = None
    last_error_tool: str | None = None

    seq = 0
    for ev in events:
        if ev.kind == "assistant_turn":
            turns = max(turns + 1, ev.turn_index or 0)
            continue

        if ev.kind == "tool_use":
            seq += 1
            total_tool_calls += 1
            tid = ev.tool_use_id or f"call-{seq}"
            tname = ev.tool_name or "unknown"
            tinput = ev.tool_input or {}
            tool_counts[tname] = tool_counts.get(tname, 0) + 1
            tool_uses[tid] = {"name": tname, "input": tinput, "seq": seq, "turn": turns or 1}

            if tname in EDIT_TOOLS:
                fpath = str(tinput.get("file_path") or tinput.get("path") or "")
                if first_edit_turn is None:
                    first_edit_turn = turns or 1
                if fpath:
                    edited_files.append(fpath)
                    if not _is_test_path(fpath) and not _is_doc_only_path(fpath):
                        prod_edited = True
                        last_code_edit_seq = float(seq)
                last_edit_seq = float(seq)
            elif tname in READ_TOOLS and first_edit_turn is None:
                read_steps_before_first_edit += 1
            elif tname == "Bash":
                cmd = unwrap(str(tinput.get("command") or ""))
                bash_writes, last_write_pos = _extract_bash_written_paths(cmd)
                if bash_writes:
                    if first_edit_turn is None:
                        first_edit_turn = turns or 1
                    for fpath in bash_writes:
                        edited_files.append(fpath)
                        if not _is_test_path(fpath) and not _is_doc_only_path(fpath):
                            prod_edited = True
                            last_code_edit_seq = float(seq)
                    last_edit_seq = float(seq)
                elif first_edit_turn is None and re.search(
                    r"\b(ls|find|cat|head|tail|grep|rg|git\s+status|git\s+log|git\s+ls-files)\b",
                    cmd,
                ):
                    read_steps_before_first_edit += 1

                shell = inspect_shell(cmd, VERIFY_CMD_PATTERNS)
                tool_uses[tid]["shell"] = shell
                tool_uses[tid]["after_write"] = shell.position > last_write_pos

        elif ev.kind == "tool_result":
            seq += 1
            tid = ev.tool_use_id or ""
            call = tool_uses.get(tid, {"name": ev.tool_name or "unknown", "input": {}, "seq": seq})
            tname = call["name"]
            tinput = call["input"]
            is_err = ev.is_error
            text = ev.content

            interpreter_error = False
            if tname == "Bash" and (shell := call.get("shell")):
                interpreter_error = shell.missing_python(text)
                missing_python += int(interpreter_error)
                if not is_err and (interpreter_error or shell.failed_check(text)):
                    is_err = True
                    masked_errors += 1
                # Count completed checks only. Ordering comes from dispatch, not result arrival.
                recorded = ev.raw or {}
                completed = recorded.get("type") != "command_execution" or (
                    recorded.get("exit_code") == 0
                    and recorded.get("status") in (None, "completed")
                )
                passed = completed and shell.status_visible and not is_err and call["after_write"]
                if passed:
                    check_counts[shell.kind] = check_counts.get(shell.kind, 0) + 1
                    when = call["seq"] + 0.5
                    if shell.kind == "sample":
                        last_sample_seq = max(last_sample_seq or 0, when)
                    else:
                        last_verify_seq = max(last_verify_seq or 0, when)
                cmd = str(tinput.get("command") or "")
                if shell.kind == "test" or (
                    shell.kind and any(p.search(cmd) for p in EXPECTED_NEGATIVE_CMD_PATTERNS)
                ):
                    if is_err and not prod_edited:
                        if any(p.search(text) for p in ASSERTION_FAILURE_PATTERNS) and not any(
                            p.search(text) for p in SYNTAX_IMPORT_FAILURE_PATTERNS
                        ):
                            red_test_before_prod_edit = True
                    elif passed and prod_edited:
                        green_test_after_prod_edit = True

            if is_err:
                if interpreter_error:
                    err_class, summary = "infra_sandbox", "infra:python_command_not_found"
                else:
                    err_class, summary = _classify_error(
                        tname, tinput, text, seen_error_sigs, prod_edited
                    )
                chained = (
                    last_error_seq is not None
                    and (seq - last_error_seq) <= 3
                    and last_error_tool == tname
                    and err_class == "recoverable_agent_error"
                )
                error_events.append(
                    ToolErrorEvent(
                        event_index=seq,
                        tool_name=tname,
                        tool_use_id=tid,
                        error_class=err_class,
                        chained_with_previous=chained,
                        summary=summary,
                    )
                )
                last_error_seq = seq
                last_error_tool = tname

    error_counts: dict[ErrorClass, int] = {
        "infra_sandbox": 0,
        "expected_negative": 0,
        "recoverable_agent_error": 0,
        "repeated_or_unverified_error": 0,
    }
    for err in error_events:
        if not err.chained_with_previous:
            error_counts[err.error_class] += 1

    total_edits = len(edited_files)
    unique_edits = len(set(edited_files))
    rework_ratio = round((total_edits - unique_edits) / total_edits, 3) if total_edits > 0 else 0.0
    effective_edit_seq = last_code_edit_seq if last_code_edit_seq is not None else last_edit_seq
    self_verified = (
        effective_edit_seq is not None
        and last_verify_seq is not None
        and last_verify_seq > effective_edit_seq
    )
    tdd_ok = (red_test_before_prod_edit and green_test_after_prod_edit) if prod_edited else None

    patch_text = (
        patch_path.read_text(encoding="utf-8", errors="replace")
        if patch_path and patch_path.is_file()
        else ""
    )
    transcript_text = (
        transcript_path.read_text(encoding="utf-8", errors="replace")
        if transcript_path and transcript_path.is_file()
        else ""
    )

    cspec = manifest.row.condition_spec or {}
    probe_kind = str(
        cspec.get("probe_analyzer")
        or (manifest.injection_metadata or {}).get("injector")
        or cspec.get("injector")
        or "skill"
    )
    if probe_kind == "none":
        probe_kind = "skill"
    analyzer = get_probe_analyzer(probe_kind)

    probe_ctx = ProbeContext(
        manifest=manifest,
        events=events,
        hook_events=hook_events,
        transcript_text=transcript_text,
        patch_text=patch_text,
        deliverables_dir=deliverables_dir or Path("/nonexistent"),
        trace_meta={
            "tdd_red_before_green": tdd_ok,
            "self_verified_after_last_edit": self_verified,
            "read_before_edit": read_steps_before_first_edit >= 2,
        },
        probes_path=probes_path,
    )
    exp_res = analyzer.analyze_exposure(probe_ctx)
    probes = analyzer.evaluate_probes(probe_ctx)
    handoff_files = [t.handoff_file for t in manifest.turns if t.handoff_file]

    return TraceSummary(
        run_id=manifest.run_id,
        provider=manifest.provider,
        total_turns=turns,
        total_tool_calls=total_tool_calls,
        tool_call_counts=tool_counts,
        raw_tool_errors=len(error_events),
        error_events=error_events,
        error_counts_by_class=error_counts,
        read_steps_before_first_edit=read_steps_before_first_edit,
        first_edit_turn=first_edit_turn,
        total_edit_calls=total_edits,
        unique_files_edited=unique_edits,
        rework_churn_ratio=rework_ratio,
        self_verified_after_last_edit=self_verified,
        tdd_red_before_green=tdd_ok,
        mechanism_type=exp_res.mechanism_type,
        mechanism_exposure=exp_res.level,
        skill_exposure=exp_res.level if exp_res.mechanism_type == "skill" else "none",
        invoked_skills=exp_res.targets_triggered if exp_res.mechanism_type == "skill" else [],
        wrong_distractor_skills_invoked=(
            exp_res.wrong_triggered if exp_res.mechanism_type == "skill" else []
        ),
        reference_files_read=(
            exp_res.deep_artifacts if exp_res.mechanism_type == "skill" else []
        ),
        hook_trigger_count=int(exp_res.extra.get("hook_trigger_count", len(hook_events))),
        hook_block_count=int(exp_res.extra.get("hook_block_count", 0)),
        mcp_calls=list(exp_res.extra.get("mcp_calls", [])),
        handoff_files=handoff_files,
        probe_outcomes=probes,
        extra={
            **(exp_res.extra or {}),
            "shell_checks": {
                "successful": check_counts,
                "masked_errors": masked_errors,
                "missing_python": missing_python,
                "sample_after_last_edit": (
                    effective_edit_seq is not None
                    and last_sample_seq is not None
                    and last_sample_seq > effective_edit_seq
                ),
            },
        },
    )
