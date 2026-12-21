"""Local workspace and transition tests. No external services or credentials."""

import json
import re
import threading
from http.client import HTTPConnection
from types import SimpleNamespace

import pytest

from evalcore import studio
from evalcore.research import example


def fresh(tmp_path):
    app = studio.Studio(tmp_path / "workspace")
    p = example("sdd", judge="jev-1.14.0")
    key = app.request({"op": "create", "plan": p.model_dump()})["id"]
    return app, key, p


def test_history_is_empty_and_scoped_to_the_selected_workspace(tmp_path):
    app, _, _ = fresh(tmp_path)
    other = studio.Studio(tmp_path / "other")
    assert len(app.request({"op": "list"})["items"]) == 1
    listing = other.request({"op": "list"})
    assert listing["items"] == listing["archives"] == []
    assert other.request({"op": "cases"})["items"] == []
    with pytest.raises(ValueError):
        other.request({"op": "retrospective"})


def test_create_reload_revise_and_lock_existing(tmp_path):
    app, key, p = fresh(tmp_path)
    root = app.roots[key]
    data = app.request({"op": "detail", "id": key})
    assert data["state"]["action"] == "smoke" and data["costs"] == p.costs
    assert not (root / "artifacts").exists()
    with pytest.raises(ValueError):
        app.build(p.model_dump())
    p.revision = 2
    p.questions["dates"] = "Changed task"
    app.build(p.model_dump())
    again = studio.Studio(app.workspace)
    assert len(again.listings()["items"]) == 2
    assert (root / "tasks/dates/prompt.md").read_text() != "Changed task\n"
    assert again.roots[key] == root
    with pytest.raises(ValueError):
        app.request({"op": "file", "id": key, "name": "../.env"})
    with pytest.raises(ValueError):
        app.request(
            {
                "op": "start",
                "action": "run",
                "id": key,
                "revision_key": data["state"]["revision_key"],
            }
        )
    with pytest.raises(ValueError):
        app.request({"op": "review", "id": key})


def test_readonly_archive_and_registered_package(tmp_path):
    app, key, p = fresh(tmp_path)
    root = app.roots[key]
    archive = tmp_path / "archive"
    archive.mkdir()
    (archive / "RAPOR.md").write_text("<script>alert(1)</script>")
    replay = tmp_path / "replay.json"
    replay.write_text('[{"study":"old"}]')
    db = studio.Studio(
        tmp_path / "studies", archives=[("week", archive, replay)], packages=[root / "tasks"]
    )
    assert db.request({"op": "archive", "id": "a0"})["rounds"] == [{"study": "old"}]
    assert db.listings()["archives"] == [{"id": "a0", "title": "week", "rounds": 1}]
    assert set(db.request({"op": "archive", "id": "a0"})) == {"title", "docs", "rounds"}
    with pytest.raises(ValueError):
        db.request({"op": "start", "id": "a0"})
    with pytest.raises(ValueError):
        db.register(archive)
    assert list(archive.iterdir()) == [archive / "RAPOR.md"]
    for name in ("../tasks", str(root / "tasks")):
        with pytest.raises(ValueError):
            db.build({**p.model_dump(), "package": name})
    db.build({**p.model_dump(), "package": "tasks"})
    assert (db.workspace / "sdd-eval-v1/tasks/dates/prompt.md").exists()


def test_unsafe_paths_and_plugins(tmp_path):
    app, key, _ = fresh(tmp_path)
    root = app.roots[key]
    (root / "SOURCES.md").unlink()
    (root / "SOURCES.md").symlink_to(root / "README.md")
    with pytest.raises(ValueError):
        app.request({"op": "file", "id": key, "name": "SOURCES.md"})
    (root / "experiment.py").write_text("raise AssertionError('never load')")
    with pytest.raises(ValueError):
        app.request({"op": "detail", "id": key})


@pytest.mark.parametrize("action", sorted(studio.PAID))
@pytest.mark.parametrize("restricted", [True, False])
def test_charged_steps_require_confirmation_and_never_launch(
    tmp_path, monkeypatch, action, restricted
):
    app, key, plan = fresh(tmp_path)
    state = studio.status(app.roots[key], plan)
    state.update(action=action, volume=8, revision_key="abc", phase="pilot")
    state["execution"]["subscription_only"] = restricted
    monkeypatch.setattr(studio, "status", lambda *_: state)
    monkeypatch.setattr(app, "launch", lambda *_: pytest.fail("Unexpected dispatch"))
    body = {"op": "terminal-command", "id": key, "action": action, "revision_key": "abc"}
    with pytest.raises(ValueError,match="terminal"):
        app.request({**body,"op":"start","confirm":"ONAY 8","credits_disabled":True})
    for confirm in (None, "ONAY 7", True):
        with pytest.raises(ValueError):
            app.request({**body, "confirm": confirm})
    body["confirm"] = "ONAY 8"
    if restricted and action in {"first", "run", "retry"}:
        for bad in (None, False, "true"):
            with pytest.raises(ValueError, match="kredi"):
                app.request({**body, "credits_disabled": bad})
        body["credits_disabled"] = True
    normal = app.request(body)
    tmux = app.request({**body,"tmux":True})
    assert normal["command"].startswith("bash -c ")
    assert tmux["command"].startswith("tmux new-session -s ")
    assert normal["key"]==tmux["key"] and app.job is None
    assert ("--subscription-only" in normal["command"]) == (
        restricted and action in {"first","run","retry"}
    )


def test_pipeline_stages_and_skips(tmp_path, monkeypatch):
    app, key, p = fresh(tmp_path)
    root = app.roots[key]
    art = root / "artifacts"
    folder = art / p.pilot

    def current():
        return studio.status(root, p)["action"]

    assert current() == "smoke"
    inputs = studio.digest(studio.collect_study_hashes(root))
    studio.save(art / "smoke.json", {"ready": True, "inputs": inputs})
    assert current() == "freeze"
    studio.save(folder / "freeze.lock.json", {})
    monkeypatch.setattr(
        studio, "load_or_verify_freeze", lambda *_: SimpleNamespace(docker_image_id="image")
    )
    assert current() == "anchors"
    studio.save(art / "studio-anchors.json", studio.digest([inputs, "image"]))
    assert current() == "anchor_review"  # A legacy flag alone cannot pass or retry.
    monkeypatch.setattr(studio, "review_anchors", lambda *_: {"state": "passed"})
    assert current() == "first"
    slots = [folder / "runs" / str(i) for i in range(p.costs["pilot"])]
    studio.save(slots[0] / "manifest.json", {"status": "infra_error"})
    assert current() == "retry"
    studio.save(slots[0] / "manifest.json", {"status": "completed"})
    assert current() == "run"
    for slot in slots:
        studio.save(slot / "manifest.json", {"status": "completed"})
    for kind in ("grade", "trace", "judge"):
        assert current() == kind
        for slot in slots:
            studio.save(slot / f"{kind}.json", {})
    assert current() == "human"
    studio.save(folder / "review/human-decisions.json", {})
    assert current() == "report"
    monkeypatch.setattr(studio, "receipt", lambda *_: "sealed")
    studio.save(folder / "studio-report.json", "sealed")
    assert current() == "check"
    studio.save(folder / "calibration.json", {})
    actions = {}
    monkeypatch.setattr(
        studio.approval,
        "history",
        lambda *_: ("id", {"one": {}}, actions, folder / "reviews", None, 0),
    )
    assert current() == "review"
    actions["one"] = "approve"
    assert current() == "freeze" and studio.status(root, p)["phase"] == "main"
    (root / "PROTOCOL.md").write_text("changed")
    assert current() == "drift"


def test_dispatch_uses_argv_and_rejects_any_other_command():
    assert studio.command("first", "main-v1") == [["run", "--study", "main-v1", "--limit", "1"]]
    assert "--resume" in studio.command("run", "pilot")[0]
    assert "--verify-references" in studio.command("check", "pilot")[0]
    with pytest.raises(ValueError):
        studio.command("delete", "main-v1")


def test_loopback_api(tmp_path):
    app, key, _ = fresh(tmp_path)
    try:
        http = studio.server(app, 0)
    except PermissionError:
        pytest.skip("Local sockets unavailable")
    thread = threading.Thread(target=http.serve_forever, daemon=True)
    thread.start()
    try:
        client = HTTPConnection("127.0.0.1", http.server_port, timeout=4)
        client.request("GET", "/")
        resp = client.getresponse()
        page = resp.read().decode()
        assert page.count("<script defer") == 1 and 'src="/studio.js"' in page
        token = re.search('name="studio" content="([^"]+)"', page)[1]
        client.request("GET", "/studio.js")
        bundle = client.getresponse()
        script = bundle.read().decode()
        assert bundle.status == 200 and "text/javascript" in bundle.headers["Content-Type"]
        assert script.index("function budgetView") < script.index("function route()")
        assert "function historyPage" in script
        assert "retrospective" not in script
        assert (
            resp.status == 200
            and "frame-ancestors 'none'" in resp.headers["Content-Security-Policy"]
        )
        headers = {
            "X-Studio": token,
            "Origin": f"http://127.0.0.1:{http.server_port}",
            "Content-Type": "application/json",
        }
        for extra in (
            {"Origin": "https://example.org"},
            {"X-Studio": "bad"},
            {"Host": "example.org"},
            {},
        ):
            client.request(
                "POST",
                "/api",
                json.dumps({"op": "detail", "id": key}),
                headers={**headers, **extra},
            )
            res = client.getresponse()
            assert res.status == (403 if extra else 200)
            res.read()
        client.close()
    finally:
        http.shutdown()
        http.server_close()
        thread.join()


def test_wizard_resume_incomplete_without_creating_study(tmp_path):
    app = studio.Studio(tmp_path)
    plan = example("sdd").model_dump()
    plan.update(topic="", profiles=[], task_ids=[])
    body = {"op": "save-plan", "step": 2, "plan": plan}
    app.request(body)
    again = studio.Studio(tmp_path)
    assert again.listings()["drafts"] == [{**plan, "wizard_step": 2}]
    with pytest.raises(ValueError):
        again.request({"op": "create", "plan": plan})
    with pytest.raises(ValueError):
        again.request({**body, "step": 6})
    with pytest.raises(ValueError):
        again.request({**body, "plan": {**plan, "judge": "unsupported"}})
    assert not again.roots


def test_freeze_requires_pricing_access_and_local_setup(tmp_path, monkeypatch):
    from evalcore import preflight, spending

    app, key, plan = fresh(tmp_path)
    root = app.roots[key]
    art = root / "artifacts"

    def prepare():
        inputs = studio.digest(studio.collect_study_hashes(root))
        studio.save(art / "smoke.json", {"ready": True, "inputs": inputs})
        state = studio.status(root, plan)
        return {"op": "start", "action": "freeze", "id": key, "revision_key": state["revision_key"]}

    old = prepare()
    with pytest.raises(ValueError, match="Maliyet"):
        app.request(old)
    cfg = spending.settings(root, plan)
    prior = cfg.fingerprint(plan)
    cfg.subscription_only = cfg.auto_wait = True
    cfg.jev_input_per_mtok = None
    cfg.jev = 0.02
    spending.install(root, plan, cfg, prior)
    body = prepare()
    with pytest.raises(ValueError, match="Durum"):
        app.request(old)
    with pytest.raises(ValueError, match="erişimini"):
        app.request(body)
    body["access_checked"] = True
    row = {"cli": "missing", "volume": "registered"}
    monkeypatch.setattr(
        preflight, "dashboard", lambda *_: {"issue": None, "providers": {"claude": row}}
    )
    with pytest.raises(ValueError, match="kurulumu"):
        app.request(body)
    row["cli"] = "present"
    monkeypatch.setattr(app, "launch", lambda job, operation: job)
    assert app.request(body)["action"] == "freeze"
    assert studio.action_cost(root, plan, "pilot", "anchors", 16) == {"usd": 0.32}
    assert not (art / plan.pilot).exists()
