"""Only use synthetic fixtures and offline Docker jobs."""

import json
import os
from types import SimpleNamespace

import pytest
import yaml

from evalcore import approval, casebank
from evalcore.research import example
from evalcore.sdd import stage_instructions
from evalcore.studio import Studio


def saved(app, case, parent=0):
    return app.request({"op": "case-save", "parent": parent, "case": case.model_dump()})


def plan(row, language="tr"):
    p = example("sdd" if row["case"]["sdd"] else "verifier", judge="jev-1.14.0")
    p.name += "-" + language
    p.package = "cases-" + language
    p.task_ids = [row["id"]]
    return p.model_dump()


@pytest.mark.parametrize("sdd", [True, False])
@pytest.mark.parametrize("key", ["dates", "keys"])
def test_seed_public_private_separation(tmp_path, key, sdd):
    c = casebank.seed(key, sdd)
    casebank.write_task(tmp_path, key, c, "tr", "v1")
    files = {x.name for x in (tmp_path / "starter").iterdir()}
    assert files == {"main.py", "examples.json"}
    assert c.tr == (tmp_path / "prompt.md").read_text().strip()
    assert (tmp_path / "change.md").exists() == sdd
    assert len(json.loads((tmp_path / "starter/examples.json").read_text())) == 2
    private = json.loads((tmp_path / "grader/cases.json").read_text())
    assert private["command"] == ["python3", "main.py"]
    assert sum(x["id"].startswith("change_") for x in private["cases"]) == 2 * sdd
    assert len(private["cases"]) == 4 + 2 * sdd
    assert len(list((tmp_path / "anchors").glob("*/expected.yaml"))) == 4
    assert "Kod yazmadan" in stage_instructions(tmp_path)[0]
    assert "Before writing" in stage_instructions(tmp_path / "none")[0]


def test_draft_versions_conflicts_and_integrity(tmp_path, monkeypatch):
    app = Studio(tmp_path)
    c = casebank.seed("keys", True)
    assert len(app.request({"op": "cases"})["leads"]) == 15
    c.problem = ""
    r = saved(app, c)
    assert not app.bank.catalog()
    with pytest.raises(ValueError):
        app.bank.verify(r["id"])
    with pytest.raises(ValueError):
        saved(app, c)
    with pytest.raises(ValueError):
        app.bank.get("../keys_v1")
    c.problem = "Corrected"
    newer = saved(app, c, 1)
    assert app.bank.get(r["id"])["case"]["problem"] == ""
    assert newer["version"] == 2
    monkeypatch.setattr(casebank, "verify_case", lambda _: {"image": "test"})
    app.bank.verify(newer["id"])
    with pytest.raises(ValueError):
        app.build(plan(r))
    proof = app.bank.file(newer["id"], True)
    proof.write_text(proof.read_text().replace('"test"', '"other"'))
    with pytest.raises(ValueError):
        app.bank.catalog()
    file = app.bank.file(r["id"])
    file.write_text(file.read_text().replace("keys_v1", "else_v1"))
    with pytest.raises(ValueError):
        app.bank.get(r["id"])


@pytest.mark.parametrize(
    "problem",
    [
        "url",
        "gate",
        "leak",
        "json",
        "bad",
        "labels",
        "langs",
        "ids",
        "duplicated",
        "anchor",
        "nan",
        "source",
    ],
)
def test_reject_before_docker(problem):
    c = casebank.seed("keys", True)
    if problem == "url":
        c.sources[0].url = "file:///etc/hosts"
    if problem == "gate":
        c.checks[2].gate = "G2"
    if problem == "leak":
        c.checks[2].sample = c.checks[0].sample
    if problem == "json":
        c.checks[0].sample = '{"a":1,"a":2}'
    if problem == "bad":
        c.failures[0] = "example1"
    if problem == "labels":
        c.criteria[0].labels[-1] = "pass"
    if problem == "langs":
        c.tr_change = ""
    if problem == "ids":
        c.checks[1].id = "../test"
    if problem == "duplicated":
        c.refs[1] = c.refs[0]
    if problem == "anchor":
        c.anchors[1] = c.refs[0]
    if problem == "nan":
        c.checks[1].expected = "NaN"
    if problem == "source":
        c.sources = []
    with pytest.raises(ValueError):
        c.validate_ready()


def test_no_custom_commands_and_crash_is_not_success(tmp_path, monkeypatch):
    c = casebank.seed("dates", False)
    monkeypatch.setattr(casebank, "docker_image_id", lambda *_: "frozen")

    def crash(image, mount, argv, stdin):
        assert (
            image == "frozen"
            and argv == ["python3", "main.py"]
            and mount[-1].endswith(":/input:ro")
        )
        return SimpleNamespace(returncode=1, stdout="")

    monkeypatch.setattr(casebank, "_run", crash)
    with pytest.raises(ValueError, match="program hatası"):
        casebank.verify_case(c)


def test_copy_language_and_frozen_inputs(tmp_path, monkeypatch):
    app = Studio(tmp_path)
    monkeypatch.setattr(casebank, "verify_case", lambda _: {"image": "test"})
    c = casebank.seed("dates", True)
    c.refs[0] += "\n# private reference"
    c.anchors[0] = c.refs[0] + "\n# private anchor"
    r = saved(app, c)
    app.bank.verify(r["id"])
    first = app.build(plan(r))
    en = app.build(plan(r, "en"))
    trroot = app.roots[first["id"]]
    folder = trroot / "tasks" / r["id"]
    other = app.roots[en["id"]] / "tasks" / r["id"]
    assert c.sources[0].url in (trroot / "SOURCES.md").read_text()
    assert c.en == (other / "prompt.md").read_text().strip()
    assert c.en not in (folder / "prompt.md").read_text()
    for name in ["grader/cases.json", "starter/main.py", "reference/gold/main.py", "task.yaml"]:
        assert (other / name).read_bytes() == (folder / name).read_bytes()
    assert "private anchor" in (folder / "anchors/good_1/overlay/main.py").read_text()
    pub = json.dumps(app.listings())
    assert "private reference" not in pub and "private anchor" not in pub
    assert "private anchor" not in (folder / "starter/main.py").read_text()
    assert approval.plan_for(trroot).design.families == {r["id"]: c.family}
    assert yaml.safe_load((folder / "provenance.yaml").read_text())["version"] == r["digest"]
    newer = saved(app, c, 1)
    app.bank.verify(newer["id"])
    for override in [{"questions": {r["id"]: "unverified"}}, {"task_ids": [r["id"], newer["id"]]}]:
        with pytest.raises(ValueError):
            app.build({**plan(r), "name": "other", **override})
    assert not (tmp_path / "other-v1").exists()


@pytest.mark.skipif(os.getenv("EVALCORE_DOCKER_SMOKE") != "1", reason="Local Docker only")
def test_offline_case_to_real_smoke(tmp_path):
    app = Studio(tmp_path)
    c = casebank.seed("dates", False)
    r = saved(app, c)
    app.bank.verify(r["id"])
    proof = app.bank.proof(r)
    assert proof["tests"] == 6 and len(proof["outcomes"]) == 8
    key = app.build(plan(r))["id"]
    result = approval.smoke(app.roots[key])
    assert result["ready"] and result["dry_anchors"] == 4


@pytest.mark.skipif(os.getenv("EVALCORE_DOCKER_SMOKE") != "1", reason="Local Docker only")
def test_independent_quality_anchors(tmp_path):
    app = Studio(tmp_path)
    c = casebank.seed("dates", True)
    row = saved(app, c)
    app.bank.verify(row["id"])

    def settings(r):
        return {**plan(r), "scoring": "requirements", "functional_pilot": True}

    with pytest.raises(ValueError, match="dört Jev"):
        app.build(settings(row))
    for i in (0, 1):
        c.anchors[2 + i] = "# Sort all items in descending order.\n" + c.refs[i]
    corrected = saved(app, c, 1)
    app.bank.verify(corrected["id"])
    root = app.roots[app.build(settings(corrected))["id"]]
    check = approval.smoke(root)
    examples = [t for t in check["checks"] if t["case"].startswith("quality/")]
    assert len(examples) == 4 and all(not t["failed_checks"] for t in examples)
    assert sum(bool(t["failed_checks"]) for t in check["checks"]) == 2
