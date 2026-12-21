"""Offline Studio history, privacy and restore boundaries."""

import json

import pytest

from evalcore import casebank, studio, studio_backup
from evalcore.research import example


def export(app):
    return app.request({"op": "backup"})["text"]


def preview(app, text):
    return app.request({"op": "preview-restore", "text": text})


def restore(app, text, result, confirm="restore"):
    return app.request(
        {"op": "restore", "text": text, "token": result["token"], "confirm": confirm}
    )


def test_portable_history_has_no_execution_authority(tmp_path, monkeypatch):
    src = studio.Studio(tmp_path / "one")
    dest = studio.Studio(tmp_path / "two")
    p = example("sdd")
    key = src.build(p.model_dump())["id"]
    root = src.roots[key]
    src.request(
        {"op": "save-plan", "step": 2, "plan": {**p.model_dump(), "task_ids": [], "topic": ""}}
    )
    src.bank.save({"parent": 0, "case": casebank.seed("dates", True).model_dump()})
    pilot = root / "artifacts" / p.pilot
    studio.save(
        pilot / "reviews/000001.json",
        {
            "decision": {
                "report": "nonportable-binding",
                "task": "dates",
                "reviewer": "Test",
                "reason": "Synthetic decision",
                "utc": "2026-01-01",
                "action": "approve",
            }
        },
    )
    studio.save(
        pilot / "review/human-decisions.json",
        {"nonportable-binding": {"decision": "pass", "note": "Checked"}},
    )
    (pilot / "RAPOR.md").write_text("# Local summary")
    (root / ".env").write_text("SECRET=do-not-export")
    (pilot / "response.json").write_text("do-not-export")
    other = studio.Studio(tmp_path / "outside")
    ext = other.build({**p.model_dump(), "topic": "External research"})["id"]
    src.register(other.roots[ext])
    monkeypatch.setattr(studio.Studio, "launch", lambda *_: pytest.fail("Unexpected job"))
    text = export(src)
    for value in ("do-not-export", "External research", str(tmp_path), "nonportable-binding"):
        assert value not in text
    result = preview(dest, text)
    assert result["new"] == {"cases": 1, "drafts": 1, "studies": 1}
    assert not list(dest.workspace.iterdir())
    restore(dest, text, result)
    again = studio.Studio(dest.workspace)
    listing = again.listings()
    assert listing["drafts"][0]["wizard_step"] == 2
    assert not again.roots and not listing["items"]
    assert not again.bank.summary()[0]["verified"]
    (row,) = again.request({"op": "history"})["restored"]
    snap = again.request({"op": "snapshot", "id": row["id"]})
    assert snap["pilot"]["reports"]["RAPOR.md"] == "# Local summary"
    assert snap["pilot"]["assessments"][0]["note"] == "Checked"
    assert snap["decisions"][0]["reason"] == "Synthetic decision"
    with pytest.raises(ValueError):
        again.request({"op": "start", "id": row["id"]})
    assert preview(again, text)["skipped"] == 3
    assert json.loads(export(again)) == json.loads(text)


def test_conflicts_are_separate_and_repeatable(tmp_path):
    src, dest = (studio.Studio(tmp_path / name) for name in ("a", "b"))
    for app, title in ((src, "Incoming"), (dest, "Local")):
        case = casebank.seed("keys", True)
        case.title = title
        row = app.bank.save({"case": case.model_dump(), "parent": 0})
        plan = {**example("sdd").model_dump(), "topic": title}
        app.build(plan)
        app.request(
            {
                "op": "save-plan",
                "step": 3,
                "plan": {**plan, "package": "cases-tr", "task_ids": [row["id"]]},
            }
        )
    text = export(src)
    before = export(dest)
    result = preview(dest, text)
    assert result["conflicts"] == 3
    with pytest.raises(ValueError):
        restore(dest, text, result)
    assert export(dest) == before
    restore(dest, text, result, "copy")
    assert preview(dest, text)["skipped"] == 3
    assert len(dest.roots) == 1
    assert dest.listings()["items"][0]["title"] == "Local"
    assert len(dest.request({"op": "history"})["restored"]) == 1
    for draft in dest.listings()["drafts"]:
        assert dest.bank.get(draft["task_ids"][0])["case"]["title"] == draft["topic"]


@pytest.mark.parametrize(
    "value",
    [
        "API_KEY=private-test",
        "Bearer synthetic-example",
        "refresh_token: secret-test",
        "Cookie: session=synthetic",
        "sk-proj-synthetic-example",
        "/home/test/research/data",
        r"C:\Users\sample\test",
        "-----BEGIN PRIVATE KEY-----",
    ],
)
def test_secret_in_report_blocks_export_without_echo(tmp_path, value):
    app = studio.Studio(tmp_path)
    p = example("verifier")
    root = app.roots[app.build(p.model_dump())["id"]]
    folder = root / "artifacts" / p.main
    folder.mkdir(parents=True)
    (folder / "REPORT.md").write_text(value)
    with pytest.raises(ValueError, match="gizli bilgi") as exc:
        export(app)
    assert value not in str(exc.value)


def test_invalid_input_and_stale_previews_write_nothing(tmp_path):
    src, dest = (studio.Studio(tmp_path / name) for name in ("a", "b"))
    p = example("verifier").model_dump()
    src.build(p)
    text = export(src)
    payload = json.loads(text)
    data = payload["contents"]
    data["studies"][0]["main"]["reports"]["../../outside"] = "bad"
    for broken in (
        "{",
        text + "!",
        json.dumps({**payload, "version": 2}),
        json.dumps(studio_backup.package(data)),
        text.replace("verifier", "tampered"),
    ):
        with pytest.raises(ValueError):
            preview(dest, broken)
    assert not list(dest.workspace.iterdir())
    result = preview(dest, text)
    dest.request({"op": "save-plan", "plan": p})
    with pytest.raises(ValueError, match="değişti"):
        restore(dest, text, result)
    assert not dest.request({"op": "history"})["restored"]


def test_symlink_and_interrupted_restore(tmp_path, monkeypatch):
    src, dest = (studio.Studio(tmp_path / name) for name in ("a", "b"))
    p = example("sdd").model_dump()
    src.build(p)
    src.request({"op": "save-plan", "plan": p})
    text = export(src)
    target = dest.workspace / ".history"
    target.symlink_to(src.workspace, target_is_directory=True)
    with pytest.raises(ValueError):
        preview(dest, text)
    target.unlink()
    result = preview(dest, text)
    link = studio_backup.os.link

    def fail_second(path, out):
        if out.parent.name == ".designs":
            raise OSError("synthetic failure")
        link(path, out)

    monkeypatch.setattr(studio_backup.os, "link", fail_second)
    with pytest.raises(ValueError):
        restore(dest, text, result)
    assert not dest.request({"op": "history"})["restored"]
    assert not dest.listings()["drafts"]
