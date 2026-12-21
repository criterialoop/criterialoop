"""Budget-to-design tests on disposable studies, without external calls."""

import json
import shutil

import pytest

from evalcore import casebank, spending, studio
from evalcore.approval import plan_for
from evalcore.costs import Rates, Usage
from evalcore.research import example

LIMITS = {"runs": 500, "judge": 1200, "reserve": 20, "max_questions": 20}


def app_for(tmp_path, template="sdd"):
    app = studio.Studio(tmp_path / "work")
    plan = example(template, judge="jev-1.14.0")
    plan.questions["dates"] = "Keep this exact question."
    if plan.sdd:
        plan.followups["dates"] = "Keep this exact change."
    plan.seed = 714
    key = app.build(plan.model_dump())["id"]
    return app, key, app.roots[key]


def start(app, key, models=2, repeats=1, limits=None):
    report = app.request({"op": "budget", "id": key, "limits": limits or LIMITS})
    return app.request(
        {
            "op": "allocation",
            "mode": "start",
            "id": key,
            "selection": {
                "signature": report["signature"],
                "limits": report["limits"],
                "questions": 20,
                "models": models,
                "repeats": repeats,
            },
        }
    )


def request(app, key, mode, result, **kw):
    return app.request(
        {
            "op": "allocation",
            "id": key,
            "mode": mode,
            "draft": result["draft"],
            "token": result["token"],
            "version": result["version"],
            **kw,
        }
    )


def complete(first):
    first["draft"].update(
        minimum_seconds=12,
        max_success_loss_pp=5,
        max_regression_increase_pp=3,
        reasons={k: "Gerekçe " + v for k, v in first["labels"].items()},
    )
    return first


def add_case(app, index, *, sdd=True, existing=False):
    case = casebank.seed("dates", sdd)
    case.slug = f"synthetic{index}"
    case.family = f"group-{index}"
    if not existing:
        case.sources[0].url = f"https://github.com/python/cpython/issues/{580000 + index}"
    row = app.bank.save({"case": case.model_dump(), "parent": 0})
    app.bank.verify(row["id"])
    return row["id"]


def snapshot(folder):
    return {p.relative_to(folder): p.read_bytes() for p in folder.rglob("*") if p.is_file()}


def test_offer_is_readonly_and_incomplete_draft_survives_restart(tmp_path):
    app, key, root = app_for(tmp_path)
    before = snapshot(app.workspace)
    first = start(app, key)
    assert first["recommended"] and first["independent"] == 2 and first["choice"]["questions"] == 20
    assert first["errors"][0] == "18 soru daha seç." and first["max_runs"] == 400
    assert first["max_judge_calls"] == 960 and first["estimate"]["total"]["mean"] is None
    assert snapshot(app.workspace) == before
    with pytest.raises(ValueError):
        request(app, key, "create", first, confirm="OLUŞTUR")
    assert not (app.workspace / "sdd-eval-v2").exists()
    first["draft"]["reasons"]["questions"] = "Pilot için hazırlık"
    updated = request(app, key, "preview", first)
    saved = request(app, key, "save", updated)
    other = studio.Studio(app.workspace)
    resumed = other.request({"op": "allocation", "id": key, "mode": "resume"})
    assert resumed == saved
    assert resumed["draft"]["reasons"]["questions"] == "Pilot için hazırlık"
    assert not (root / "artifacts").exists()
    with pytest.raises(ValueError, match="sekmede"):
        request(app, key, "save", updated)
    assert app.job is None


@pytest.mark.parametrize(
    "changes",
    [
        {"questions": 19},
        {"repeats": 12},
        {"models": 3},
        {"signature": "old"},
        {"limits": {**LIMITS, "reserve": 0}},
        {"models": True},
    ],
)
def test_recompute_selection_and_reject_forgery(tmp_path, changes):
    app, key, _ = app_for(tmp_path)
    result = start(app, key)
    result["draft"]["selection"].update(changes)
    with pytest.raises(ValueError):
        request(app, key, "preview", result)


def test_unsupported_sources_drift_and_busy_state(tmp_path):
    app, key, root = app_for(tmp_path)
    report = app.request({"op": "budget"})
    assert "signature" not in report and "signature" not in app.request(
        {"op": "budget", "draft": example("sdd").model_dump()}
    )
    result = start(app, key)
    app.job = {"running": True}
    with pytest.raises(ValueError, match="bekle"):
        request(app, key, "save", result)
    app.job = None
    (root / "PROTOCOL.md").write_text("Changed.")
    with pytest.raises(ValueError, match="yeniden hesapla"):
        request(app, key, "save", result)


def test_only_compatible_independent_cases(tmp_path, monkeypatch):
    app, key, _ = app_for(tmp_path)
    monkeypatch.setattr(casebank, "verify_case", lambda c: {"image": "synthetic"})
    duplicate = add_case(app, 0, existing=True)
    incompatible = add_case(app, 1, sdd=False)
    first = start(app, key)
    assert first["choices"][duplicate]["conflict"] and incompatible not in first["choices"]
    first["draft"]["extra"] = [duplicate]
    assert "kaynak" in request(app, key, "preview", first)["errors"][0]
    for invalid in (["dates"], ["unavailable"], [incompatible], [duplicate, duplicate], ["../x"]):
        first["draft"]["extra"] = invalid
        with pytest.raises(ValueError):
            request(app, key, "preview", first)


def test_profile_reduction_must_be_explicit_and_prices_follow_identity(tmp_path):
    app, key, root = app_for(tmp_path)
    plan = plan_for(root)
    initial = start(app, key, 1, 2)
    assert not initial["recommended"] and initial["estimate"] is None
    assert initial["draft"]["profiles"] == []
    for invalid in ([-1], [2], [1, 1], [False]):
        initial["draft"]["profiles"] = invalid
        with pytest.raises(ValueError):
            request(app, key, "preview", initial)
    initial["draft"]["profiles"] = [1]
    before = request(app, key, "preview", initial)
    cfg = spending.settings(root, plan)
    cfg.usage[1] = Usage(input=1000, cache_read=0, cache_write=0, output=0)
    cfg.rates[plan.profiles[1].id] = Rates(input=1, cache_read=1, cache_write=1, output=1)
    cfg.jev = 0.01
    cfg.cap = 1
    cfg.step_hold = 0.05
    spending.install(root, plan, cfg, spending.settings(root, plan).fingerprint(plan))
    with pytest.raises(ValueError, match="güncel"):
        request(app, key, "save", before)
    after = request(app, key, "preview", before)
    assert after["estimate"]["total"]["mean"] == pytest.approx(0.6 + 6.4)
    assert after["cap"] == 1 and "aşıyor" in after["warnings"][0]


def test_complete_mixed_revision_keeps_provenance_and_no_evidence(tmp_path, monkeypatch):
    app, key, root = app_for(tmp_path)
    plan = plan_for(root)
    cfg = spending.settings(root, plan)
    cfg.usage[1] = Usage(input=1000, cache_read=0, cache_write=0, output=0)
    cfg.rates[plan.profiles[1].id] = Rates(input=1, cache_read=1, cache_write=1, output=1)
    cfg.jev = 0.001
    cfg.cap = 5
    cfg.step_hold = 0.02
    spending.install(root, plan, cfg, spending.settings(root, plan).fingerprint(plan))
    with spending.charge(root, None, "jev", plan.judge, "old"):
        pass
    old = snapshot(root)
    monkeypatch.setattr(casebank, "verify_case", lambda c: {"image": "synthetic"})
    added = [add_case(app, i) for i in range(18)]
    initial = complete(start(app, key, 1, 2))
    initial["draft"].update(extra=added, profiles=[1])
    ready = request(app, key, "preview", initial)
    assert not ready["errors"]
    for kw in ({"confirm": "ONAY 320"}, {"token": "stale", "confirm": "OLUŞTUR"}):
        with pytest.raises(ValueError):
            request(app, key, "create", ready, **kw)
    new = request(app, key, "create", ready, confirm="OLUŞTUR")["id"]
    dest = app.roots[new]
    p = plan_for(dest)
    assert p.package == casebank.MIXED and p.task_ids == plan.task_ids + added
    assert p.revision == 2 and p.profiles == plan.profiles[1:] and p.arms == plan.arms
    assert p.seed == 714 and p.questions == plan.questions and p.followups == plan.followups
    assert p.design.minimum_seconds == 12 and p.design.max_regression_increase_pp == 3
    assert (p.pilot_repeats, p.main_repeats, p.max_runs, p.max_judge_calls) == (4, 2, 400, 960)
    assert (p.costs["runs"], p.costs["judge_calls"]) == (240, 640)
    assert (
        spending.balance(dest, p)["spent"] == 0 and spending.balance(root, plan)["spent"] == 0.001
    )
    assert spending.settings(dest, p).usage == [cfg.usage[1]]
    assert spending.settings(dest, p).cap == 5
    assert studio.status(dest, p)["action"] == "smoke"
    assert not (dest / "artifacts/smoke.json").exists()
    assert (dest / "specs/source-protocol.md").read_bytes() == (root / "PROTOCOL.md").read_bytes()
    assert "Gerekçe Kalite toleransları" in (dest / "PROTOCOL.md").read_text()
    receipt = json.loads((dest / "specs/allocation.json").read_text())
    assert receipt["draft"]["selection"]["limits"]["reserve"] == 20 and not receipt["recommended"]
    assert "580000" in (dest / "SOURCES.md").read_text()
    assert snapshot(root) == old and app.job is None
    with pytest.raises(ValueError):
        request(app, key, "create", ready, confirm="OLUŞTUR")
    assert start(app, key)["draft"]["revision"] == 3


def test_external_package_revision_and_changed_margins(tmp_path):
    app, _, root = app_for(tmp_path, "verifier")
    pack = tmp_path / "my-questions"
    for i in range(20):
        shutil.copytree(root / "tasks/dates", pack / f"q{i}")
    app = studio.Studio(tmp_path / "other", packages=[pack])
    source = example("verifier")
    source.package = pack.name
    source.task_ids = ["q0", "q1"]
    key = app.build(source.model_dump())["id"]
    first = start(app, key)
    first["draft"]["extra"] = [f"q{i}" for i in range(2, 20)]
    first["draft"]["reasons"] = {k: v for k, v in first["labels"].items()}
    first["draft"]["minimum_gain_pp"] = 99
    assert request(app, key, "preview", first)["errors"]
    first["draft"]["minimum_gain_pp"] = 10
    first["draft"]["families"] = {"q2": "same", "q3": " Same "}
    assert any("aile" in msg for msg in request(app, key, "preview", first)["errors"])
    first["draft"]["families"] = {"q2": "other"}
    checked = request(app, key, "preview", first)
    assert not checked["errors"]
    (pack / "q7/prompt.md").write_text("updated prompt")
    with pytest.raises(ValueError, match="güncel"):
        request(app, key, "create", checked, confirm="OLUŞTUR")
    checked = request(app, key, "preview", first)
    (pack / "q0/prompt.md").write_text("source drift")
    with pytest.raises(ValueError, match="kaynak görevi"):
        request(app, key, "create", checked, confirm="OLUŞTUR")
    assert not (app.workspace / "verifier-eval-v2").exists()


def test_budget_rechecks_source_and_approval_before_draft(tmp_path):
    app, key, root = app_for(tmp_path)
    preview = start(app, key)
    lock = root / "artifacts/calibration-v1/freeze.lock.json"
    lock.parent.mkdir(parents=True)
    lock.write_text("{}")
    studio.save(
        root / "artifacts/smoke.json", {"inputs": studio.digest(studio.collect_study_hashes(root))}
    )
    assert app.request({"op": "budget", "id": key, "limits": LIMITS})["chosen"] is None
    with pytest.raises(ValueError):
        request(app, key, "save", preview)
    (root / "PROTOCOL.md").write_text("changed")
    with pytest.raises(ValueError, match="Dondurulmuş"):
        request(app, key, "preview", preview)


def test_no_browser_pilot_or_family_overrides(tmp_path):
    app, key, _ = app_for(tmp_path)
    first = start(app, key)
    first["draft"]["families"] = {"dates": "alternate"}
    with pytest.raises(ValueError):
        request(app, key, "preview", first)
    first["draft"]["families"] = {}
    first["draft"]["calibrated"] = True
    with pytest.raises(ValueError):
        request(app, key, "preview", first)


def test_projection_keeps_pilot_and_target_denominators_separate(tmp_path, monkeypatch):
    from evalcore import budget, costs

    app, key, root = app_for(tmp_path)
    plan = plan_for(root)
    profile = plan.profiles[0]
    monkeypatch.setattr(
        budget, "pilot_summary", lambda *_: ([{"between": 2.0, "within": 1.0}], "token", [])
    )
    step = Usage(input=1000, cache_read=0, cache_write=0, output=0)

    def samples(*_):
        return {
            (profile.provider, profile.id, profile.effort, arm.id): [([step] * (2 + i), 10)] * 8
            for i, arm in enumerate(plan.arms)
        }

    monkeypatch.setattr(costs, "pilot_samples", samples)
    first = start(app, key)
    assert first["calibrated"] and first["pilot_id"] == "token"
    assert first["estimate"]["rows"][0]["source"] == "pilot"
    assert first["estimate"]["rows"][0]["main"] == pytest.approx(20 * 2 * 0.003)
    assert first["estimate"]["rows"][0]["pilot"] == pytest.approx(80 * 2 * 0.003)
