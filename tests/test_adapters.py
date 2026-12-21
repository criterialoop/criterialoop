"""Tests for ClaudeAdapter & CodexAdapter isolation wrappers, commands, and telemetry."""

from __future__ import annotations

import json
from pathlib import Path

from evalcore.adapters.base import AdapterRunContext
from evalcore.adapters.claude import (
    ClaudeAdapter,
    build_claude_ephemeral_wrapper,
    build_claude_settings,
)
from evalcore.adapters.codex import CodexAdapter, build_codex_ephemeral_wrapper
from evalcore.injectors.base import InjectionRecord
from evalcore.schemas import MatrixRow


def _row(provider: str = "claude", model: str = "claude-sonnet-5-5", condition: str = "A") -> MatrixRow:
    return MatrixRow(
        run_id="RUN-001",
        study_id="s1",
        phase="main",
        task_id="T1",
        condition=condition,
        provider=provider,
        model=model,
        repeat=1,
    )


def test_claude_wrapper_syncs_only_credentials_and_merges_hooks(tmp_path: Path) -> None:
    script = build_claude_ephemeral_wrapper(persist_session=False)
    assert 'EPHEMERAL_CLAUDE_DIR="/tmp/claude-ephemeral-$$"' in script
    assert "sha256sum" in script
    assert "json.load" in script
    assert "chmod 600" in script
    assert 'mv -f "${TMP_CRED}" /claude-auth-sync/.credentials.json' in script
    for forbidden in ("/.claude.json", "/projects", "/sessions", "/backups"):
        assert f"/claude-auth-sync{forbidden}" not in script

    inj = InjectionRecord(
        extra_allowed_tools=["mcp__demo__*"],
        extra_denied_tools=["Skill"],
        extra_hooks={"PreToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "command": "echo hi"}]}]},
        system_prompt_files=["preload-skill.md"],
    )
    ctx = AdapterRunContext(
        run_id="RUN-001",
        row=_row(),
        control_dir=tmp_path / "ctrl",
        workspace_dir=tmp_path / "ws",
        capture_dir=tmp_path / "cap",
        prompt_text="hello",
        injection=inj,
        resume_session_id="sess-xyz",
        persist_session_dir=tmp_path / "pers",
    )
    settings = build_claude_settings(ctx)
    assert "Skill" in settings["permissions"]["deny"]
    assert "mcp__demo__*" in settings["permissions"]["allow"]
    # Capture hook MUST NOT be overwritten by injected hooks!
    assert len(settings["hooks"]["PreToolUse"]) == 2
    assert "capture_hook.py" in settings["hooks"]["PreToolUse"][0]["hooks"][0]["command"]

    cmd = ClaudeAdapter().build_command(ctx)
    assert "--resume" in cmd and "sess-xyz" in cmd
    assert "--no-session-persistence" not in cmd
    assert "--append-system-prompt-file" in cmd


def test_codex_wrapper_commands_telemetry_and_normalization(tmp_path: Path) -> None:
    script = build_codex_ephemeral_wrapper(persist_session=False)
    assert 'EPHEMERAL_CODEX_DIR="/home/runner/.codex-ephemeral-$$"' in script
    assert 'mv -f "${TMP_AUTH}" /codex-auth-sync/auth.json' in script
    assert ".codex-global-state" not in script

    adapter = CodexAdapter()
    inj = InjectionRecord(codex_config_overrides=['mcp_servers.demo.command="python3"'])
    ctx_fresh = AdapterRunContext(
        run_id="RUN-002",
        row=_row(provider="codex", model="gpt-5.3-codex"),
        control_dir=tmp_path / "ctrl",
        workspace_dir=tmp_path / "ws",
        capture_dir=tmp_path / "cap",
        prompt_text="solve",
        effort="high",
        injection=inj,
    )
    cmd_fresh = adapter.build_command(ctx_fresh)
    assert cmd_fresh[:2] == ["codex", "exec"]
    assert "--ephemeral" in cmd_fresh
    assert "--ignore-user-config" in cmd_fresh
    assert 'model_reasoning_effort="high"' in cmd_fresh

    ctx_resume = AdapterRunContext(
        run_id="RUN-002",
        row=_row(provider="codex", model="gpt-5.3-codex"),
        control_dir=tmp_path / "ctrl",
        workspace_dir=tmp_path / "ws",
        capture_dir=tmp_path / "cap",
        prompt_text="continue",
        persist_session_dir=tmp_path / "pers",
        resume_session_id="th-123",
    )
    cmd_resume = adapter.build_command(ctx_resume)
    assert cmd_resume[:4] == ["codex", "exec", "resume", "th-123"]
    assert "--ephemeral" not in cmd_resume

    sess = tmp_path / "codex.jsonl"
    events = [
        {"type": "thread.started", "thread_id": "th-123"},
        {"type": "turn.started"},
        {"type": "item.completed", "item": {"id": "i1", "type": "reasoning", "text": "Checking files"}},
        {"type": "item.completed", "item": {"id": "i2", "type": "command_execution", "command": "cat README.md", "aggregated_output": "hi", "exit_code": 0, "status": "completed"}},
        {"type": "item.completed", "item": {"id": "i3", "type": "file_change", "changes": [{"path": "app.py", "kind": "update"}], "status": "completed"}},
        {"type": "item.completed", "item": {"id": "i4", "type": "mcp_tool_call", "server": "db", "tool": "query", "arguments": {"sql": "SELECT 1"}, "result": {"ok": True}, "status": "completed"}},
        {"type": "turn.completed", "usage": {"input_tokens": 100, "cached_input_tokens": 40, "output_tokens": 25}},
    ]
    sess.write_text("\n".join(json.dumps(e) for e in events) + "\n", encoding="utf-8")

    tel = adapter.parse_telemetry(sess)
    assert tel.session_id == "th-123"
    assert tel.terminal_subtype == "success"
    assert tel.tokens is not None
    assert tel.tokens.input_tokens == 100
    assert tel.tokens.cache_read_input_tokens == 40
    assert tel.tokens.output_tokens == 25

    norm = adapter.normalize_events(sess)
    tool_names = [e.tool_name for e in norm if e.kind == "tool_use"]
    assert tool_names == ["Bash", "Edit", "mcp__db__query"]

    assert adapter.detect_quota_rejection(sess, "HTTP 429 rate limit resets in 2 minutes")[0] is True
    assert adapter.detect_auth_failure(sess, "401 unauthorized")[0] is not None
