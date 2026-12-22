"""Write current CLI instructions without modifying the fingerprinted research template."""

import re
import tempfile
from pathlib import Path

from evalcore import research


def create(plan: research.Plan, dest: Path, base: Path) -> None:
    if dest.exists() or dest.is_symlink():
        raise FileExistsError("Choose a fresh research directory")
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest.parent) as staging:
        project = Path(staging) / "project"
        research.create(plan, project, base)
        manual = project / "README.md"
        text = manual.read_text(encoding="utf-8")
        text = text.replace("Aynı agent-eval-core sürümüyle", "Aynı CriteriaLoop sürümüyle")
        manual.write_text(re.sub(r"(?m)^evalcore ", "criterialoop ", text), encoding="utf-8")
        project.rename(dest)
