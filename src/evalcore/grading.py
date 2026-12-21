"""Offline grading of a verified attempt, with no host execution of submissions."""

import json
import shutil
import subprocess
import tempfile
import uuid
from pathlib import Path

from evalcore.audit_signals import has_red_green_evidence
from evalcore.evidence import regular_tree
from evalcore.sandbox import container_limits
from evalcore.schemas import CheckOutcome, GateResults, GradeResult, RunManifest

_BOOT = """
import contextlib, json, sys
from pathlib import Path
sys.path.insert(0, "/grader")
from grade import grade
root = Path("/tmp/job")
with contextlib.redirect_stdout(sys.stderr):
    result = grade(run_id=sys.argv[1], workspace=root/"workspace",
                   deliverables=root/"deliverables", task_dir=Path("/grader"))
print(result.model_dump_json())
"""


def compact_json_equal(actual: str, expected: str) -> bool:
    """Keep the wire contract while accepting equivalent JSON escape spellings."""

    def unique(pairs):
        obj = dict(pairs)
        if len(obj) != len(pairs):
            raise ValueError("Duplicate member")
        return obj

    def invalid(token):
        raise ValueError(token)

    def parse(value):
        if not value.isascii() or not value.endswith("\n"):
            raise ValueError("Expected ASCII JSON followed by one newline")
        quoted = escaped = False
        for char in value[:-1]:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                quoted = not quoted
            elif not quoted and char.isspace():
                raise ValueError("Extra whitespace")
        # Type tags keep true distinct from 1 and integers distinct from floats.
        return json.loads(
            value,
            object_pairs_hook=unique,
            parse_constant=invalid,
            parse_int=lambda s: ("int", s),
            parse_float=lambda s: ("float", s),
        )

    target = parse(expected)
    try:
        return parse(actual) == target
    except (ValueError, RecursionError):
        return False


def _run(
    image: str, mounts: list[str], command: list[str], data: str = ""
) -> subprocess.CompletedProcess:
    name = f"evalcore-grade-{uuid.uuid4().hex}"
    args = [
        "docker",
        "run",
        "--rm",
        "-i",
        "--name",
        name,
        *container_limits(),
        "--network=none",
        "-w",
        "/tmp",
        "-e",
        "HOME=/tmp",
        *mounts,
        "--entrypoint",
        "bash",
        image,
        "-ec",
        'cp -R /input /tmp/job; chmod -R u+rwX /tmp/job; cd /tmp/job/workspace; exec "$@"',
        "grade",
        *command,
    ]
    try:
        return subprocess.run(
            args, input=data, text=True, capture_output=True, timeout=180, check=False
        )
    except subprocess.TimeoutExpired:
        subprocess.run(["docker", "rm", "-f", name], capture_output=True, check=False)
        raise


def isolated_grade(
    task: Path, attempt: Path, manifest: RunManifest, *, original_only=False
) -> GradeResult:
    """Prefer private per-case comparisons. Legacy Python graders share a disposable container."""
    image = manifest.docker_image_id
    if not image:
        raise ValueError("No frozen grading image")
    tid, rid = manifest.row.task_id, manifest.run_id
    with tempfile.TemporaryDirectory(prefix="evalcore-grading-") as tmp:
        stage = Path(tmp)
        inputs = stage / "input"
        workspace = attempt / "workspace_final"
        regular_tree(workspace)
        shutil.copytree(workspace, inputs / "workspace")
        mounts = ["-v", f"{inputs}:/input:ro"]
        cases = task / "grader/cases.json"
        if cases.is_file():
            # Only the public command and a single input enter any candidate container.
            spec = json.loads(cases.read_text())
            checks = []
            gate_checks = {key: [] for key in GateResults.model_fields}
            if not spec["cases"] or not isinstance(spec["command"], list) or not spec["command"]:
                raise ValueError("Missing case or command")
            for case in spec["cases"]:
                if original_only and case["id"].startswith("change_"):
                    continue
                proc = _run(image, mounts, spec["command"], case["stdin"])
                if proc.returncode in (125, 126, 127):
                    raise RuntimeError("Could not run candidate")
                passed = proc.returncode == 0 and (
                    compact_json_equal(proc.stdout, case["stdout"])
                    if spec.get("comparison") == "compact_json"
                    else proc.stdout == case["stdout"]
                )
                if case.get("critical", True):
                    gate_checks[case["gate"]].append(passed)
                checks.append(
                    CheckOutcome(
                        id=case["id"],
                        dimension=case["dimension"],
                        critical=case.get("critical", True),
                        detail="execution_error" if proc.returncode else "",
                        passed=passed,
                    )
                )
            if not any(c.critical for c in checks) or len({c.id for c in checks}) != len(checks):
                raise ValueError("Cases need unique IDs and a critical assertion")
            if not all(gate_checks.values()):
                raise ValueError("Every gate needs an explicit critical assertion")
            gates = GateResults(**{k: all(values) for k, values in gate_checks.items()})
            return GradeResult(run_id=rid, task_id=tid, checks=checks, gates=gates)

        # Backwards compatibility for trusted weekly graders. No raw repo, model
        # auth, previous attempts, reference overlays or writable host bind.
        grader = stage / "grader"
        (grader / "evalcore").mkdir(parents=True)
        (grader / "evalcore/__init__.py").touch()
        shutil.copyfile(Path(__file__).with_name("schemas.py"), grader / "evalcore/schemas.py")
        shutil.copyfile(task / "grader/grade.py", grader / "grade.py")
        shutil.copytree(task / "starter", grader / "starter")
        shutil.copytree(attempt / "deliverables", inputs / "deliverables")
        (inputs / "capture").mkdir()
        session = attempt / "capture/session.jsonl"
        shutil.copyfile(session, inputs / "capture/session.jsonl")
        proc = _run(
            image,
            [*mounts, "-v", f"{grader}:/grader:ro"],
            ["python3", "-I", "-B", "-c", _BOOT, rid],
        )
        if proc.returncode:
            raise RuntimeError(f"Isolated grader exited {proc.returncode}")
        result = GradeResult.model_validate_json(proc.stdout, strict=True)
        if result.run_id != rid or result.task_id != tid or result.status == "grader_error":
            raise ValueError("Invalid grader response")
        if any(c.id == "tdd_red_before_green_order" and c.passed is False for c in result.checks):
            with session.open(encoding="utf-8") as stream:
                if has_red_green_evidence(stream):
                    raise ValueError("TDD evidence conflicts with grader. Review before scoring.")
        return result
