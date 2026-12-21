import fcntl
import json
import shlex
import subprocess
from types import SimpleNamespace

import pytest

from evalcore import studio, terminal
from evalcore.cli import main


@pytest.fixture
def sample(tmp_path, monkeypatch):
    root = tmp_path / "a' b $(false)"
    folder = root / "artifacts/p"
    folder.mkdir(parents=True)
    (folder / "freeze.lock.json").write_text("{}")
    plan = SimpleNamespace(pilot="p", main="m")
    state = {
        "phase": "pilot",
        "action": "first",
        "revision_key": "revision",
        "volume": 1,
        "execution": {"auto_wait": True, "subscription_only": True},
        "phases": {"pilot": {"runs": 0, "errors": 0}},
    }
    monkeypatch.setattr(terminal, "project_root", lambda: root)
    monkeypatch.setattr(studio, "study_plan", lambda _: plan)
    monkeypatch.setattr(studio, "status", lambda *_: state)
    monkeypatch.setattr(terminal, "load_or_verify_freeze", lambda *_: None)
    monkeypatch.setattr("evalcore.cli.cmd_run", lambda _: pytest.fail("unexpected dispatch"))
    return root, plan, state


def invoke(argv):
    with pytest.raises(SystemExit) as exc:
        main(argv)
    return exc.value.code


@pytest.mark.parametrize("action", sorted(terminal.EXTERNAL))
def test_render(sample, action):
    root, plan, state = sample
    state["action"] = action
    bash = terminal.render(root, plan, state)
    mux = terminal.render(root, plan, state, True)
    cmd = shlex.split(bash["command"])
    assert cmd[:2] == ["bash", "-c"]
    assert shlex.split(mux["command"]) == ["tmux", "new-session", "-s", mux["session"], *cmd]
    assert shlex.split(cmd[2])[2] == str(root)
    subprocess.run(["bash", "-n", "-c", cmd[2]], check=True)
    assert ("--subscription-only" in cmd[2]) == (action in terminal.AGENTS)
    assert ("--auto-wait" in cmd[2]) == (action in terminal.AGENTS)
    assert terminal.latest(root) is None
    with pytest.raises(ValueError, match="terminal"):
        studio.execute(root, studio.command(action, plan.pilot)[0])


def test_terminal_guards_and_receipts(sample, monkeypatch):
    root, plan, state = sample
    key = terminal.render(root, plan, state)["key"]
    argv = [
        "terminal",
        "--subscription-only",
        key,
        "run",
        "--study",
        "p",
        "--limit",
        "1",
        "--auto-wait",
    ]
    with pytest.raises(ValueError, match="henüz"):
        terminal.inspect_log(root, plan, key)
    assert invoke(argv[:-1]) == 2
    assert invoke([argv[0], *argv[2:]]) == 2
    assert invoke([*argv, "--resume"]) == 2
    with (root / "artifacts/terminal/.active").open("r+") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        assert invoke(argv) == 2
    assert terminal.latest(root) is None
    monkeypatch.setattr("evalcore.cli.cmd_run", lambda _: 75)
    assert invoke(argv) == 75
    assert terminal.latest(root) == key
    result = terminal.inspect_log(root, plan, key)
    assert not result["ok"] and "Kota" in result["message"]
    monkeypatch.setattr("evalcore.cli.cmd_run", lambda _: 0)
    monkeypatch.setattr(terminal, "verified_runs", lambda *a, **k: [])
    assert invoke(argv) == 0
    with pytest.raises(ValueError, match="beklenen"):
        terminal.inspect_log(root, plan, key)
    path = root / "artifacts/terminal" / (key + ".json")
    record = json.loads(path.read_text())
    path.write_text(json.dumps(dict(record, exit=75)))
    with pytest.raises(ValueError, match="değişti"):
        terminal.inspect_log(root, plan, key)
