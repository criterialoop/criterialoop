"""Independent synthetic examples for the two-pass pre-pilot gate."""

import hashlib
import json

import pytest

from evalcore import approval, judge, runner, studio
from evalcore.anchor_check import review_anchors
from evalcore.cli import main
from evalcore.research import create, example


def command(capsys, *args, code):
    capsys.readouterr()
    with pytest.raises(SystemExit) as result:
        main(["calibrate-anchors", *args])
    assert result.value.code == code
    return json.loads(capsys.readouterr().out)


@pytest.fixture
def study(tmp_path, monkeypatch):
    plan = example("verifier", judge="jev-1.14.0")
    plan.task_ids = ["keys"]
    root = tmp_path / "study"
    create(plan, root, tmp_path)
    monkeypatch.chdir(root)
    monkeypatch.setattr(runner, "docker_image_id", lambda _: "fixture")
    monkeypatch.setattr(judge, "typesafe_api_key", lambda _: pytest.fail("Key access"))
    monkeypatch.setattr(judge, "_call_jev_api", lambda *_: pytest.fail("Network access"))
    studio.save(
        root / "artifacts/smoke.json",
        {
            "ready": True,
            "image": "fixture",
            "inputs": approval.digest(runner.collect_study_hashes(root)),
        },
    )
    runner.freeze_study(root, plan.pilot)
    return root, plan


def snapshot(root):
    return {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in root.rglob("*") if p.is_file()}


@pytest.fixture
def recorded(study, monkeypatch, capsys):
    root, plan = study
    before = snapshot(root)
    assert command(capsys, "--offline", code=2)["state"] == "pending"
    assert snapshot(root) == before
    order = []

    def fake(endpoint, key, payload):
        (q,) = payload["questions"].values()
        order.append(list(q["criteria"]))
        label = "fail" if len(order) <= 4 else "pass"
        return {
            "model": plan.judge,
            "usage": {"input_tokens": 10, "output_tokens": 2},
            "answers": {
                "comment_accuracy": {
                    "choice": label,
                    "type": "choice",
                    "confidence": 0.6,
                    "probabilities": {label: 0.8, "pass" if label == "fail" else "fail": 0.2},
                }
            },
        }

    with monkeypatch.context() as m:
        m.setattr(judge, "typesafe_api_key", lambda _: "fixture")
        m.setattr(judge, "_call_jev_api", fake)
        assert command(capsys, code=0)["state"] == "passed"
    assert order == [["pass", "fail"], ["fail", "pass"]] * 4
    return root, plan


def compare(root, plan, capsys, status, code):
    before = snapshot(root)
    saved = command(capsys, "--offline", code=code)
    assert saved["state"] == status
    assert command(capsys, code=code) == saved
    state = studio.status(root, plan)
    assert state["anchor_check"] == saved
    if status == "passed":
        assert state["action"] == "first"
    else:
        assert state["action"] == "anchor_review" and not state["paid"]
        with pytest.raises(ValueError, match="kalibrasyonu"):
            runner.run_study(root, plan.pilot, skip_auth_check=True)
        with pytest.raises(ValueError, match="kalibrasyonu"):
            main(["judge", "--study", plan.pilot])
        with pytest.raises(ValueError):
            studio.command(state["action"], plan.pilot)
    assert snapshot(root) == before
    return saved


def test_exact_threshold_and_no_repeat(recorded, capsys):
    root, plan = recorded
    report = compare(root, plan, capsys, "passed", 0)
    assert report["responses"] == 8
    assert report["diagnostics"] == {
        "examples": 4,
        "passed_examples": 4,
        "valid_choices": 8,
        "correct_choices": 8,
        "below_threshold": 0,
        "complete_pairs": 4,
        "consistent_pairs": 4,
    }
    with pytest.raises(ValueError, match="offline"):
        judge.calibrate_task_anchors(root, force=True)
    assert all(not row["issues"] for row in report["items"])
    for flags in (["--force"], ["--offline", "--force"], ["--task", "keys"]):
        with pytest.raises(SystemExit) as code:
            main(["calibrate-anchors", *flags])
        assert code.value.code == 2


@pytest.mark.parametrize(
    ("label", "prob", "issues"),
    [
        ("pass", 0.79, ["low_probability"]),
        ("fail", 0.95, ["disagreement", "wrong_choice"]),
        ("fail", 0.75, ["disagreement", "low_probability", "wrong_choice"]),
        ("pass", True, ["invalid"]),
        ("pass", 1.001, ["invalid"]),
        ("pass", -0.01, ["invalid"]),
        ("pass", None, ["invalid"]),
        ("partial", 1, ["invalid"]),
    ],
)
def test_sealed_answers(recorded, capsys, label, prob, issues):
    root, plan = recorded
    folder = root / "artifacts/anchor-calibration/keys"
    for number in (1, 2):
        prefix = f"good_1.pass{number}"
        path = folder / f"{prefix}.response.json"
        data = json.loads(path.read_text())
        answer = data["answers"]["comment_accuracy"]
        if number == 1:
            answer.update(probabilities={"pass": 0.99, "fail": 0.01}, confidence=0.98)
        else:
            other = "fail" if label == "pass" else "pass"
            valid = type(prob) in (int, float) and 0 <= prob <= 1
            answer.update(
                choice=label,
                confidence=2 * prob - 1 if valid else 1.0,
                probabilities={label: prob, other: 1 - prob if valid else 0},
            )
        path.write_text(json.dumps(data))
        seal = folder / f"{prefix}.sha256"
        seal.write_text(
            seal.read_text().split()[0] + " " + hashlib.sha256(path.read_bytes()).hexdigest()
        )
    status, code = ("invalid", 2) if "invalid" in issues else ("failed", 1)
    result = compare(root, plan, capsys, status, code)
    assert [row["issues"] for row in result["items"] if row["issues"]] == [issues]
    stats = result["diagnostics"]
    assert stats["passed_examples"] == 3
    assert stats["valid_choices"] == 8 - int("invalid" in issues)
    assert stats["below_threshold"] == int("low_probability" in issues)
    assert stats["consistent_pairs"] == 4 - int(bool({"invalid", "disagreement"} & set(issues)))


@pytest.mark.parametrize("fault", ["order", "seal", "missing", "broken"])
def test_broken_evidence(recorded, capsys, fault):
    root, plan = recorded
    folder = root / "artifacts/anchor-calibration/keys"
    if fault == "order":
        # The old sorted-key hash stays unchanged even if both passes use the same order.
        (folder / "bad_2.pass2.request.json").write_bytes(
            (folder / "bad_2.pass1.request.json").read_bytes()
        )
    elif fault == "missing":
        (folder / "bad_2.pass2.response.json").unlink()
    elif fault == "seal":
        (folder / "bad_2.pass2.sha256").write_text("broken")
    else:
        (folder / "bad_2.pass2.request.json").write_text("{")
    compare(root, plan, capsys, "incomplete" if fault == "missing" else "invalid", 2)


def test_first_dispatch_failed_before_cache(study, monkeypatch, capsys):
    root, plan = study

    def interrupt(*_):
        raise ConnectionError("fixture")

    with monkeypatch.context() as m:
        m.setattr(judge, "typesafe_api_key", lambda _: "fixture")
        m.setattr(judge, "_call_jev_api", interrupt)
        assert command(capsys, code=2)["state"] == "invalid"
    compare(root, plan, capsys, "incomplete", 2)


def test_drift_cannot_turn_a_wrong_choice_into_a_pass(recorded, capsys):
    root, plan = recorded
    (root / "tasks/keys/anchors/bad_1/expected.yaml").write_text("expected: {}")
    assert command(capsys, "--offline", code=2)["state"] == "invalid"
    assert studio.status(root, plan)["action"] == "drift"
    with pytest.raises(ValueError, match="drifted"):
        runner.run_study(root, plan.pilot, skip_auth_check=True)


def test_disabled_has_no_artifacts(tmp_path, monkeypatch, capsys):
    root = tmp_path / "study"
    create(example("verifier"), root, tmp_path)
    monkeypatch.chdir(root)
    monkeypatch.setattr(judge, "typesafe_api_key", lambda _: pytest.fail("Key access"))
    assert (
        command(capsys, "--offline", code=0)
        == review_anchors(root)
        == {"state": "disabled", "items": []}
    )
    assert not (root / "artifacts").exists()
