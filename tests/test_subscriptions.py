"""Offline subscription checks. Synthetic JSON only, no real auth store."""

import json
import time

import pytest

from evalcore import studio
from evalcore.adapters.registry import get_adapter
from evalcore.executors.base import SessionRunResult
from evalcore.scheduler.provider import AuthRequiredError, ProviderScheduler
from evalcore.schemas import MatrixRow
from evalcore.subscriptions import check_subscription


@pytest.mark.parametrize(
    "provider,auth",
    [
        (
            "codex",
            {"auth_mode": "chatgpt", "tokens": {"access_token": "fixture"}, "OPENAI_API_KEY": None},
        ),
        ("claude", {"claudeAiOauth": {"subscriptionType": "pro", "accessToken": "fixture"}}),
    ],
)
def test_login_guard(provider, auth):
    check_subscription(provider, json.dumps(auth).encode())
    field = "OPENAI_API_KEY" if provider == "codex" else "apiKey"
    for bad in [
        b"bad",
        b"{}",
        b"null",
        json.dumps({**auth, field: "fixture"}).encode(),
        json.dumps({field: "fixture"}).encode(),
    ]:
        with pytest.raises(ValueError, match="subscription") as error:
            check_subscription(provider, bad)
        assert "fixture" not in str(error.value)


@pytest.mark.parametrize(
    "provider,event,delay",
    [
        (
            "claude",
            {
                "type": "rate_limit_event",
                "rate_limit_info": {"status": "rejected", "resetsAt": 1800018000},
            },
            18030,
        ),
        (
            "claude",
            {
                "type": "rate_limit_event",
                "rate_limit_info": {"status": "rejected", "resetsAt": 1800500000000},
            },
            500030,
        ),
        (
            "claude",
            {"type": "result", "is_error": True, "result": "weekly limit resets tomorrow"},
            604830,
        ),
        (
            "codex",
            {
                "type": "turn.failed",
                "error": {"type": "usage_limit_reached", "resets_at": 1800500000},
            },
            500030,
        ),
        (
            "codex",
            {
                "type": "error",
                "message": "5 hour usage limit. Try again in 2 days 3 hours 1 minute",
            },
            183690,
        ),
        ("codex", {"type": "error", "message": "usage limit", "resets_in_seconds": 18000}, 18030),
    ],
)
def test_reset_without_six_hour_cutoff(tmp_path, monkeypatch, provider, event, delay):
    monkeypatch.setattr(time, "time", lambda: 1800000000)
    path = tmp_path / "events"
    path.write_text(json.dumps(event))
    assert get_adapter(provider).detect_quota_rejection(path, "") == (True, delay)


def test_ignore_success_and_billing_errors(tmp_path):
    path = tmp_path / "events"
    path.write_text(json.dumps({"type": "result", "result": "weekly quota 429"}))
    for provider in ("codex", "claude"):
        assert get_adapter(provider).detect_quota_rejection(path, "") == (False, 0)
    adapter = get_adapter("codex")
    assert adapter.detect_quota_rejection(path, "429 insufficient_quota") == (False, 0)
    assert adapter.detect_auth_failure(path, "429 insufficient_quota")


def test_wait_survives_interruption_and_auth_failure_stops(tmp_path):
    (tmp_path / "specs").mkdir()
    (tmp_path / "specs/study.yaml").write_text("studies: {s1: {}}")
    row = MatrixRow(
        run_id="R1",
        study_id="s1",
        phase="main",
        task_id="T1",
        condition="A",
        provider="codex",
        model="gpt-6.1-sol",
        repeat=1,
    )
    folder = tmp_path / "artifacts/s1"
    attempts = []

    def run(root, item, dest):
        attempts.append(dest)
        return SessionRunResult(
            combined_session_jsonl=dest / "empty.jsonl",
            stderr_text="weekly usage limit"
            if len(attempts) == 1
            else "401 unauthorized rate limit",
        )

    def interrupt(delay):
        assert delay == 604830
        assert studio.stage_state(folder)["waiting"]["codex"] > time.time()
        raise InterruptedError

    with pytest.raises(InterruptedError):
        ProviderScheduler(auto_wait=True, sleep_fn=interrupt, run_fn=run).execute_matrix(
            tmp_path, "s1", [row]
        )
    delays = []
    with pytest.raises(AuthRequiredError):
        ProviderScheduler(auto_wait=True, sleep_fn=delays.append, run_fn=run).execute_matrix(
            tmp_path, "s1", [row]
        )
    assert len(delays) == 1 and 604820 < delays[0] <= 604830
    assert len(set(attempts)) == 2 and not studio.stage_state(folder)["waiting"]
    assert not list(folder.rglob("manifest.json"))
