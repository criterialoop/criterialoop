"""Independent checks of plan generation, decisions and the two-session design."""

import json
import os

import pytest

from evalcore import approval, runner
from evalcore.cli import main
from evalcore.config import build_matrix
from evalcore.research import Plan, create, example, wizard
from evalcore.sdd import FILES, stage_instructions, summarize


@pytest.mark.parametrize(
    ("lang", "scope"),
    [("en", "This planning turn permits only"), ("tr", "Bu planlama turunda yalnızca")],
)
def test_sdd_document_permission_is_limited_to_planning(tmp_path, lang, scope):
    (tmp_path / "prompt-language.txt").write_text(lang)
    prepare, implement, follow = stage_instructions(tmp_path)
    assert scope in prepare
    assert all(prepare.count(name) == 1 for name in FILES)
    for later in (implement, follow):
        assert scope not in later
        assert all(name not in later for name in FILES)


def test_draft_resume_and_scopes(tmp_path, monkeypatch):
    path = tmp_path / "draft.yaml"
    inputs = iter(["custom-sdd", "New topic"])
    monkeypatch.setattr("builtins.input", lambda _: next(inputs))
    with pytest.raises(StopIteration):
        wizard(path, "sdd", True)
    draft = wizard(path, "sdd", False)
    assert draft.name == "custom-sdd" and draft.topic == "New topic"
    assert draft.costs == {
        "cells": 8,
        "pilot": 4,
        "main": 32,
        "runs": 36,
        "agent_steps": 90,
        "judge_calls": 0,
        "usd": None,
    }
    dest = tmp_path / "fresh"
    create(draft, dest, tmp_path)
    for sid in [draft.pilot, draft.main]:
        rows = build_matrix(dest, sid)
        assert len(rows) == (4 if sid == draft.pilot else 32) and all(r.execution_mode == "two_stage" for r in rows)
        assert all(
            bool(r.condition_spec.get("plan_before_code")) == (r.condition == "B") for r in rows
        )
    for tid in draft.task_ids:
        task = dest / "tasks" / tid
        assert "change.md" not in [p.name for p in (task / "starter").rglob("*")]
        assert "second input form" not in (task / "prompt.md").read_text()
        assert (task / "change.md").exists()
    with pytest.raises(FileExistsError):
        create(draft, dest, tmp_path)
    assert not (dest / "artifacts").exists()
    v = example("verifier")
    create(v, tmp_path / "next", tmp_path)
    assert all(r.execution_mode == "single_turn" for r in build_matrix(tmp_path / "next", v.main))
    assert (tmp_path / "next/rules/verify.py").exists()


@pytest.mark.parametrize(
    "update",
    [
        {"max_runs": 63},
        {"judge": "jev-1.14.0", "max_judge_calls": 143},
        {"profiles": [{"provider": "unknown", "id": "x"}]},
        {"task_ids": ["dates", "dates"]},
        {"task_ids": ["../task"]},
        {"main_repeats": 0},
        {
            "arms": [
                {"id": "A", "description": "a", "method": "plain"},
                {"id": "B", "description": "b", "method": "plain"},
            ]
        },
    ],
)
def test_invalid_plans(update):
    with pytest.raises(ValueError):
        Plan(**{**example("sdd").model_dump(), **update})


def test_freeze_and_review_binding(tmp_path, monkeypatch):
    root = tmp_path / "experiment"
    plan = example("sdd")
    create(plan, root, tmp_path)
    monkeypatch.setattr(runner, "docker_image_id", lambda image: "image")
    with pytest.raises(ValueError, match="smoke"):
        runner.freeze_study(root, plan.pilot)
    (root / "artifacts/smoke.json").write_text(
        json.dumps(
            {
                "image": "image",
                "ready": True,
                "inputs": approval.digest(runner.collect_study_hashes(root)),
            }
        )
    )
    runner.freeze_study(root, plan.pilot)
    with pytest.raises(ValueError, match="calibration.json"):
        runner.freeze_study(root, plan.main)
    monkeypatch.setattr(approval, "evidence", lambda *a: "observations")
    normal = {"task": "dates", "action": "keep", "review_required": False, "holds": []}
    flagged = {"task": "keys", "action": "cap", "review_required": True, "holds": []}
    report = {"study": plan.pilot, "archived": False, "tasks": [normal, flagged]}
    token = approval.record_report(root, report)
    decide = lambda task, action: approval.review(
        root, token, task, action, "reviewer", "checked fixture"
    )
    for d in ("reject", "exclude", "repeat", "revise"):
        assert "dates" in decide("dates", d)["pending"]
    assert decide("dates", "approve")["pending"] == ["keys"]
    with pytest.raises(ValueError, match="approval"):
        runner.freeze_study(root, plan.main)
    with pytest.raises(ValueError):
        decide("keys", "approve")
    with pytest.raises(ValueError):
        approval.review(root, token, "keys", "exception", "reviewer", " ")
    with pytest.raises(ValueError):
        approval.review(root, "stale", "keys", "exception", "reviewer", "reason")
    assert not decide("keys", "exception")["pending"]
    lock = runner.freeze_study(root, plan.main)
    assert runner.load_or_verify_freeze(root, plan.main) == lock
    decide("keys", "reject")
    with pytest.raises(ValueError, match="approval"):
        runner.load_or_verify_freeze(root, plan.main)
    monkeypatch.setattr(approval, "evidence", lambda *a: "changed")
    with pytest.raises(ValueError, match="changed"):
        decide("keys", "exception")


@pytest.mark.parametrize("action", ["coverage", "execution", "measurement", "pilot", "sample"])
def test_hard_holds_not_waivable(action):
    with pytest.raises(ValueError):
        approval.allowed({"action": action, "review_required": True, "holds": []}, "exception")
    with pytest.raises(ValueError):
        approval.allowed(
            {"action": "cap", "review_required": True, "holds": ["missing_arm"]}, "exception"
        )


def test_saved_time_does_not_hide_regression():
    data = {
        "profile": ["dates", "p", "m", "high"],
        "arm": "A",
        "initial_seconds": 12,
        "change_seconds": 30,
        "original_pass": True,
        "change_pass": True,
        "completed": True,
        "regressions": [],
        "preserved_success": True,
        "pre_code_checkpoint": None,
    }
    rows = [
        data,
        {
            **data,
            "arm": "B",
            "initial_seconds": 20,
            "change_seconds": 15,
            "preserved_success": False,
            "regressions": ["basic"],
        },
    ]
    cell = summarize(rows, ["A", "B"], 1)[0]
    assert cell["delta"] == {"upfront_seconds": 8, "saved_seconds": 15, "net_seconds": 7}
    assert cell["arms"]["B"]["regressed"] == 1
    assert not cell["arms"]["B"]["preserved_success"]
    assert summarize(rows[:1], ["A", "B"], 1)[0]["delta"] is None


@pytest.mark.skipif(os.getenv("EVALCORE_DOCKER_SMOKE") != "1", reason="Local Docker only")
@pytest.mark.parametrize("mode", ["local", "human", "jev", "auto", "independent", "low"])
def test_sdd_offline_pipeline(tmp_path, monkeypatch, capsys, mode):
    from evalcore import preflight, spending, studio
    from evalcore.adapters.registry import get_adapter
    from evalcore.design import load_design
    from evalcore.reporting import generate_reports
    from evalcore.sandbox import container_limits
    from evalcore.verifier import DATE, SHELL

    separate = mode in {"independent","low"}
    plan = example("sdd", judge="jev-1.14.0" if separate or mode in {"jev", "auto"} else None)
    plan.functional_pilot = separate
    if mode == "auto" or separate:
        plan.scoring = "requirements"
    plan.qualitative = mode == "human"
    plan.pilot_scope = "full"
    plan.pilot_repeats = 1
    plan.main_repeats = 1
    plan.task_ids = ["dates"]
    plan.profiles = plan.profiles[:1]
    root = tmp_path / "study"
    create(plan, root, tmp_path)
    monkeypatch.chdir(root)
    monkeypatch.setattr("evalcore.sandbox.read_credential", lambda *a: b'{"test":true}')
    monkeypatch.setattr(
        "evalcore.sandbox.container_limits", lambda: [*container_limits(), "--network=none"]
    )
    monkeypatch.setattr("evalcore.scheduler.notifier.WebhookNotifier.notify", lambda *a, **k: True)
    monkeypatch.setattr("evalcore.judge.typesafe_api_key", lambda root: "fixture")
    labels = iter(["fail"] * 4 + ["pass"] * 4)

    def synthetic_jev(endpoint, key, payload):
        label = next(labels, "pass")
        probability=0.79 if mode=="low" else 0.8
        return {
            "model": payload["model"],
            "usage":{"input_tokens":10,"output_tokens":2},
            "answers": {
                q: {"type":"choice","choice": label, "confidence": 2*probability-1, "probabilities": {label: probability, "pass" if label=="fail" else "fail":1-probability}}
                for q in payload["questions"]
            },
        }

    monkeypatch.setattr("evalcore.judge._call_jev_api", synthetic_jev)
    cfg = spending.settings(root, plan)
    cfg.subscription_only = True
    cfg.auto_wait = True
    cfg.jev = 0.01 if plan.judge else None
    cfg.cap = 2.0
    cfg.step_hold = 0.1
    spending.install(root, plan, cfg, spending.settings(root, plan).fingerprint(plan))
    final = (root / "tasks/dates/reference/gold/main.py").read_text()

    def script(ctx):
        text = ctx.prompt_text
        sid = "first"
        if "Before writing code" in text:
            assert "This planning turn permits only" in text
            assert "compact (boolean)" not in text
            cmd = "for file in SPEC PLAN TASKS; do echo notes >$file.md; done"
        else:
            assert "This planning turn permits only" not in text
            changed = "New request" in text
            if changed:
                assert not ctx.resume_session_id and not ctx.persist_session_dir
                sid = "second"
            elif "Now implement" in text:
                assert ctx.resume_session_id == "first"
            code = final if changed else SHELL.format(body=DATE)
            cmd = "cat > main.py <<'CODE'\n" + code + "\nCODE"
        payload = json.dumps(
            {
                "type": "result",
                "subtype": "success",
                "session_id": sid,
                "is_error": False,
                "usage": {"input_tokens": 1000, "output_tokens": 0},
            }
        )
        return ["bash", "-ec", cmd + "\necho '" + payload + "'"]

    monkeypatch.setattr(get_adapter("claude"), "build_command", script)
    if not plan.judge:
        monkeypatch.setattr("evalcore.judge.typesafe_api_key", lambda *_: pytest.fail("Key access"))
        monkeypatch.setattr(
            "evalcore.judge._call_jev_api", lambda *_: pytest.fail("Network access")
        )
    # Preflight already requests offline networking. Only the agent needs the test override.
    assert "--network=none" not in preflight.container_limits()
    assert approval.smoke(root)["dry_anchors"] == (4 if plan.judge else 0)
    runner.freeze_study(root, plan.pilot)
    if separate:
        assert studio.status(root,plan)["action"]=="first"
        assert not spending.balance(root,plan)["rows"]
        if mode=="low":
            with pytest.raises(SystemExit) as code:
                main(["calibrate-anchors"])
            assert code.value.code==1
            assert studio.status(root,plan)["action"]=="first"
            assert studio.status(root,plan)["quality_waiting"]
    elif plan.judge:
        assert studio.status(root, plan)["action"] == "anchors"
        with pytest.raises(ValueError, match="kalibrasyonu"):
            runner.run_study(root, plan.pilot, skip_auth_check=True)
        with pytest.raises(SystemExit) as code:
            main(["calibrate-anchors"])
        assert code.value.code == 0
        assert studio.status(root, plan)["action"] == "first"
    with pytest.raises(ValueError, match="subscription"):
        runner.run_study(root, plan.pilot, skip_auth_check=True, limit=1)
    assert all(row["phase"] == "anchors" for row in spending.balance(root, plan)["rows"])
    monkeypatch.setattr(
        "evalcore.sandbox.read_credential",
        lambda *a: b'{"claudeAiOauth":{"subscriptionType":"pro","accessToken":"fixture"}}',
    )
    if mode == "independent":
        from evalcore import terminal

        def offline_run(*args, **kwargs):
            return runner.run_study(*args, **kwargs, skip_auth_check=True)

        monkeypatch.setattr("evalcore.cli.run_study", offline_run)
        key = terminal.render(root, plan, studio.status(root, plan))["key"]
        argv = ["terminal", "--subscription-only", key, "run", "--study",
                plan.pilot, "--limit", "1", "--auto-wait"]
        with pytest.raises(SystemExit) as code:
            main(argv)
        assert code.value.code == 0
        assert terminal.inspect_log(root, plan, key)["ok"]
        assert studio.status(root, plan)["volume"] == 1
        with pytest.raises(SystemExit) as code:
            main(argv)
        assert code.value.code == 2
    assert runner.run_study(root, plan.pilot, skip_auth_check=True)["completed"] == 2
    assert runner.grade_study(root, plan.pilot) == 2
    assert runner.trace_study(root, plan.pilot) == 2
    if separate:
        status=studio.status(root,plan)
        assert status["functional"]["full_successes"]==2
        assert status["action"]==("anchor_review" if mode=="low" else "anchors")
        capsys.readouterr()
        with pytest.raises(SystemExit) as code:
            main(["report","--study",plan.pilot,"--functional"])
        assert code.value.code==0
        report=json.loads(capsys.readouterr().out)
        assert report==status["functional"]
        assert all(r["local_points"]==8.5 and "product_score" not in r for r in report["runs"])
        assert not list((root/"artifacts"/plan.pilot).glob("runs/*/scorecard.json"))
        with pytest.raises(ValueError,match="kalibrasyonu"):
            generate_reports(root,plan.pilot)
        with pytest.raises(ValueError):
            runner.freeze_study(root,plan.main)
        if mode=="low":
            with pytest.raises((ValueError,SystemExit)):
                main(["judge","--study",plan.pilot])
            assert sum(r["calls"] for r in spending.balance(root,plan)["rows"] if r["kind"]=="jev")==8
            assert not (root/"artifacts"/plan.main/"freeze.lock.json").exists()
            folder = root / "artifacts/anchor-calibration/dates"
            response = next(folder.glob("*.response.json"))
            response.write_text("{}")
            assert studio.status(root,plan)["action"]=="anchor_review"
            with pytest.raises(ValueError,match="bozuk"):
                runner.run_study(root,plan.pilot,skip_auth_check=True)
            return
        with pytest.raises(SystemExit) as code:
            main(["calibrate-anchors"])
        assert code.value.code==0
        assert studio.status(root,plan)["action"]=="judge"
    with pytest.raises(SystemExit) as code:
        main(["judge", "--study", plan.pilot])
    assert code.value.code == 0

    def human_review(sid):
        from evalcore.evaluation import review_cards

        folder = root / "artifacts" / sid
        if not plan.judge:
            assert not list(folder.glob("runs/*/judge.json"))
        if not plan.needs_review:
            if plan.judge:
                assert mode in {"auto","independent"}
                assert not (folder / "review/human-decisions.json").exists()
                for card in runner.score_study(root, sid):
                    assert card.passed and card.product_score == 10 and card.human_passed is None
                    assert sum(d.earned for d in card.dimensions if d.dimension.startswith("jev/")) == 1.5
            else:
                assert not (folder / "blind").exists()
            return
        with pytest.raises(ValueError, match="human-decisions"):
            runner.score_study(root, sid)
        with pytest.raises(SystemExit) as result:
            main(["review-ui", "--study", sid])
        assert result.value.code == 0
        cards = review_cards(root, sid)
        decisions = {
            i["key"]: {"decision": "pass", "note": "No misleading comment"}
            for c in cards
            for i in c["items"]
        }
        if sid == plan.main:
            app = studio.Studio(tmp_path / "reviewer", [root])
            state = studio.status(root, plan)
            assert state["action"] == "human" and not state["paid"]
            body = {
                "op": "human",
                "id": next(iter(app.roots)),
                "revision_key": state["revision_key"],
            }
            assert app.request(body)["cards"] == cards
            assert app.request({**body, "decisions": decisions})["saved"]
        else:
            # A negative human decision vetoes success without rewriting the local score.
            first = next(iter(decisions))
            decisions[first]["decision"] = "fail"
            studio.save(folder / "review/human-decisions.json", decisions)
            scored = runner.score_study(root, sid)
            assert all(card.product_score == 10 for card in scored)
            assert sum(card.passed for card in scored) == 1
            decisions[first]["decision"] = "pass"
            studio.save(folder / "review/human-decisions.json", decisions)
        assert all(card.human_passed for card in runner.score_study(root, sid))

    human_review(plan.pilot)
    reports = generate_reports(root, plan.pilot)
    monkeypatch.setattr(studio, "execute", lambda path, command: 0)
    studio.perform(root, plan, {"phase": "pilot", "action": "report"})
    assert studio.status(root, plan)["action"] == "check"
    results = json.loads(reports["sdd"].read_text())
    assert all(r["preserved_success"] for r in results["runs"])
    assert next(r for r in results["runs"] if r["arm"] == "B")["pre_code_checkpoint"]
    capsys.readouterr()
    with pytest.raises(SystemExit) as code:
        main(["check-calibration", "--study", plan.pilot, "--verify-references"])
    assert code.value.code == 0
    token = json.loads(capsys.readouterr().out)["report_id"]
    assert studio.status(root, plan)["action"] == "review"
    tr = root / "artifacts" / plan.pilot / "RAPOR.md"
    old = tr.read_text()
    tr.write_text("changed")
    with pytest.raises(ValueError, match="Rapor"):
        studio.status(root, plan)
    tr.write_text(old)
    _, report = load_design(root, effect=25)
    assert report["report_id"] == token and report["observed"] == 2
    assert report["status"] in {"review", "extend"} and report["projection"] is None
    with pytest.raises(ValueError, match="approval"):
        runner.freeze_study(root, plan.main)
    assert "reliability" not in reports
    assert approval.history(root,plan)[1]["dates"]["action"] == "technical"
    approval.review(root, token, "dates", "approve", "fixture", "synthetic review")
    if plan.judge:
        seal = root / "artifacts/anchor-calibration/dates/good_1.pass2.sha256"
        original_seal = seal.read_bytes()
        seal.write_text("changed")
        with pytest.raises(ValueError, match="kalibrasyonu"):
            runner.freeze_study(root, plan.main)
        seal.write_bytes(original_seal)
    forecast = spending.dashboard(root, plan, {"op": "costs"})["estimate"]
    assert [r["source"] for r in forecast["rows"]] == ["pilot", "pilot"]
    assert [r["main"] for r in forecast["rows"]] == [0.006, 0.009]
    runner.freeze_study(root, plan.main)
    assert runner.run_study(root, plan.main, skip_auth_check=True)["completed"] == 2
    assert runner.grade_study(root, plan.main) == 2
    assert runner.trace_study(root, plan.main) == 2
    with pytest.raises(SystemExit) as code:
        main(["judge", "--study", plan.main])
    assert code.value.code == 0
    human_review(plan.main)
    recorded = spending.balance(root, plan)
    assert recorded["spent"] == (0.19 if plan.judge else 0.03)
    assert sum(r["calls"] for r in recorded["rows"]) == (26 if plan.judge else 10)
    outputs = generate_reports(root, plan.main)
    if mode == "auto":
        assert "Teslim puanları" in (root / "RAPOR.md").read_text()
    studio.perform(root, plan, {"phase": "main", "action": "report"})
    app = studio.Studio(tmp_path / "other", [root])
    query = {"op": "reliability", "id": next(iter(app.roots))}
    result = app.request(query)
    assert result == json.loads(outputs["reliability"].read_text())
    assert result["runs"] == 2 and result["verdict"] == "uncertain"
    assert "Kanıt yetersiz" in outputs["reliability_text"].read_text()
    capsys.readouterr()
    with pytest.raises(SystemExit) as code:
        main(["research-reliability", "--json"])
    assert code.value.code == 0 and json.loads(capsys.readouterr().out) == result
    dataset = root / "artifacts" / plan.main / "dataset.json"
    original = dataset.read_bytes()
    dataset.write_text("[]")
    with pytest.raises(SystemExit) as code:
        main(["research-reliability"])
    assert code.value.code == 2
    dataset.write_bytes(original)
    outputs["reliability"].write_text("{}")
    with pytest.raises(ValueError):
        app.request(query)
    next((root / "artifacts" / plan.pilot / "runs").glob("*/scorecard.json")).write_text("{}")
    with pytest.raises(ValueError):
        load_design(root, effect=25)
