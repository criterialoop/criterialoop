"""Tests for all ConditionInjector implementations (skills, context_rules, hooks, mcp, composite)."""

from __future__ import annotations

from pathlib import Path

from evalcore.injectors.base import InjectionContext
from evalcore.injectors.registry import build_injector
from evalcore.schemas import MatrixRow


def _ctx(root: Path, cond_spec: dict, *, provider: str = "claude") -> InjectionContext:
    row = MatrixRow(
        run_id="RUN-001",
        study_id="s1",
        phase="main",
        task_id="T1",
        target_skill="demo-skill",
        condition=cond_spec.get("id", "X"),
        condition_spec=cond_spec,
        provider=provider,
        model="claude-sonnet-5-5" if provider == "claude" else "gpt-5.3-codex",
        repeat=1,
    )
    return InjectionContext(root=root, row=row, condition_spec=cond_spec, provider=provider)


def test_skill_injector_installed_and_preloaded(tmp_path: Path) -> None:
    root = tmp_path / "exp"
    (root / "skills" / "demo-skill").mkdir(parents=True)
    (root / "skills" / "demo-skill" / "SKILL.md").write_text("# Demo\n", encoding="utf-8")
    (root / "skills" / "demo-skill" / "probes.yaml").write_text("probes: []\n", encoding="utf-8")

    ws, ctrl = tmp_path / "ws1", tmp_path / "ctrl1"
    ws.mkdir()
    ctrl.mkdir()
    spec_b = {"id": "B", "injector": "skills", "params": {"mode": "installed", "skills": ["demo-skill"]}}
    rec_b = build_injector(spec_b).inject(ws, ctrl, _ctx(root, spec_b))
    assert (ws / ".claude" / "skills" / "demo-skill" / "SKILL.md").is_file()
    assert not (ws / ".claude" / "skills" / "demo-skill" / "probes.yaml").exists()
    assert ".claude/skills" in rec_b.cleanup_before_diff
    assert "Skill" in rec_b.extra_allowed_tools

    ws2, ctrl2 = tmp_path / "ws2", tmp_path / "ctrl2"
    ws2.mkdir()
    ctrl2.mkdir()
    spec_c2 = {"id": "C2", "injector": "skills", "params": {"mode": "preloaded", "preload_skill": "demo-skill"}}
    rec_c2 = build_injector(spec_c2).inject(ws2, ctrl2, _ctx(root, spec_c2, provider="codex"))
    assert (ctrl2 / "preload-skill.md").is_file()
    assert rec_c2.preload_sha256 is not None
    assert any(o.startswith("developer_instructions=") for o in rec_c2.codex_config_overrides)


def test_context_rules_hooks_mcp_and_composite(tmp_path: Path) -> None:
    root = tmp_path / "exp"
    (root / "rules").mkdir(parents=True)
    (root / "rules" / "CLAUDE.md").write_text("# Rules\n", encoding="utf-8")
    (root / "rules" / "MEMORY.md").write_text("# Memory\n", encoding="utf-8")
    (root / "hooks").mkdir(parents=True)
    (root / "hooks" / "guard.py").write_text("print('ok')\n", encoding="utf-8")
    (root / "mcp").mkdir(parents=True)
    (root / "mcp" / "srv.py").write_text("print('srv')\n", encoding="utf-8")

    ws, ctrl = tmp_path / "ws", tmp_path / "ctrl"
    ws.mkdir()
    ctrl.mkdir()

    comp_spec = {
        "id": "COMP",
        "injector": "composite",
        "params": {
            "injectors": [
                {
                    "injector": "context_rules",
                    "params": {
                        "files": [
                            {"src": "rules/CLAUDE.md", "dest": "CLAUDE.md", "cleanup_before_diff": True},
                            {"src": "rules/MEMORY.md", "dest": "MEMORY.md", "commit_into_baseline": True, "cleanup_before_diff": False},
                        ]
                    },
                },
                {
                    "injector": "hooks",
                    "params": {
                        "scripts": [{"src": "hooks/guard.py", "name": "guard.py"}],
                        "hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "command": "python3 /control/exp_hooks/guard.py"}]}]},
                    },
                },
                {
                    "injector": "mcp",
                    "params": {
                        "target_server": "local_db",
                        "server_files": [{"src": "mcp/srv.py", "name": "srv.py"}],
                        "servers": {"local_db": {"command": "python3", "args": ["/control/mcp_servers/srv.py"]}},
                    },
                },
            ]
        },
    }
    rec = build_injector(comp_spec).inject(ws, ctrl, _ctx(root, comp_spec, provider="codex"))
    assert (ws / "CLAUDE.md").is_file()
    assert (ws / "MEMORY.md").is_file()
    assert "CLAUDE.md" in rec.cleanup_before_diff
    assert "MEMORY.md" not in rec.cleanup_before_diff
    assert "MEMORY.md" in rec.baseline_commit_paths
    assert (ctrl / "exp_hooks" / "guard.py").is_file()
    assert (ctrl / "mcp_servers" / "srv.py").is_file()
    assert "mcp__local_db__*" in rec.extra_allowed_tools
    assert any(o.startswith("mcp_servers.local_db.command=") for o in rec.codex_config_overrides)
