"""Tests for ProviderScheduler concurrency, ActiveWindow, atomic checkpoints, and WebhookNotifier."""

from __future__ import annotations

import json
import threading
import time
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from evalcore.adapters.base import SessionTelemetry
from evalcore.executors.base import SessionRunResult, TurnResult
from evalcore.scheduler.notifier import WebhookNotifier
from evalcore.scheduler.provider import (
    ActiveWindowClosedError,
    ProviderScheduler,
    QuotaExhaustedError,
    atomic_write_json,
)
from evalcore.scheduler.window import ActiveWindow
from evalcore.schemas import MatrixRow, TokenUsage


def test_active_window_daytime_and_overnight() -> None:
    day = ActiveWindow.parse("09:00-17:00")
    assert day.is_active(datetime(2026, 11, 25, 10, 0)) is True
    assert day.is_active(datetime(2026, 11, 25, 18, 0)) is False
    assert day.seconds_until_open(datetime(2026, 11, 25, 18, 0)) == 15 * 3600

    night = ActiveWindow.parse("23:00-07:30")
    assert night.is_active(datetime(2026, 11, 25, 23, 30)) is True
    assert night.is_active(datetime(2026, 11, 25, 6, 0)) is True
    assert night.is_active(datetime(2026, 11, 25, 12, 0)) is False
    assert night.seconds_until_open(datetime(2026, 11, 25, 12, 0)) == 11 * 3600


def test_scheduler_intra_provider_sequential_and_inter_provider_parallel(tmp_path: Path) -> None:
    (tmp_path / "specs").mkdir()
    (tmp_path / "specs" / "study.yaml").write_text(
        "studies:\n  s1:\n    effort: medium\ntasks: []\n", encoding="utf-8"
    )
    matrix = [
        MatrixRow(run_id="R1", study_id="s1", phase="main", task_id="T1", condition="A", provider="claude", model="claude-sonnet-5-5", repeat=1),
        MatrixRow(run_id="R2", study_id="s1", phase="main", task_id="T1", condition="A", provider="claude", model="claude-sonnet-5-5", repeat=2),
        MatrixRow(run_id="R3", study_id="s1", phase="main", task_id="T1", condition="A", provider="codex", model="gpt-5.3-codex", repeat=1),
        MatrixRow(run_id="R4", study_id="s1", phase="main", task_id="T1", condition="A", provider="codex", model="gpt-5.3-codex", repeat=2),
    ]

    lock = threading.Lock()
    in_flight_by_prov: dict[str, int] = defaultdict(int)
    max_by_prov: dict[str, int] = defaultdict(int)
    total_in_flight = 0
    max_total = 0

    def fake_run(_root: Path, row: MatrixRow, attempt_dir: Path) -> SessionRunResult:
        nonlocal total_in_flight, max_total
        with lock:
            in_flight_by_prov[row.provider] += 1
            max_by_prov[row.provider] = max(max_by_prov[row.provider], in_flight_by_prov[row.provider])
            total_in_flight += 1
            max_total = max(max_total, total_in_flight)

        time.sleep(0.05)

        cap = attempt_dir / "capture"
        cap.mkdir(parents=True, exist_ok=True)
        sess = cap / "session.jsonl"
        if row.provider == "claude":
            sess.write_text(json.dumps({"type": "result", "subtype": "success", "is_error": False}) + "\n", encoding="utf-8")
        else:
            sess.write_text(json.dumps({"type": "turn.completed", "usage": {"input_tokens": 10, "output_tokens": 5}}) + "\n", encoding="utf-8")

        with lock:
            in_flight_by_prov[row.provider] -= 1
            total_in_flight -= 1

        return SessionRunResult(
            turns=[
                TurnResult(
                    turn_index=1,
                    role="agent",
                    session_id="s1",
                    provider=row.provider,
                    model=row.model,
                    exit_code=0,
                    timed_out=False,
                    agent_seconds=0.05,
                    telemetry=SessionTelemetry(
                        actual_models=[row.model],
                        tokens=TokenUsage(input_tokens=10, output_tokens=5),
                        terminal_subtype="success",
                    ),
                    stderr_text="",
                    capture_dir=cap,
                )
            ],
            combined_session_jsonl=sess,
            total_agent_seconds=0.05,
            total_tokens=TokenUsage(input_tokens=10, output_tokens=5),
            prompt_sha256="abc",
            actual_models=[row.model],
            terminal_subtype="success",
            exit_code=0,
        )

    sched = ProviderScheduler(run_fn=fake_run)
    res = sched.execute_matrix(tmp_path, "s1", matrix)
    assert res["dispatched"] == 4
    assert max_by_prov["claude"] == 1
    assert max_by_prov["codex"] == 1
    assert max_total == 2

    # Resume must skip already-checkpointed manifest.json slots
    res2 = sched.execute_matrix(tmp_path, "s1", matrix)
    assert res2["dispatched"] == 0


def test_scheduler_active_window_and_quota_autowait(tmp_path: Path) -> None:
    (tmp_path / "specs").mkdir()
    (tmp_path / "specs" / "study.yaml").write_text("studies:\n  s1:\n    effort: medium\n", encoding="utf-8")
    matrix = [
        MatrixRow(run_id="R1", study_id="s1", phase="main", task_id="T1", condition="A", provider="claude", model="claude-sonnet-5-5", repeat=1),
    ]

    sched_closed = ProviderScheduler(
        active_window=ActiveWindow.parse("23:00-07:00"),
        auto_wait=False,
        now_fn=lambda: datetime(2026, 11, 25, 14, 0),
        run_fn=lambda _r, _row, _a: SessionRunResult(),
    )
    with pytest.raises(ActiveWindowClosedError):
        sched_closed.execute_matrix(tmp_path, "s1", matrix)

    calls = {"n": 0}
    slept: list[float] = []

    def quota_then_ok(_root: Path, row: MatrixRow, attempt_dir: Path) -> SessionRunResult:
        calls["n"] += 1
        cap = attempt_dir / "capture"
        cap.mkdir(parents=True, exist_ok=True)
        sess = cap / "session.jsonl"
        if calls["n"] == 1:
            sess.write_text(
                json.dumps({"type": "rate_limit_event", "rate_limit_info": {"status": "rejected"}}) + "\n",
                encoding="utf-8",
            )
            return SessionRunResult(combined_session_jsonl=sess, stderr_text="rate limit")
        sess.write_text(json.dumps({"type": "result", "subtype": "success"}) + "\n", encoding="utf-8")
        return SessionRunResult(
            turns=[TurnResult(1, "agent", "s", row.provider, row.model, 0, False, 0.1, SessionTelemetry(terminal_subtype="success"), "", cap)],
            combined_session_jsonl=sess,
            terminal_subtype="success",
            exit_code=0,
        )

    sched_wait = ProviderScheduler(
        auto_wait=True,
        sleep_fn=lambda s: slept.append(s),
        run_fn=quota_then_ok,
    )
    out = sched_wait.execute_matrix(tmp_path, "s1", matrix)
    assert out["dispatched"] == 1
    assert slept == [900]


def test_webhook_notifier_and_atomic_write(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    p = tmp_path / "m.json"
    atomic_write_json(p, '{"ok": true}\n')
    assert json.loads(p.read_text(encoding="utf-8")) == {"ok": True}

    posted: list[str] = []

    def fake_urlopen(req, timeout=10, context=None):
        _ = timeout, context
        posted.append(req.full_url)
        cm = MagicMock()
        cm.__enter__.return_value = cm
        cm.__exit__.return_value = False
        return cm

    monkeypatch.setattr("evalcore.scheduler.notifier.urlopen", fake_urlopen)
    notifier = WebhookNotifier(
        ntfy_url="https://ntfy.sh/test-topic",
        telegram_bot_token="123:abc",
        telegram_chat_id="999",
    )
    assert notifier.notify("done", "Title", "Body") is True
    assert "https://ntfy.sh/test-topic" in posted
    assert "https://api.telegram.org/bot123:abc/sendMessage" in posted
    _ = QuotaExhaustedError("hit", retry_after_seconds=60)
