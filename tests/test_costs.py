"""Offline pricing, approval, per-dispatch accounting and failure cases."""

import json
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal

import pytest
from pydantic import ValidationError

from evalcore import judge, spending, studio
from evalcore.adapters.base import SessionTelemetry
from evalcore.adapters.registry import get_adapter
from evalcore.config import estimate_api_equivalent_cost
from evalcore.costs import Rates, Scenario, Usage, buckets, forecast, price
from evalcore.reporting import _render_markdown, _summarize_group
from evalcore.research import example
from evalcore.schemas import GateResults, ScoreCard, TokenUsage
from evalcore.spending import SpendStop, balance, charge, install, settings

RATE = Rates(input=1, cache_write=2, cache_read=0.5, output=4)
STEP = Usage(input=1000, cache_write=0, cache_read=0, output=0)


@pytest.fixture
def study(tmp_path):
    app = studio.Studio(tmp_path / "studies")
    p = example("sdd", judge="jev-1.14.0")
    key = app.build(p.model_dump())["id"]
    root = app.roots[key]
    cfg = Scenario(
        rates={x.id: RATE for x in p.profiles}, usage=[STEP, STEP], jev=0.01, cap=1, step_hold=0.5
    )
    return app, key, root, p, cfg


def activate(study, **updates):
    _, _, root, p, cfg = study
    cfg = Scenario.model_validate({**cfg.model_dump(), **updates})
    install(root, p, cfg, settings(root, p).fingerprint(p))
    return root, p


def test_disjoint_cached_tokens(tmp_path):
    tokens = TokenUsage(input_tokens=100, cache_read_input_tokens=40, output_tokens=10)
    assert price(RATE, buckets("codex", tokens)) == Decimal("0.00012")
    assert price(RATE, buckets("claude", tokens)) == Decimal("0.00016")
    assert estimate_api_equivalent_cost(tmp_path, "gpt-5.3-codex", tokens) == pytest.approx(0.00022)
    assert estimate_api_equivalent_cost(tmp_path, "unknown", tokens) is None
    assert price(Rates(input=1, output=2), buckets("claude", tokens)) is None
    assert buckets("codex", TokenUsage(cache_read_input_tokens=1)) is None
    assert price(RATE, Usage(input=0, cache_write=100, cache_read=0, output=0)) == Decimal("0.0002")


@pytest.mark.parametrize("provider", ["codex", "claude"])
def test_partial_telemetry_is_unknown(tmp_path, provider):
    path = tmp_path / "session.jsonl"
    kind = "turn.completed" if provider == "codex" else "result"
    path.write_text(
        "\n".join(
            json.dumps({"type": kind, "usage": u})
            for u in [{"input_tokens": 7, "output_tokens": 1}, {"input_tokens": 5}]
        )
    )
    assert get_adapter(provider).parse_telemetry(path).tokens is None


def test_no_side_effects_and_partial_preview(study):
    app, key, root, _p, cfg = study
    before = studio.collect_study_hashes(root)
    query = {"op": "costs", "id": key}
    first = app.request(query)
    assert first["estimate"]["total"]["mean"] is None
    assert not first["saved"]
    cfg.jev = None
    data = app.request({**query, "scenario": cfg.model_dump()})
    assert not data["estimate"]["total"]["complete"]
    assert data["estimate"]["total"]["mean"] == 0.16
    assert data["estimate"]["with_reserve"] is None
    assert data["actual"]["cap"] is None
    assert studio.collect_study_hashes(root) == before and not (root / "artifacts").exists()
    with pytest.raises(ValueError, match="fiyat"):
        app.request(
            {
                **query,
                "op": "save_costs",
                "confirm": "KAYDET",
                "key": first["key"],
                "scenario": cfg.model_dump(),
            }
        )


def test_step_counts_anchor_passes_and_reserve(study):
    _, _, _, p, cfg = study
    cfg.reserve = 20
    a = forecast(p, cfg, {})
    assert a["total"] == {"complete": True, "low": 1.6, "mean": 1.6, "high": 1.6}
    assert a["with_reserve"] == 2
    assert a["phases"]["anchors"]["requests"] == 16
    assert [r["steps"] for r in a["rows"]] == [2, 3, 2, 3]
    assert sum(r["main"] for r in a["rows"]) == pytest.approx(0.08)


def test_pilot_ranges_by_arm_and_effort(study):
    _, _, _, p, cfg = study
    profile = p.profiles[0]
    key = profile.provider, profile.id, profile.effort, "A"
    observed = [([STEP, STEP], 10), ([STEP, STEP.model_copy(update={"input": 3000})], 30)] * 4
    a = forecast(p, cfg, {key: observed})
    row = a["rows"][0]
    assert row["source"] == "pilot" and row["usage"]["input"] == 3000 and row["seconds"] == 20
    assert row["main"] == 0.024
    assert a["total"]["low"] == 1.6 and a["total"]["high"] == 1.632
    assert all(x["source"] == "manual" for x in a["rows"][1:])
    assert forecast(p, cfg, {key: observed[:-1]})["rows"][0]["source"] == "manual"


@pytest.mark.parametrize("bad", [-1, True, 0.0000001, float("inf"), float("nan")])
def test_invalid_prices(study, bad):
    with pytest.raises(ValidationError):
        Scenario.model_validate({**study[-1].model_dump(), "jev": bad})


def test_confirmation_stale_revision_and_frozen(study):
    app, key, root, p, cfg = study
    saved = settings(root, p).fingerprint(p)
    q = {"op": "save_costs", "id": key, "key": saved, "scenario": cfg.model_dump()}
    with pytest.raises(ValueError):
        app.request(q)
    q["confirm"] = "KAYDET"
    with pytest.raises(ValueError):
        app.request({**q, "key": "old"})
    assert app.request({"op": "costs", "id": key})["actual"]["cap"] is None
    result = app.request(q)
    assert result["actual"]["cap"] == 1
    assert (
        estimate_api_equivalent_cost(root, p.profiles[0].id, TokenUsage(input_tokens=1000)) == 0.001
    )
    with pytest.raises(ValueError):
        app.request(q)
    lock = root / "artifacts" / p.pilot / "freeze.lock.json"
    lock.parent.mkdir()
    lock.write_text("{}")
    with pytest.raises(ValueError, match="Sabitlenen"):
        app.request({**q, "key": result["key"]})


def test_overshoot_stops_next_step_and_other_phase(study):
    root, p = activate(study)
    with charge(root, p.pilot, "agent", p.profiles[0].id, ["a", 1]) as call:
        assert balance(root, p)["held"] == 0.5
        call.agent("claude", SessionTelemetry(tokens=TokenUsage(input_tokens=1100000)), True)
    assert balance(root, p)["remaining"] == -0.1
    for phase in (p.pilot, p.main, None):
        with pytest.raises(SpendStop), charge(root, phase, "jev", p.judge, "x"):
            pytest.fail("must block before dispatch")


def test_parallel_and_retry_reserve(study):
    root, p = activate(study, jev=0.25, reserve=25)

    def send(ref):
        try:
            with charge(root, None, "jev", p.judge, ref):
                return 1
        except SpendStop:
            return 0

    with ThreadPoolExecutor(5) as pool:
        results = list(pool.map(send, range(5)))
    assert sum(results) == 3
    assert balance(root, p)["regular"] == 0
    assert send(results.index(1)) == 1
    assert balance(root, p)["remaining"] == 0
    assert balance(root, p)["rows"][0]["retries"] == 1
    assert send(0) == 0


def test_unresolved_dispatch_blocks_after_restart(study):
    root, p = activate(study)
    with pytest.raises(ConnectionError), charge(root, None, "jev", p.judge, 1):
        raise ConnectionError
    assert balance(root, p)["remaining"] is None
    assert balance(root, p)["unknown"] == 1
    with pytest.raises(SpendStop), charge(root, p.pilot, "agent", p.profiles[0].id, 2):
        pytest.fail()


def test_no_silent_reset_on_missing_ledger_or_policy(study):
    root, p = activate(study)
    policy, db = spending.paths(root)
    old = policy.read_bytes()
    policy.unlink()
    with pytest.raises(SpendStop), charge(root, None, "jev", p.judge, 1):
        pytest.fail()
    policy.write_bytes(old)
    db.unlink()
    with pytest.raises(ValueError, match="eksik"), charge(root, None, "jev", p.judge, 2):
        pytest.fail()


def test_jev_cache_dry_run_force_and_midpass_stop(study, monkeypatch):
    root, p = activate(study, cap=0.03, step_hold=0.01)
    calls = []
    monkeypatch.setattr(judge, "typesafe_api_key", lambda root: "fixture")

    def fake(endpoint, key, payload):
        calls.append(payload)
        return {
            "model": p.judge,
            "usage":{"input_tokens":10,"output_tokens":2},
            "answers": {"x": {"type":"choice","choice": "pass","confidence":1, "probabilities": {"pass": 1,"fail":0}}},
        }

    monkeypatch.setattr(judge, "_call_jev_api", fake)
    args = (
        root,
        "abc",
        [{"id": "x", "question": "valid?"}],
        root / "artifacts/anchors/dates",
        "one",
    )
    judge.evaluate_state_with_jev(*args, dry_run=True)
    assert not calls
    judge.evaluate_state_with_jev(*args)
    judge.evaluate_state_with_jev(*args)
    assert len(calls) == 2
    with pytest.raises(SpendStop):
        judge.evaluate_state_with_jev(*args, force=True)
    assert len(calls) == 3 and balance(root, p)["spent"] == 0.03


def test_no_cost_per_pass_for_partial_group():
    cards = [
        ScoreCard(
            run_id=str(i),
            study_id="x",
            task_id="t",
            condition="A",
            model="x",
            repeat=i,
            status="completed",
            gates=GateResults(),
            passed=True,
            api_equivalent_cost_usd=val,
        )
        for i, val in enumerate([0.5, None], 1)
    ]
    s = _summarize_group(cards)
    assert (
        s["known_cost_usd"] == 0.5
        and s["total_cost_usd"] is None
        and s["cost_per_pass_usd"] is None
    )
    assert "kısmi 1/2" in _render_markdown("tr", "x", {}, cards)


def test_pending_after_abrupt_interruption_preserves_hold(study):
    root, p = activate(study)
    # Simulate process death between the two committed ledger transactions.
    spending._Charge(root, p.pilot, "agent", p.profiles[0].id, ["a", 1]).__enter__()
    state = balance(root, p)
    assert state["held"] == 0.5 and state["pending"] == 1 and state["remaining"] == 0.5
    with pytest.raises(SpendStop), charge(root, None, "jev", p.judge, "next"):
        pytest.fail()


def test_unpriced_agent_not_reported_as_free(study):
    _, _, root, p, _ = study
    with charge(root, p.pilot, "agent", p.profiles[1].id, ["a", 1]) as call:
        call.agent("codex", SessionTelemetry(tokens=TokenUsage(input_tokens=50)), True)
    state = balance(root, p)
    assert state["spent"] is None and state["unknown"] == 1 and state["cap"] is None


def test_capped_unknown_agent_blocks_later_turn(study):
    root, p = activate(study)
    model = p.profiles[0].id
    with charge(root, p.pilot, "agent", model, ["a", 1]) as call:
        call.agent("claude", SessionTelemetry(), True)
    with pytest.raises(SpendStop), charge(root, p.pilot, "agent", model, ["a", 2]):
        pytest.fail()


def test_changed_rates_require_fresh_confirmation_and_lock_after_dispatch(study):
    app, key, root, p, cfg = study
    saved = settings(root, p).fingerprint(p)
    body = {
        "op": "save_costs",
        "id": key,
        "key": saved,
        "scenario": cfg.model_dump(),
        "confirm": "KAYDET",
    }
    first = app.request(body)
    cfg.jev = 0.02
    body.update(key=first["key"], scenario=cfg.model_dump())
    second = app.request(body)
    assert first["key"] != second["key"]
    with charge(root, None, "jev", p.judge, 1):
        pass
    assert balance(root, p)["spent"] == 0.02
    with pytest.raises(ValueError, match="kullanılmış"):
        app.request({**body, "key": second["key"]})


def test_jev_pricing_units_and_projection(study):
    app, key, root, p, cfg = study
    from evalcore.approval import digest

    original = cfg.model_dump(
        exclude={"jev_input_per_mtok", "jev_input_tokens", "subscription_only", "auto_wait"}
    )
    assert cfg.fingerprint(p) == digest([p.model_dump(), original])
    with pytest.raises(ValidationError):
        Scenario(**original, jev_input_per_mtok=0.042)
    (root / "specs/pricing.yaml").write_text(f"judges:\n  {p.judge}:\n    input_per_mtok: 0.042\n")
    scenario = app.request({"op": "costs", "id": key})["scenario"]
    assert scenario["jev"] is None and scenario["jev_input_per_mtok"] == 0.042
    metered = {**original, "jev": None, "jev_input_per_mtok": 0.042}
    cfg = Scenario(**metered)
    assert not forecast(p, cfg, {})["total"]["complete"]
    with pytest.raises(ValueError, match="tahmin"):
        cfg.check(p, save=True)
    cfg = Scenario(**metered, jev_input_tokens=1000).check(p, save=True)
    estimate = forecast(p, cfg, {})
    assert estimate["total"]["mean"] == 0.166048
    assert estimate["phases"]["anchors"]["jev"] == 0.000672
    with pytest.raises(ValidationError):
        Scenario(**metered, jev_input_tokens=0)


def test_jev_hold_and_metered_response(study, monkeypatch):
    root, p = activate(
        study,
        jev=None,
        jev_input_per_mtok=0.042,
        jev_input_tokens=1000,
        cap=0.00013,
        step_hold=0.00001,
    )
    monkeypatch.setattr(judge, "typesafe_api_key", lambda root: "fixture")

    def fake(endpoint, key, payload):
        assert balance(root, p)["held"] == 0.000042
        return {
            "model": p.judge,
            "answers": {"x": {"type":"choice","choice": "pass","confidence":1, "probabilities": {"pass": 1,"fail":0}}},
            "usage": {"input_tokens": 2000, "output_tokens": 10},
        }

    monkeypatch.setattr(judge, "_call_jev_api", fake)
    args = (
        root,
        "abc",
        [{"id": "x", "question": "valid?"}],
        root / "artifacts/anchors/dates",
        "one",
    )
    judge.evaluate_state_with_jev(*args)
    judge.evaluate_state_with_jev(*args)
    assert balance(root, p)["spent"] == 0.000168
    with pytest.raises(SpendStop):
        judge.evaluate_state_with_jev(*args, force=True)


@pytest.mark.parametrize(
    "usage",
    [
        None,
        {},
        {"input_tokens": True},
        {"input_tokens": -1},
        {"input_tokens": 1.2},
        {"input_tokens": "5"},
    ],
)
def test_unverified_jev_usage_stops_capped_dispatch(study, usage):
    root, p = activate(study, jev=None, jev_input_per_mtok=0.042, jev_input_tokens=500)
    with charge(root, None, "jev", p.judge, 1) as call:
        call.judge({"model": p.judge, "usage": usage})
    assert balance(root, p)["unknown"] == 1
    with pytest.raises(SpendStop), charge(root, None, "jev", p.judge, 2):
        pytest.fail()


def test_jev_without_cap_uses_response_even_without_estimate(study):
    root, p = activate(study, cap=None, jev=None, jev_input_per_mtok=0.042)
    for model in [p.judge, "other"]:
        with charge(root, None, "jev", p.judge, model) as call:
            call.judge({"model": model, "usage": {"input_tokens": 123}})
    assert balance(root, p)["spent"] == 0.000005166
    assert balance(root, p)["unknown"] == 1


@pytest.mark.parametrize("auto_wait,restricted", [(True, True), (True, False), (False, True)])
def test_execution_options_are_independent_and_bound(study, auto_wait, restricted):
    app, key, root, p, cfg = study
    initial = settings(root, p).fingerprint(p)
    body = {
        "op": "save_costs",
        "id": key,
        "confirm": "KAYDET",
        "key": initial,
        "scenario": {**cfg.model_dump(), "auto_wait": auto_wait, "subscription_only": restricted},
    }
    saved = app.request(body)
    assert saved["key"] != initial
    assert not saved["actual"]["rows"]
    options = {"auto_wait": auto_wait, "subscription_only": restricted}
    assert spending.execution_options(root) == options == studio.status(root, p)["execution"]
    if restricted:
        state = {"action": "first", "revision_key": "rev", "volume": 1, "execution": options}
        with pytest.raises(ValueError, match="kredi"):
            app.start(
                key, root, p, state,
                {"op": "terminal-command", "action": "first", "revision_key": "rev",
                 "confirm": "ONAY 1"},
            )
    for action in ("first", "run", "retry", "anchors", "judge", "freeze"):
        cmd = studio.command(action, p.pilot, auto_wait=auto_wait)[0]
        assert ("--auto-wait" in cmd) == (auto_wait and action in ("first", "run", "retry"))
    with pytest.raises(ValueError, match="değişti"):
        app.request(body)
