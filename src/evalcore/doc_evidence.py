"""Descriptive SDD indicators from the fresh session only. Never export tool text."""

from pathlib import Path

from evalcore.adapters.registry import get_adapter
from evalcore.shell_checks import unwrap
from evalcore.trace_analyzer import EDIT_TOOLS, _extract_bash_written_paths


def _lines(path):
    return {
        line.strip()
        for line in path.read_text(errors="replace").splitlines()
        if len(line.strip()) >= 24 and "\ufffd" not in line
    }


def document_evidence(capture, provider, names, complete):
    if not names:
        return {}
    initial = capture / "initial/workspace_final"
    log = capture / "stages/change/session.jsonl"
    events = get_adapter(provider).normalize_events(log) if log.is_file() else []
    texts = {name: _lines(initial / name) for name in names}
    # A shared heading, a filename or a code excerpt is insufficient attribution.
    common = set()
    for path in initial.iterdir():
        if path.name not in names and path.is_file() and path.suffix in {".py", ".json"}:
            common.update(_lines(path))
    unique = {n: lines - common for n, lines in texts.items()}
    for name in names:
        for other in names:
            if other != name:
                unique[name] -= texts[other]

    calls = {}
    edits = False
    tool_trace = False
    seen = {}
    uncertain = set()
    for event in events:
        key = event.tool_use_id
        if event.kind == "tool_use":
            tool_trace = True
            tool = event.tool_name
            args = event.tool_input
            cmd = unwrap(str(args.get("command", ""))) if tool == "Bash" else ""
            if tool in EDIT_TOOLS or _extract_bash_written_paths(cmd)[0]:
                edits = True
            if tool == "Read":
                targets = {Path(str(args.get("file_path", ""))).name} & set(names)
            elif tool in {"Bash", "Grep"}:
                source = cmd or str(args.get("path", ""))
                targets = {n for n in names if n in source or "*.md" in source}
            else:
                continue
            if key and targets:
                calls[key] = targets, cmd
            elif targets:
                uncertain.update(targets)
            continue
        if event.kind != "tool_result" or key not in calls:
            continue
        targets, cmd = calls.pop(key)
        raw = event.raw
        if event.is_error or (
            raw.get("type") == "command_execution"
            and (raw.get("exit_code") != 0 or raw.get("status") not in (None, "completed"))
        ):
            uncertain.update(targets)
            continue
        for name in targets:
            if any(line in event.content and line not in cmd for line in unique[name]):
                seen.setdefault(name, not edits)
            else:
                uncertain.add(name)
    for targets, _ in calls.values():
        uncertain.update(targets)
    evidence = {}
    for name in names:
        status = "not_observed"
        if name in seen:
            status = "observed"
        elif not complete or not tool_trace or not unique[name] or name in uncertain:
            status = "insufficient"
        evidence[name] = {
            "content": status,
            "before_first_edit": seen[name] if edits and name in seen else None,
        }
    return evidence
