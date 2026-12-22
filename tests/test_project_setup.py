from evalcore.project_setup import create
from evalcore.research import example


def test_current_cli_in_new_research_manual(tmp_path):
    root = tmp_path / "study"
    create(example("sdd"), root, tmp_path)
    manual = (root / "README.md").read_text()
    assert "criterialoop validate --strict-tasks" in manual
    assert "criterialoop run --study" in manual
    assert "\nevalcore " not in manual
    assert "agent-eval-core" not in manual
