"""Offline profile selection, guarded inspection and Gemini CLI recordings."""

import json
import os
from types import SimpleNamespace

import pytest

from evalcore import approval, preflight, runner, sandbox, spending
from evalcore.adapters import AdapterRunContext, get_adapter
from evalcore.cli import main
from evalcore.config import normalize_model_specs
from evalcore.profiles import assess, validate_profiles
from evalcore.research import Profile, create, example
from evalcore.sdd import execute_change
from evalcore.studio import Studio

MODEL = "gemini-4-carbon"
GEMINI = Profile(provider="gemini", id=MODEL, effort="default")
IMAGE = "sha256:" + "f" * 64


def test_python_shell_check_fails_closed_offline(monkeypatch):
    def probe(*args):
        assert "--network=none" in args
        assert "readonly" in args[args.index("--mount") + 1]
        assert IMAGE in args
        assert "python python3" in args[-1] and "-c -lc" in args[-1]
        return 1, ""

    monkeypatch.setattr(preflight, "probe", probe)
    with pytest.raises(ValueError, match="Python ortamı"):
        preflight.check_python_shells(IMAGE)


@pytest.mark.parametrize(
    "provider, model, effort",
    [
        ("codex", "claude-opus-4-6", "medium"),
        ("claude", "gpt-5.4", "low"),
        ("gemini", "auto", "default"),
        ("gemini", MODEL, "medium"),
        ("codex", "gpt-5.3-codex", "none"),
        ("claude", "claude-sonnet-4-6", "xhigh"),
        ("claude", "--help", "high"),
        ("codex", "x\n--flag", "high"),
    ],
)
def test_invalid_profiles_never_materialized(tmp_path, provider, model, effort):
    app = Studio(tmp_path)
    plan = example("sdd")
    plan.profiles = [Profile(provider=provider, id=model, effort=effort)]
    with pytest.raises(ValueError):
        app.build(plan.model_dump())
    assert not app.roots


def test_catalog_custom_and_shared_rate_guard():
    assert normalize_model_specs([MODEL, {"id": MODEL}])[0].model_dump() == GEMINI.model_dump()
    assert assess("claude", "claude-sonnet-5-5", "xhigh")["known"]
    assert not assess("codex", "custom-id", "high")["known"]
    plan = example("sdd")
    for p in plan.profiles:
        p.id = "custom-id"
    with pytest.raises(ValueError, match="Fiyat"):
        validate_profiles(plan)


def test_inventory_is_local_scoped_and_deduplicated(tmp_path, monkeypatch, capsys):
    app = Studio(tmp_path)
    assert "gemini" in app.request({"op": "list"})["providers"]
    plan = example("sdd")
    plan.profiles = [plan.profiles[0], plan.profiles[0].model_copy(update={"effort": "high"})]
    key = app.build(plan.model_dump())["id"]
    root = app.roots[key]
    hashes = runner.collect_study_hashes(root)
    calls = []

    def fake(cmd, **opts):
        calls.append(cmd)
        assert opts["timeout"] and opts["capture_output"]
        assert "injected" not in str(cmd)
        out = IMAGE if cmd[1] == "image" else "private-data"
        if cmd[1] == "run":
            assert "--network=none" in cmd and "--pull=never" in cmd
            assert "--read-only" in cmd and IMAGE in cmd
            assert "--mount" not in cmd and "-v" not in cmd and "-e" not in cmd
            out = "1.2.3"
        return SimpleNamespace(returncode=0, stdout=out.encode())

    monkeypatch.setattr(preflight.subprocess, "run", fake)
    result = app.request({"op": "providers", "id": key, "volume": "injected", "image": "injected"})
    assert len(calls) == 3 and "private-data" not in json.dumps(result)
    assert result["providers"] == {
        "claude": {"cli": "present", "version": "1.2.3", "volume": "registered"}
    }
    assert result["access"] == "unverified" and result["jev"] is None
    assert len(result["profiles"]) == 2 and not result["profiles"][0]["missing"]
    assert not (root / "artifacts/spending.sqlite3").exists()
    assert hashes == runner.collect_study_hashes(root)
    monkeypatch.chdir(root)
    with pytest.raises(SystemExit) as exc:
        main(["research-providers"])
    assert exc.value.code == 0 and json.loads(capsys.readouterr().out) == result
    app.job = {"running": True}
    with pytest.raises(ValueError):
        app.request({"op": "providers", "id": key})


def test_inventory_failures_and_price_override(tmp_path, monkeypatch):
    p = example("sdd")
    p.profiles = [GEMINI]
    root = tmp_path / "case"
    create(p, root, tmp_path)
    monkeypatch.setattr(preflight, "probe", lambda *args: (None, ""))
    data = preflight.dashboard(root, p)
    assert data["image"] is None and data["providers"]["gemini"]["volume"] == "unknown"
    assert len(data["profiles"][0]["missing"]) == 4
    assert preflight.volume_status("/path") == "invalid"
    assert preflight.image_id("--help") is None
    cfg = spending.settings(root, p)
    cfg.jev = 0
    cfg.rates[MODEL].input = 0
    spending.install(root, p, cfg, spending.settings(root, p).fingerprint(p))
    monkeypatch.setattr(preflight, "probe", lambda *args: (1, "something private"))
    data = preflight.dashboard(root, p)
    assert data["saved"] and data["jev"] == 0
    assert data["providers"]["gemini"]["volume"] == "not_found"
    assert data["profiles"][0]["missing"] == ["cache_write", "cache_read", "output"]


def test_gemini_command_and_isolation(tmp_path):
    adapter = get_adapter("gemini")
    ctx = AdapterRunContext(
        "x",
        SimpleNamespace(model=MODEL, condition_spec={}),
        tmp_path / "control",
        tmp_path,
        tmp_path,
        "Hello",
        effort="default",
    )
    adapter.prepare_control(ctx, tmp_path)
    wrapper = (ctx.control_dir / "run-wrapper.sh").read_text()
    assert "mktemp -d" in wrapper and "key=$(cat)" in wrapper
    assert "GEMINI_API_KEY" not in adapter.docker_env(ctx)
    assert (ctx.control_dir / "prompt.txt").read_text() == "Hello"
    assert adapter.build_command(ctx)[:5] == [
        "gemini",
        "--model",
        MODEL,
        "--output-format",
        "stream-json",
    ]
    ctx.resume_session_id = "session-1"
    with pytest.raises(ValueError):
        adapter.build_command(ctx)
    ctx.persist_session_dir = tmp_path
    assert adapter.build_command(ctx)[-2:] == ["--resume", "session-1"]
    ctx.injection.extra_hooks = {"Stop": []}
    with pytest.raises(ValueError):
        adapter.build_command(ctx)
    (tmp_path / ".env").touch()
    with pytest.raises(ValueError):
        adapter.prepare_control(ctx, tmp_path)


def session(path, **updates):
    stats = {
        "total_tokens": 15,
        "input_tokens": 10,
        "cached": 4,
        "output_tokens": 5,
        "models": {MODEL: {}},
    }
    events = [
        {"type": "init", "session_id": "session-1", "model": MODEL},
        {"type": "message", "role": "user", "content": "429 invalid API key"},
        {"type": "message", "role": "assistant", "content": "hello"},
        {
            "type": "tool_use",
            "tool_name": "run_shell_command",
            "tool_id": "t",
            "parameters": {"command": "pwd"},
        },
        {"type": "tool_result", "tool_id": "t", "status": "success", "output": "ok"},
        {"type": "result", "status": "success", "stats": {**stats, **updates}},
    ]
    path.write_text("".join(json.dumps(e) + "\n" for e in events))
    return get_adapter("gemini").parse_telemetry(path)


def test_gemini_recording_and_failure_classification(tmp_path):
    path = tmp_path / "session"
    adapter = get_adapter("gemini")
    data = session(path)
    assert not data.is_error and data.actual_models == [MODEL] and data.session_id == "session-1"
    assert data.tokens.input_tokens == 6 and data.tokens.cache_read_input_tokens == 4
    events = adapter.normalize_events(path)
    assert [e.kind for e in events] == [
        "system_init",
        "assistant_turn",
        "text",
        "tool_use",
        "tool_result",
        "result",
    ]
    assert events[3].tool_name == "Bash" and events[4].tool_use_id == "t"
    assert (
        not adapter.detect_auth_failure(path, "")
        and not adapter.detect_quota_rejection(path, "")[0]
    )
    assert adapter.detect_auth_failure(path, "API_KEY_INVALID")
    assert adapter.detect_quota_rejection(path, "RESOURCE_EXHAUSTED")[0]
    assert session(path, models={}).is_error
    assert session(path, models={"other": {}}).is_error
    assert session(path, models={MODEL: {}, "other": {}}).is_error
    path.write_text(path.read_text().splitlines()[0])
    assert adapter.parse_telemetry(path).is_error


@pytest.mark.parametrize(
    "update",
    [{"cached": 11}, {"input_tokens": True}, {"total_tokens": 16}, {"output_tokens": None}],
)
def test_ambiguous_counts_are_not_priced(tmp_path, update):
    assert session(tmp_path / "events", **update).tokens is None


@pytest.mark.skipif(
    not os.getenv("EVALCORE_GEMINI_SMOKE_IMAGE"), reason="Local Gemini CLI image only"
)
def test_real_cli_offline_sdd(tmp_path, monkeypatch):
    """Exercise the installed CLI's fake backend. No network, auth mounts or real API key."""
    image = os.environ["EVALCORE_GEMINI_SMOKE_IMAGE"]
    monkeypatch.delenv("EVALCORE_DOCKER_IMAGE", raising=False)
    monkeypatch.setenv("EVALCORE_GEMINI_IMAGE", image)
    limits = sandbox.container_limits
    monkeypatch.setattr(sandbox, "container_limits", lambda: [*limits(), "--network=none"])
    monkeypatch.setattr(sandbox, "read_credential", lambda *args: b"fixture")
    p = example("sdd")
    p.profiles = [GEMINI]
    p.task_ids = ["dates"]
    root = tmp_path / "case"
    create(p, root, tmp_path)
    approval.smoke(root)
    lock = runner.freeze_study(root, p.pilot)
    assert lock.cli_versions["gemini"]
    row = next(r for r in lock.matrix if r.condition_spec.get("plan_before_code"))
    adapter = get_adapter("gemini")
    command = adapter.build_command

    def recorded(ctx):
        response = {
            "candidates": [
                {"content": {"role": "model", "parts": [{"text": "ok"}]}, "finishReason": "STOP"}
            ],
            "usageMetadata": {
                "promptTokenCount": 10,
                "candidatesTokenCount": 5,
                "totalTokenCount": 15,
            },
        }
        record = {"method": "generateContentStream", "response": [response]}
        (ctx.control_dir / "fixture.jsonl").write_text(json.dumps(record) + "\n")
        return command(ctx) + ["--fake-responses", "/control/fixture.jsonl"]

    monkeypatch.setattr(adapter, "build_command", recorded)
    result = execute_change(root, row, tmp_path / "attempt", None)
    assert not result.result_is_error and result.exit_code == 0, result.stderr_text[-600:]
    first, second, third = result.turns
    assert first.session_id == second.session_id != third.session_id
    assert result.total_tokens.input_tokens == 30 and result.total_tokens.output_tokens == 15
    assert result.actual_models == [MODEL]


def test_exact_pilot_history_only(tmp_path, monkeypatch):
    plan = example("sdd")
    (tmp_path / "artifacts" / plan.pilot / "runs").mkdir(parents=True)
    row = SimpleNamespace(provider="codex", model="m", effort="low")
    samples = [
        SimpleNamespace(row=row, status=status, actual_models=actual)
        for status, actual in [
            ("timeout", ["m"]),
            ("completed", ["m-other"]),
            ("completed", ["m"]),
            ("completed", []),
        ]
    ]
    monkeypatch.setattr(runner, "verified_runs", lambda root, sid: [(None, m) for m in samples])
    assert preflight.pilot_history(tmp_path, plan) == {("codex", "m", "low"): 1}


def test_unparseable_gemini_trace_is_not_success(tmp_path):
    path = tmp_path / "record"
    session(path)
    path.write_text(path.read_text() + "bad record\n")
    assert get_adapter("gemini").parse_telemetry(path).is_error


def test_image_override_is_opt_in_and_applies_to_whole_study(tmp_path, monkeypatch):
    plan = example("sdd")
    create(plan, tmp_path / "original", tmp_path)
    plan.profiles[-1] = GEMINI
    create(plan, tmp_path / "mixed", tmp_path)
    monkeypatch.delenv("EVALCORE_DOCKER_IMAGE", raising=False)
    monkeypatch.setenv("EVALCORE_GEMINI_IMAGE", "local:gemini")
    assert sandbox.resolve_docker_image(tmp_path / "original") == "evalcore-base:latest"
    assert sandbox.resolve_docker_image(tmp_path / "mixed") == "local:gemini"
    monkeypatch.setenv("EVALCORE_DOCKER_IMAGE", "local:global")
    assert sandbox.resolve_docker_image(tmp_path / "mixed") == "local:global"
