"""Full-fidelity multi-provider session capture and human-readable transcript generator."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from evalcore.adapters.registry import get_adapter
from evalcore.schemas import RunManifest, TokenUsage


def iter_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    events: list[dict[str, Any]] = []
    with path.open("r", encoding="utf-8", errors="replace") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(obj, dict):
                events.append(obj)
    return events


def extract_session_telemetry(
    session_jsonl: Path, *, provider: str = "claude"
) -> tuple[list[str], TokenUsage | None, str | None, float | None]:
    """Return `(actual_models, token_usage, terminal_subtype, provider_cost_usd)`."""
    tel = get_adapter(provider).parse_telemetry(session_jsonl)
    return tel.actual_models, tel.tokens, tel.terminal_subtype, tel.provider_cost_usd


def _clip(text: str, limit: int = 4000) -> str:
    if len(text) <= limit:
        return text
    return f"{text[:limit]}\n... [truncated {len(text) - limit} chars; full data in session.jsonl]"


def render_transcript_markdown(
    manifest: RunManifest,
    prompt_text: str,
    session_jsonl: Path,
    hook_events_jsonl: Path | None = None,
) -> str:
    """Build a complete, readable turn-by-turn transcript from raw capture logs (Claude or Codex)."""
    adapter = get_adapter(manifest.provider)
    norm_events = adapter.normalize_events(session_jsonl)
    hooks = iter_jsonl(hook_events_jsonl) if hook_events_jsonl else []

    lines: list[str] = [
        f"# Run Transcript — `{manifest.run_id}`",
        "",
        "| Field | Value |",
        "|---|---|",
        f"| Study | `{manifest.study_id}` |",
        f"| Task | `{manifest.row.task_id}` (`{manifest.row.archetype}`) |",
        f"| Condition | `{manifest.row.condition}` (target: `{manifest.row.target_mechanism or manifest.row.target_skill or 'n/a'}`) |",
        f"| Provider / Mode | `{manifest.provider}` / `{manifest.execution_mode}` |",
        f"| Model (requested / actual) | `{manifest.row.model}` / `{', '.join(manifest.actual_models) or 'n/a'}` |",
        f"| Repeat | `{manifest.row.repeat}` |",
        f"| Status / Terminal | `{manifest.status}` / `{manifest.terminal_subtype or 'n/a'}` |",
        f"| Agent Seconds | `{manifest.agent_seconds:.2f}s` |"
        if manifest.agent_seconds is not None
        else "| Agent Seconds | `n/a` |",
    ]
    if manifest.tokens:
        t = manifest.tokens
        lines.append(
            f"| Tokens (in / cache_w / cache_r / out) | "
            f"`{t.input_tokens:,} / {t.cache_creation_input_tokens:,} / "
            f"{t.cache_read_input_tokens:,} / {t.output_tokens:,}` |"
        )
    if manifest.api_equivalent_cost_usd is not None:
        lines.append(f"| API-Equivalent Cost | `${manifest.api_equivalent_cost_usd:.4f}` |")

    if len(manifest.turns) > 1:
        lines.extend(
            [
                "",
                "## Execution Turns / Stages",
                "",
                "| # | Role | Provider | Model | Session ID | Status | Seconds |",
                "|---:|---|---|---|---|---|---:|",
            ]
        )
        for tm in manifest.turns:
            lines.append(
                f"| {tm.turn_index} | `{tm.role}` | `{tm.provider}` | `{tm.model}` | "
                f"`{tm.session_id or 'n/a'}` | `{tm.status}` | `{tm.agent_seconds:.2f}s` |"
            )

    lines.extend(
        [
            "",
            "## Initial Prompt",
            "",
            "```markdown",
            prompt_text.strip(),
            "```",
            "",
        ]
    )

    if hooks:
        lines.extend(["## Hook Events (Tool & Mechanism Audit)", ""])
        for idx, h in enumerate(hooks, start=1):
            lines.append(
                f"{idx}. `{h.get('hook_event_name', 'hook')}` · "
                f"tool=`{h.get('tool_name', '-')}` · "
                f"`{json.dumps(h.get('tool_input', {}), ensure_ascii=False)[:240]}`"
            )
        lines.append("")

    lines.extend(["## Conversation & Tool Timeline", ""])

    tool_names_by_id: dict[str, str] = {}
    for ev in norm_events:
        if ev.kind == "system_init":
            lines.extend(
                [
                    "### System Init",
                    f"- Visible skills: `{', '.join(ev.visible_skills) or 'none'}`",
                    f"- Visible tools: `{', '.join(ev.visible_tools) or 'none'}`",
                    "",
                ]
            )
        elif ev.kind == "assistant_turn":
            lines.append(f"### Turn {ev.turn_index or '?'} — Assistant")
            lines.append("")
        elif ev.kind == "thinking":
            thought = ev.content.strip()
            if thought:
                lines.extend(
                    [
                        "<details><summary>Thinking</summary>",
                        "",
                        "```text",
                        _clip(thought, 3000),
                        "```",
                        "</details>",
                        "",
                    ]
                )
        elif ev.kind == "text":
            txt = ev.content.strip()
            if txt:
                lines.extend([txt, ""])
        elif ev.kind == "tool_use":
            tid = ev.tool_use_id or ""
            tname = ev.tool_name or "unknown"
            if tid:
                tool_names_by_id[tid] = tname
            tinput = json.dumps(ev.tool_input, ensure_ascii=False, indent=2)
            lines.extend(
                [
                    f"**Tool Call:** `{tname}` (`{tid}`)",
                    "```json",
                    _clip(tinput, 2500),
                    "```",
                    "",
                ]
            )
        elif ev.kind == "tool_result":
            tid = ev.tool_use_id or ""
            tname = ev.tool_name or tool_names_by_id.get(tid, "tool")
            badge = "ERROR" if ev.is_error else "OK"
            lines.extend(
                [
                    f"**Tool Result [{badge}]:** `{tname}` (`{tid}`)",
                    "```text",
                    _clip(ev.content.strip(), 3500),
                    "```",
                    "",
                ]
            )

    return "\n".join(lines).rstrip() + "\n"
