"""Exercise the generated study independently of the engine checkout."""

import os
import shutil
import subprocess
import tomllib
from pathlib import Path

import pytest

from evalcore.scaffold import init_experiment


def test_study_is_a_uv_application(tmp_path: Path) -> None:
    root = init_experiment("study", target_dir=tmp_path / "study")
    project = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    assert project["tool"]["uv"]["package"] is False
    assert "build-system" not in project
    assert "vendor/*.whl" in (root / ".gitignore").read_text(encoding="utf-8")


@pytest.mark.skipif(not os.getenv("EVALCORE_TEST_WHEEL"), reason="Requires a built wheel and uv cache")
@pytest.mark.parametrize("source", ["relative", "direct"])
def test_study_first_commands(tmp_path: Path, source: str) -> None:
    """Set EVALCORE_TEST_WHEEL to this checkout's wheel after uv sync and uv build."""
    wheel = Path(os.environ["EVALCORE_TEST_WHEEL"]).resolve(strict=True)
    dep = f"criterialoop @ {wheel.as_uri()}" if source == "direct" else None
    root = init_experiment("study", target_dir=tmp_path / "study", core_dep=dep)
    env = {k: v for k, v in os.environ.items()
           if k not in {"PYTHONPATH", "VIRTUAL_ENV", "UV_PROJECT_ENVIRONMENT", "UV_PROJECT"}}
    env["UV_OFFLINE"] = "1"

    def uv(*args: str) -> str:
        return subprocess.check_output(["uv", *args], cwd=root, env=env, text=True)

    if source == "relative":
        (root / "vendor").mkdir()
        shutil.copyfile(wheel, root / "vendor" / wheel.name)
        uv("add", f"./vendor/{wheel.name}")
        assert str(tmp_path) not in (root / "pyproject.toml").read_text(encoding="utf-8")
    uv("run", "criterialoop", "validate", "--strict-tasks")
    assert "calibration-v1" in uv("run", "criterialoop", "plan", "--study", "calibration-v1")
