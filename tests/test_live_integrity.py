"""No real agents, credentials, or judge calls. Docker smoke is explicitly opt-in."""

import json
import os
import shutil
from datetime import UTC, datetime

import pytest

from evalcore.adapters.registry import get_adapter
from evalcore.evidence import load_result, regular_tree, save_result, seal, verify
from evalcore.grading import isolated_grade
from evalcore.runner import collect_study_hashes, freeze_study, load_or_verify_freeze
from evalcore.sandbox import docker_image_id, stage_workspace
from evalcore.scaffold import init_experiment
from evalcore.schemas import GateResults, MatrixRow, RunManifest, ScoreCard
from evalcore.scoring import check_calibration_gate, compute_pass_at_1, compute_pass_pow_k


def card(i, **changes):
    return ScoreCard(
        run_id=f"r{i}",
        study_id="s",
        task_id="T1",
        condition="A",
        model="agent",
        repeat=i,
        gates=GateResults(),
        status="completed",
        passed=True,
        product_score=7,
    ).model_copy(update=changes)


def test_exact_repetition_denominator_and_failure_status():
    full = [card(i) for i in range(1, 5)]
    short = [card(i, task_id="T2") for i in range(1, 4)]
    data = [*full, *short, card(4, task_id="T2", status="infra_error")]
    result = compute_pass_pow_k(data)
    assert (result["consistent_cells"], result["total_cells"], result["incomplete_cells"]) == (
        1,
        1,
        1,
    )
    assert compute_pass_pow_k(short)["cell_consistency_rate"] is None
    assert compute_pass_at_1([card(1, status="infra_error")]) is None
    assert compute_pass_at_1([card(1, status="timeout"), card(2)]) == 0.5
    with pytest.raises(ValueError):
        compute_pass_pow_k([*short, card(3, task_id="T2")])
    for field in ("provider", "model", "condition", "execution_mode", "effort", "study_id"):
        assert not compute_pass_pow_k([*full[:3], card(4, **{field: "other"})])["consistent_cells"]


def test_empty_pooled_and_capped_calibration_cannot_pass():
    assert not check_calibration_gate([])["ok"]
    high = [card(i, product_score=10) for i in range(1, 5)]
    low = [
        card(i, provider="other", product_score=5, gate_capped=True, passed=False)
        for i in range(1, 5)
    ]
    gate = check_calibration_gate(high + low)
    assert not gate["ok"]
    assert {r["decision"] for r in gate["tasks"]} == {"CEILING_REJECT", "FLOOR_WARN"}
    assert check_calibration_gate(
        [card(1, passed=False, product_score=5), card(2, product_score=8)]
    )["ok"]


def test_freeze_tracks_hidden_inputs_and_weekly_extensions(tmp_path):
    root = init_experiment("week", target_dir=tmp_path / "week", template="hooks")
    for rel in [
        "tasks/T1-example/starter/.env.prod.fixture",
        "injectors/plugin.py",
        "calibration_report.py",
    ]:
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("example")
        assert rel in collect_study_hashes(root)
    lock = freeze_study(root, "main-v1", allow_missing_image=True)
    assert load_or_verify_freeze(root, "main-v1") == lock
    p.write_text("changed")
    with pytest.raises(ValueError, match="drifted"):
        load_or_verify_freeze(root, "main-v1")


def make_manifest(image=None):
    row = MatrixRow(
        study_id="smoke",
        run_id="r1",
        phase="main",
        task_id="T1-example",
        condition="A",
        model="stub",
        provider="codex",
        repeat=1,
    )
    return RunManifest(
        study_id="smoke",
        run_id="r1",
        attempt_id="a1",
        row=row,
        status="completed",
        started_utc=datetime.now(UTC),
        docker_image_id=image,
    )


@pytest.mark.parametrize(
    "change", ["capture", "workspace_final", "deliverables", "link", "manifest", "grade"]
)
def test_evidence_rejects_drift(tmp_path, change):
    slot = tmp_path / "r1"
    attempt = slot / "attempts/a1"
    for sub in ["capture", "workspace_final", "deliverables"]:
        (attempt / sub).mkdir(parents=True)
        (slot / sub).symlink_to(attempt / sub)
    (slot / "capture/session.jsonl").write_text("{}")
    manifest = make_manifest()
    seal(attempt, manifest)
    (slot / "manifest.json").write_text(manifest.model_dump_json())
    save_result(slot, "grade", "{}")
    verify(slot, manifest)
    assert load_result(slot, "grade", manifest) == b"{}"
    if change == "manifest":
        manifest.status = "infra_error"
    elif change == "link":
        (slot / "capture").unlink()
        (slot / "capture").symlink_to(slot / "deliverables")
    elif change == "grade":
        (slot / "grade.json").write_text("modified")
        with pytest.raises(ValueError):
            load_result(slot, "grade", manifest)
        return
    else:
        (slot / change / "extra").write_text("added")
    with pytest.raises(ValueError):
        verify(slot, manifest)


def test_symlinks_never_enter_snapshot(tmp_path):
    (tmp_path / "candidate").mkdir()
    (tmp_path / "candidate/file").symlink_to(tmp_path / "outside")
    with pytest.raises(ValueError, match="Unsafe"):
        regular_tree(tmp_path / "candidate")


docker = pytest.mark.skipif(
    os.environ.get("EVALCORE_DOCKER_SMOKE") != "1", reason="opt-in offline Docker smoke"
)


@docker
def test_private_cases_and_legacy_container(tmp_path, monkeypatch):
    root = init_experiment("week", target_dir=tmp_path / "week", template="hooks")
    image = docker_image_id("evalcore-base:latest")
    assert image
    manifest = make_manifest(image)
    attempt = tmp_path / "attempt"
    task = root / "tasks/T1-example"
    ws = attempt / "workspace_final"
    shutil.copytree(task / "reference/gold", ws)
    (attempt / "deliverables").mkdir()
    (attempt / "capture").mkdir()
    (attempt / "capture/session.jsonl").write_text("{}")
    assert isolated_grade(task, attempt, manifest).gates.all_passed
    (ws / "main.py").write_text("""
import os,sys
from pathlib import Path
assert os.getuid()!=0
import socket,errno
assert not any(row.split()[1]=='00000000' for row in Path('/proc/net/route').read_text().splitlines()[1:])
with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as sock:
    assert sock.connect_ex(('192.0.2.1',9))==errno.ENETUNREACH
assert not any(Path(p).exists() for p in ['/grader','/control/prompt.txt','/var/run/docker.sock','/input/capture','/input/workspace/expected.yaml','/credentials'])
assert not os.environ.get('TYPESAFE_API_KEY')
Path('scratch').write_text('one shot')
print(sys.stdin.read().upper())
""")
    (ws / "expected.yaml").unlink(missing_ok=True)
    cases = [
        {
            "gate": gate,
            "id": gate,
            "dimension": "correctness_completeness",
            "stdin": "demo",
            "stdout": "DEMO\n",
        }
        for gate in GateResults.model_fields
    ]
    cases[1]["stdout"] = "WRONG"
    (task / "grader/cases.json").write_text(
        json.dumps({"command": ["python3", "main.py"], "cases": cases})
    )
    from evalcore import grading

    invoke = grading._run

    def checked(*args):
        proc = invoke(*args)
        assert proc.returncode == 0, proc.stderr
        assert proc.stdout == "DEMO\n", repr(proc.stdout)
        return proc

    monkeypatch.setattr(grading, "_run", checked)
    result = isolated_grade(task, attempt, manifest)
    assert [c.passed for c in result.checks] == [True, False, True]
    assert not result.gates.all_passed
    assert not (ws / "scratch").exists()


@docker
@pytest.mark.parametrize("provider", ["claude", "codex"])
def test_agent_mounts_and_host_capture(tmp_path, monkeypatch, provider):
    root = init_experiment("week", target_dir=tmp_path / "week", template="hooks")
    monkeypatch.setenv("EVALCORE_DOCKER_IMAGE", "evalcore-base:latest")
    lock = freeze_study(root, "main-v1")
    row = next(r for r in lock.matrix if r.provider == provider and r.condition == "A")
    monkeypatch.setattr("evalcore.sandbox.read_credential", lambda *args: b'{"test":true}')
    from evalcore.sandbox import container_limits

    monkeypatch.setattr(
        "evalcore.sandbox.container_limits", lambda: [*container_limits(), "--network=none"]
    )
    command = """set -eu
for mode in -c -lc; do
    /bin/bash "$mode" 'set -e
        for name in python python3; do
            test "$(command -v "$name")" = "/opt/evalcore-py/bin/$name"
            "$name" -c "import sys, pytest; print(sys.prefix)" | grep -qx /opt/evalcore-py
        done'
done
test ! -e /codex-auth-sync
test ! -e /claude-auth-sync
test ! -e /capture/prompt.txt
test ! -e /capture/command.json
test ! -e /workspace/grader
test ! -e /workspace/../artifacts
test "$(cat)" = "demo"
echo forged >/capture/session.jsonl
echo changed > note.txt
echo '{"type":"result","subtype":"success"}'
"""
    monkeypatch.setattr(get_adapter(provider), "build_command", lambda ctx: ["bash", "-c", command])
    cap = tmp_path / "capture"
    with stage_workspace(root, row, tmp_path / "job") as staged:
        res = staged.run_step(turn_index=1, prompt_text="demo", step_capture_dir=cap)
        assert res.exit_code == 0, res.stderr_text
        assert json.loads(res.session_jsonl.read_text())["type"] == "result"
        staged.finalize(
            deliverables_dir=tmp_path / "out",
            snapshot_dir=tmp_path / "ws",
            patch_out_path=cap / "workspace.patch",
        )
        assert (tmp_path / "out/note.txt").read_text().strip() == "changed"


def test_credential_reader_uses_one_file_on_an_offline_volume(monkeypatch):
    from subprocess import CompletedProcess

    from evalcore.sandbox import read_credential

    def fake_read(args, **kwargs):
        assert "--network=none" in args and "fixture:/credentials:ro" in args
        assert args[-1] == "/credentials/.credentials.json"
        assert "/workspace" not in " ".join(args)
        return CompletedProcess(args, 0, stdout=b"synthetic")

    monkeypatch.setattr("evalcore.sandbox.subprocess.run", fake_read)
    assert read_credential("image", "fixture", "claude") == b"synthetic"
    with pytest.raises(ValueError):
        read_credential("image", "/home", "codex")


def test_tdd_contradiction_stops_live_grade(tmp_path, monkeypatch):
    from subprocess import CompletedProcess

    from evalcore import grading

    task = tmp_path / "task"
    (task / "grader").mkdir(parents=True)
    (task / "grader/grade.py").write_text("raise AssertionError('must not run on host')")
    (task / "starter").mkdir()
    for name in ("workspace_final", "deliverables", "capture"):
        (tmp_path / name).mkdir()
    events = []
    for ident, command, output in [
        ("t", "cat > tests/test_demo.py <<EOF\nassert f()==1\nEOF\npytest", "1 failed"),
        ("s", "python - <<EOF\nopen('src/a.py','w').write(s)\nEOF\npytest", "1 passed"),
    ]:
        events.extend(
            [
                {
                    "type": "assistant",
                    "message": {
                        "content": [
                            {
                                "type": "tool_use",
                                "id": ident,
                                "name": "Bash",
                                "input": {"command": command},
                            }
                        ]
                    },
                },
                {
                    "type": "user",
                    "message": {
                        "content": [
                            {"type": "tool_result", "tool_use_id": ident, "content": output}
                        ]
                    },
                },
            ]
        )
    (tmp_path / "capture/session.jsonl").write_text("\n".join(map(json.dumps, events)))
    grade = {
        "run_id": "r1",
        "task_id": "T1-example",
        "checks": [
            {"id": "tdd_red_before_green_order", "passed": False, "dimension": "test_tdd_quality"}
        ],
    }
    monkeypatch.setattr(
        grading, "_run", lambda *args: CompletedProcess([], 0, stdout=json.dumps(grade))
    )
    with pytest.raises(ValueError, match="TDD evidence"):
        grading.isolated_grade(task, tmp_path, make_manifest("image"))


@docker
def test_offline_pipeline_with_resume(tmp_path, monkeypatch, capsys):
    from evalcore.audit import audit_archive
    from evalcore.cli import main
    from evalcore.reporting import generate_reports
    from evalcore.runner import grade_study, run_study, trace_study
    from evalcore.sandbox import container_limits

    root = init_experiment("pipeline", target_dir=tmp_path / "pipeline", template="hooks")
    study = "calibration-v1"
    monkeypatch.chdir(root)
    monkeypatch.setenv("EVALCORE_DOCKER_IMAGE", "evalcore-base:latest")
    monkeypatch.setattr("evalcore.sandbox.read_credential", lambda *args: b'{"test":true}')
    monkeypatch.setattr(
        "evalcore.sandbox.container_limits", lambda: [*container_limits(), "--network=none"]
    )
    monkeypatch.setattr("evalcore.scheduler.notifier.WebhookNotifier.notify", lambda *a, **k: True)
    agent = get_adapter("claude")
    script = """set -eu
echo "def normalize_slug(text): return 'placeholder'" >slugger.py
echo '{"type":"result","subtype":"success","is_error":false}'
"""
    monkeypatch.setattr(agent, "build_command", lambda ctx: ["bash", "-c", script])
    monkeypatch.setattr("evalcore.judge.typesafe_api_key", lambda root: "fixture")

    def synthetic(endpoint, key, payload):
        return {
            "model": payload["model"],
            "answers": {
                q: {
                    "choice": "pass",
                    "confidence": 1.0,
                    "probabilities": {"pass": 1.0, "fail": 0.0},
                }
                for q in payload["questions"]
            },
        }

    monkeypatch.setattr("evalcore.judge._call_jev_api", synthetic)
    freeze_study(root, study)
    assert run_study(root, study, limit=1, skip_auth_check=True)["completed"] == 1
    assert run_study(root, study, skip_auth_check=True)["completed"] == 2
    assert grade_study(root, study) == 2
    assert trace_study(root, study) == 2
    with pytest.raises(SystemExit) as status:
        main(["judge", "--study", study])
    assert status.value.code == 0
    generate_reports(root, study)
    directory = root / "artifacts" / study
    assert len(list(directory.glob("runs/*/attempts/*"))) == 2
    assert audit_archive(directory)["valid"] == 2
    capsys.readouterr()
    with pytest.raises(SystemExit) as status:
        main(["check-calibration", "--study", study, "--verify-references"])
    assert status.value.code == 1
    pilot = json.loads(capsys.readouterr().out)
    assert pilot["valid"] == 2 and pilot["ok"] is False
    assert pilot["tasks"][0]["holds"] == ["small_sample", "confirm_second_arm"]
    assert [c["passed"] for c in json.loads((directory / "dataset.json").read_text())] == [
        False,
        False,
    ]
