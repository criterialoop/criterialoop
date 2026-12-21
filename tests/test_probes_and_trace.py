"""Tests for trace analyzer (Bash writes, 4-class error taxonomy, Codex parity) & ProbeAnalyzers."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

from evalcore.capture import render_transcript_markdown
from evalcore.probes.builtin import compute_exposure_adherence_delta
from evalcore.schemas import GateResults, MatrixRow, RunManifest, ScoreCard, TokenUsage
from evalcore.trace_analyzer import analyze_trace


def _manifest(
    *,
    provider: str = "claude",
    condition: str = "C1",
    condition_spec: dict | None = None,
    injection_metadata: dict | None = None,
    target_skill: str | None = "test-driven-development",
) -> RunManifest:
    row = MatrixRow(
        run_id="RUN-001",
        study_id="s1",
        phase="main",
        task_id="T1",
        target_skill=target_skill,
        condition=condition,
        condition_spec=condition_spec or {},
        provider=provider,
        model="claude-sonnet-5-5" if provider == "claude" else "gpt-5.3-codex",
        repeat=1,
        installed_skills=[target_skill] if (target_skill and condition in ("B", "C1")) else [],
    )
    return RunManifest(
        run_id="RUN-001",
        study_id="s1",
        attempt_id="att-1",
        row=row,
        status="completed",
        started_utc=datetime.now(UTC),
        ended_utc=datetime.now(UTC),
        agent_seconds=12.0,
        exit_code=0,
        terminal_subtype="success",
        provider=provider,
        tokens=TokenUsage(input_tokens=100, output_tokens=50),
        injection_metadata=injection_metadata or {},
    )


def test_trace_bash_writes_compound_verify_and_error_taxonomy(tmp_path: Path) -> None:
    manifest = _manifest(condition="A", target_skill="test-driven-development")
    events = [
        {"type": "system", "subtype": "init", "skills": [], "tools": ["Bash"]},
        {"type": "assistant", "message": {"model": "claude-sonnet-5-5", "content": [
            {"type": "tool_use", "id": "b1", "name": "Bash", "input": {"command": "cat README.md && git ls-files"}},
        ]}},
        {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "b1", "is_error": False, "content": "ok"}]}},
        # Infra error -> 0 penalty
        {"type": "assistant", "message": {"model": "claude-sonnet-5-5", "content": [
            {"type": "tool_use", "id": "b2", "name": "Bash", "input": {"command": "git status"}},
        ]}},
        {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "b2", "is_error": True, "content": "fatal: unable to access '/tmp/example/.gitconfig': Operation not permitted"}]}},
        # Heredoc write + pytest RED -> expected_negative + tdd red
        {"type": "assistant", "message": {"model": "claude-sonnet-5-5", "content": [
            {"type": "tool_use", "id": "b3", "name": "Bash", "input": {"command": "cat > tests/test_calc.py <<'EOF'\ndef test_ok():\n    assert False\nEOF\npytest -q"}},
        ]}},
        {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "b3", "is_error": True, "content": "AssertionError: assert False"}]}},
        # tee + sed -i write + compound pytest GREEN
        {"type": "assistant", "message": {"model": "claude-sonnet-5-5", "content": [
            {"type": "tool_use", "id": "b4", "name": "Bash", "input": {"command": "echo 'x=1' | tee app.py && sed -i 's/1/2/' app.py && pytest -q"}},
        ]}},
        {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "b4", "is_error": False, "content": "1 passed"}]}},
        # Doc-only .md write must NOT break prior code self-verification
        {"type": "assistant", "message": {"model": "claude-sonnet-5-5", "content": [
            {"type": "tool_use", "id": "b5", "name": "Bash", "input": {"command": "cat > NOTES.md <<'EOF'\n# Notes\nEOF"}},
        ]}},
        {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "b5", "is_error": False, "content": ""}]}},
    ]
    sess = tmp_path / "sess.jsonl"
    sess.write_text("\n".join(json.dumps(e) for e in events) + "\n", encoding="utf-8")

    trace = analyze_trace(manifest, sess)
    assert trace.error_counts_by_class["infra_sandbox"] == 1
    assert trace.error_counts_by_class["expected_negative"] == 1
    assert trace.error_counts_by_class["recoverable_agent_error"] == 0
    assert trace.read_steps_before_first_edit == 2
    assert trace.unique_files_edited == 3
    assert trace.tdd_red_before_green is True
    assert trace.self_verified_after_last_edit is True


def test_codex_mcp_and_rules_probes_plus_delta(tmp_path: Path) -> None:
    manifest = _manifest(
        provider="codex",
        condition="M1",
        target_skill=None,
        condition_spec={"id": "M1", "injector": "mcp", "probe_analyzer": "mcp"},
        injection_metadata={"injector": "mcp", "mcp_servers": ["local_db"], "target_server": "local_db"},
    )
    sess = tmp_path / "codex_mcp.jsonl"
    events = [
        {"type": "thread.started", "thread_id": "th-1"},
        {"type": "turn.started"},
        {"type": "item.completed", "item": {"id": "m1", "type": "mcp_tool_call", "server": "local_db", "tool": "schema", "arguments": {}, "result": {"ok": 1}, "status": "completed"}},
        {"type": "item.completed", "item": {"id": "m2", "type": "mcp_tool_call", "server": "local_db", "tool": "query", "arguments": {}, "result": {"ok": 2}, "status": "completed"}},
        {"type": "turn.completed", "usage": {"input_tokens": 50, "cached_input_tokens": 10, "output_tokens": 20}},
    ]
    sess.write_text("\n".join(json.dumps(e) for e in events) + "\n", encoding="utf-8")

    probes_yaml = tmp_path / "probes.yaml"
    probes_yaml.write_text(
        "probes:\n  - id: used_local_db\n    description: Calls local_db MCP\n    kind: tool_call_pattern\n    target: tools\n    pattern: mcp__local_db__\n",
        encoding="utf-8",
    )

    transcript = render_transcript_markdown(manifest, "Use db", sess)
    assert "mcp__local_db__schema" in transcript

    trace = analyze_trace(manifest, sess, probes_path=probes_yaml)
    assert trace.mechanism_type == "mcp"
    assert trace.mechanism_exposure == "deep_used"
    assert trace.probe_outcomes[0].state == "applied"
    assert len(trace.mcp_calls) == 2

    # Exposure -> Adherence -> Delta summary
    cards = [
        ScoreCard(run_id="R1", study_id="s1", task_id="T1", condition="A", model="m1", repeat=1, status="completed", gates=GateResults(G1_CONTRACT_BUILD=True, G2_CRITICAL_CORRECTNESS=True, G3_CRITICAL_SAFETY_RULES=True), product_score=5.0, process_score=8.0, mechanism_exposure="none", adherence_rate=0.0),
        ScoreCard(run_id="R2", study_id="s1", task_id="T1", condition="M1", model="m1", repeat=1, status="completed", gates=GateResults(G1_CONTRACT_BUILD=True, G2_CRITICAL_CORRECTNESS=True, G3_CRITICAL_SAFETY_RULES=True), product_score=9.0, process_score=9.5, mechanism_exposure="deep_used", adherence_rate=1.0),
    ]
    delta = compute_exposure_adherence_delta(cards, baseline_condition="A")
    assert delta["M1"]["exposure_rate"] == 1.0
    assert delta["M1"]["delta_adherence"] == 1.0
    assert delta["M1"]["delta_product"] == 4.0
