"""Isolated Docker sandbox staging, 2-layer image builder, and per-run container execution."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from evalcore.adapters.base import (
    AdapterRunContext,
    AgentAdapter,
    SessionTelemetry,
    provider_auth_lock,
)
from evalcore.adapters.registry import get_adapter
from evalcore.config import load_experiment_plugin, load_study_spec, sha256_text
from evalcore.evidence import regular_tree
from evalcore.injectors.base import InjectionContext, InjectionRecord
from evalcore.injectors.registry import build_injector
from evalcore.schemas import MatrixRow

BASE_IMAGE_DEFAULT = "evalcore-base:latest"


@dataclass
class ContainerStepOutput:
    exit_code: int
    agent_seconds: float
    timed_out: bool
    docker_image_id: str | None
    prompt_sha256: str
    stderr_text: str
    session_jsonl: Path
    hook_jsonl: Path | None
    telemetry: SessionTelemetry


def resolve_docker_assets_dir(root: Path | None = None) -> Path:
    """Resolve Docker build/hook assets from workspace `docker/` or packaged `_docker_assets/`."""
    if root is not None and (root / "docker" / "capture_hook.py").is_file():
        return root / "docker"
    pkg_assets = Path(__file__).resolve().parent / "_docker_assets"
    if pkg_assets.is_dir():
        return pkg_assets
    repo_docker = Path(__file__).resolve().parents[2] / "docker"
    if repo_docker.is_dir():
        return repo_docker
    raise FileNotFoundError("Could not locate Docker assets directory.")


def python_profile() -> Path:
    # Never source login scripts from an experiment-controlled directory.
    return resolve_docker_assets_dir() / "python-path.sh"


def python_profile_mount() -> list[str]:
    # Also support previously built base images without replacing their tags.
    return ["--mount", f"type=bind,src={python_profile()},dst=/etc/profile.d/99-evalcore-python.sh,readonly"]


def docker_image_id(image: str) -> str | None:
    proc = subprocess.run(
        ["docker", "image", "inspect", "--format", "{{.Id}}", image],
        capture_output=True,
        text=True,
        check=False,
    )
    return proc.stdout.strip() if proc.returncode == 0 and proc.stdout.strip() else None


def build_base_image(
    tag: str = BASE_IMAGE_DEFAULT,
    *,
    claude_cli_version: str | None = None,
    codex_cli_version: str | None = None,
    gemini_cli_version: str | None = None,
) -> str:
    """Build the lean Layer-1 `evalcore-base` Docker image."""
    assets = resolve_docker_assets_dir()
    dockerfile = assets / "Dockerfile.base"
    if not dockerfile.is_file():
        raise FileNotFoundError(f"Missing base Dockerfile: {dockerfile}")
    cmd = ["docker", "build", "-f", str(dockerfile), "-t", tag]
    if claude_cli_version:
        cmd.extend(["--build-arg", f"CLAUDE_CLI_VERSION={claude_cli_version}"])
    if codex_cli_version:
        cmd.extend(["--build-arg", f"CODEX_CLI_VERSION={codex_cli_version}"])
    if gemini_cli_version:
        cmd.extend(["--build-arg", f"GEMINI_CLI_VERSION={gemini_cli_version}"])
    cmd.append(str(assets))
    subprocess.run(cmd, check=True)
    img_id = docker_image_id(tag)
    if not img_id:
        raise RuntimeError(f"Built base image '{tag}' but could not read its image ID.")
    return img_id


def build_sandbox_image(root: Path, tag: str | None = None) -> str:
    """Build experiment Layer-2 Docker image (`docker/Dockerfile` or `docker/Dockerfile.base`)."""
    spec = load_study_spec(root)
    image = tag or os.environ.get("EVALCORE_DOCKER_IMAGE") or spec["runtime"]["docker_image"]
    dockerfile = root / "docker" / "Dockerfile"
    if not dockerfile.is_file():
        dockerfile = root / "docker" / "Dockerfile.base"
    if not dockerfile.is_file():
        raise FileNotFoundError(f"Missing Dockerfile in {root / 'docker'}")
    subprocess.run(
        ["docker", "build", "-f", str(dockerfile), "-t", image, str(root / "docker")],
        check=True,
    )
    img_id = docker_image_id(image)
    if not img_id:
        raise RuntimeError(f"Built image '{image}' but could not read its image ID.")
    return img_id


def resolve_auth_volume(root: Path, provider: str, adapter: AgentAdapter) -> str:
    spec = load_study_spec(root)
    runtime = spec.get("runtime", {})
    env_key = f"EVALCORE_{provider.upper()}_AUTH_VOLUME"
    if os.environ.get(env_key):
        return os.environ[env_key]
    auth_vols = runtime.get("auth_volumes") or {}
    if isinstance(auth_vols, dict) and auth_vols.get(provider):
        return str(auth_vols[provider])
    if provider == "claude" and runtime.get("auth_volume"):
        return str(runtime["auth_volume"])
    return adapter.default_auth_volume


def resolve_docker_image(root: Path) -> str:
    spec = load_study_spec(root)
    if image := os.environ.get("EVALCORE_DOCKER_IMAGE"):
        return image
    # A mixed wizard study must use a single image across all profiles and phases.
    if spec.get("research") and (image := os.environ.get("EVALCORE_GEMINI_IMAGE")):
        pilot = spec["studies"][spec["research"]["pilot"]]
        if any(m.get("provider") == "gemini" for m in pilot["models"]):
            return image
    return str(spec.get("runtime", {}).get("docker_image") or BASE_IMAGE_DEFAULT)


def container_limits() -> list[str]:
    return [
        "--pull=never",
        "--user",
        "runner",
        "--read-only",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges",
        "--pids-limit=512",
        "--memory=4g",
        "--cpus=2",
        "--tmpfs",
        "/tmp:rw,nosuid,nodev,size=1g,mode=1777",
    ]


def read_credential(image_id: str, volume: str, provider: str) -> bytes:
    """The agent never mounts the credential store, even read-only."""
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]*", volume):
        raise ValueError("Expected a named Docker auth volume")
    filename = get_adapter(provider).credential_file
    if not re.fullmatch(r"[a-zA-Z0-9_.-]+", filename) or filename in {".", ".."}:
        raise ValueError("Invalid provider credential filename")
    result = subprocess.run(
        [
            "docker",
            "run",
            "--rm",
            *container_limits(),
            "--network=none",
            "-v",
            f"{volume}:/credentials:ro",
            "--entrypoint",
            "cat",
            image_id,
            f"/credentials/{filename}",
        ],
        capture_output=True,
        check=True,
        timeout=30,
    )
    if not result.stdout.strip():
        raise RuntimeError("Missing provider credential")
    return result.stdout


class StagedWorkspace:
    """Manages an isolated temporary git workspace + `/control` directory for one run."""

    def __init__(
        self,
        *,
        root: Path,
        row: MatrixRow,
        stage_dir: Path,
        workspace: Path,
        control: Path,
        injection: InjectionRecord,
        image: str,
        image_id: str | None,
        lock_dir: Path,
        git_env: dict[str, str],
    ) -> None:
        self.root = root
        self.row = row
        self.stage_dir = stage_dir
        self.workspace = workspace
        self.control = control
        self.injection = injection
        self.image = image
        self.image_id = image_id
        self.lock_dir = lock_dir
        # Keep Git configuration and the baseline outside the agent mount.
        self.baseline_git = stage_dir / "baseline.git"
        shutil.copytree(workspace / ".git", self.baseline_git)
        self.git_env = {
            **git_env,
            "GIT_DIR": str(self.baseline_git),
            "GIT_WORK_TREE": str(workspace),
        }
        self._session_epoch = 1
        self.ephemeral_session_dir = stage_dir / "ephemeral_session_1"

    def reset_ephemeral_session(self) -> None:
        """Start a completely fresh ephemeral session directory (for midpoint handoff)."""
        self._session_epoch += 1
        self.ephemeral_session_dir = self.stage_dir / f"ephemeral_session_{self._session_epoch}"

    def run_step(
        self,
        *,
        turn_index: int,
        prompt_text: str,
        step_capture_dir: Path,
        provider: str | None = None,
        model: str | None = None,
        effort: str | None = None,
        max_turns: int | None = None,
        timeout_seconds: int | None = None,
        persist_session: bool = False,
        resume_session_id: str | None = None,
        readonly_workspace: bool = False,
        injection_override: InjectionRecord | None = None,
    ) -> ContainerStepOutput:
        if not self.image_id:
            raise RuntimeError(
                f"Docker image '{self.image}' is not built yet. "
                "Run `criterialoop docker-build-base` / `criterialoop docker-build` first."
            )

        eff_provider = provider or self.row.provider
        eff_model = model or self.row.model
        eff_effort = effort or self.row.effort
        eff_max_turns = max_turns if max_turns is not None else self.row.max_turns
        eff_timeout = timeout_seconds if timeout_seconds is not None else self.row.timeout_seconds
        eff_injection = injection_override or self.injection

        adapter = get_adapter(eff_provider)
        volume = resolve_auth_volume(self.root, eff_provider, adapter)
        assets_dir = resolve_docker_assets_dir(self.root)

        step_capture_dir.mkdir(parents=True, exist_ok=True)
        (step_capture_dir / "prompt.txt").write_text(prompt_text, encoding="utf-8")
        prompt_hash = sha256_text(prompt_text)

        step_control = self.stage_dir / f"control_turn_{turn_index}"
        if step_control.exists():
            shutil.rmtree(step_control)
        shutil.copytree(self.control, step_control)

        persist_dir: Path | None = None
        if persist_session:
            self.ephemeral_session_dir.mkdir(parents=True, exist_ok=True)
            persist_dir = self.ephemeral_session_dir

        ctx = AdapterRunContext(
            run_id=self.row.run_id,
            row=self.row,
            control_dir=step_control,
            workspace_dir=self.workspace,
            capture_dir=step_capture_dir,
            prompt_text=prompt_text,
            effort=eff_effort,
            injection=eff_injection,
            persist_session_dir=persist_dir,
            resume_session_id=resume_session_id,
            max_turns=eff_max_turns,
            model=eff_model,
        )
        adapter.prepare_control(ctx, assets_dir)
        cmd_args = adapter.build_command(ctx)
        (step_capture_dir / "command.json").write_text(
            json.dumps(cmd_args, indent=2), encoding="utf-8"
        )

        ws_mode = "ro" if readonly_workspace else "rw"
        hook_dir = self.stage_dir / f"hooks-{turn_index}"
        hook_dir.mkdir(mode=0o777)
        hook_dir.chmod(0o777)
        container_name = f"evalcore-{uuid.uuid4().hex}"
        docker_cmd = [
            "docker",
            "run",
            "--rm",
            "-i",
            *container_limits(),
            *python_profile_mount(),
            "--name",
            container_name,
            "-w",
            "/workspace",
            "-v",
            f"{self.workspace}:/workspace:{ws_mode}",
            "-v",
            f"{step_control}:/control:ro",
            "-v",
            f"{hook_dir}:/capture:rw",
        ]
        if persist_dir is not None:
            docker_cmd.extend(["-v", f"{persist_dir}:/ephemeral-session:rw"])
        for ek, ev in adapter.docker_env(ctx).items():
            docker_cmd.extend(["-e", f"{ek}={ev}"])
        docker_cmd.extend(
            ["--entrypoint", "bash", self.image_id, "/control/run-wrapper.sh", *cmd_args]
        )

        session_file = step_capture_dir / "session.jsonl"
        stderr_file = step_capture_dir / "stderr.txt"
        from evalcore.spending import charge, execution_options
        from evalcore.subscriptions import API_ENV, check_subscription

        restricted = execution_options(self.root)["subscription_only"]
        if restricted:
            index = docker_cmd.index("--entrypoint")
            docker_cmd[index:index] = [part for key in API_ENV for part in ("-e", key + "=")]

        started = time.monotonic()
        timed_out = False
        exit_code = 1

        with (
            provider_auth_lock(self.lock_dir, eff_provider),
            session_file.open("wb") as out_fh,
            stderr_file.open("wb") as err_fh,
        ):
            credential = read_credential(self.image_id, volume, eff_provider)
            if restricted:
                check_subscription(eff_provider, credential)
            reserving = time.monotonic()
            with charge(
                self.root, self.row.study_id, "agent", eff_model, [self.row.run_id, turn_index]
            ) as cost_record:
                accounting = time.monotonic() - reserving
                try:
                    proc = subprocess.run(
                        docker_cmd,
                        input=credential,
                        stdout=out_fh,
                        stderr=err_fh,
                        timeout=eff_timeout,
                        check=False,
                    )
                    exit_code = proc.returncode
                except subprocess.TimeoutExpired:
                    timed_out = True
                    exit_code = 124
                    subprocess.run(
                        ["docker", "rm", "-f", container_name],
                        capture_output=True,
                        check=False,
                    )
                settling = time.monotonic()
                telemetry = adapter.parse_telemetry(session_file)
                if eff_provider == "gemini" and telemetry.actual_models != [eff_model]:
                    telemetry.is_error = True
                    telemetry.tokens = None
                    telemetry.terminal_subtype = "model_unverified"
                cost_record.agent(
                    eff_provider, telemetry, exit_code == 0 and not telemetry.is_error
                )

            accounting += time.monotonic() - settling

        # Hook logs are untrusted supplemental data. Only host-captured stdout
        # and stderr can supply the canonical session and process exit status.
        regular_tree(hook_dir)
        for name in ("hook-events.jsonl", "guardrail-audit.jsonl", "workflow-state.json"):
            if (hook_dir / name).is_file():
                shutil.copyfile(hook_dir / name, step_capture_dir / name)
        regular_tree(self.workspace)
        # Keep the historical timing window, excluding waits and ledger work.
        elapsed = round(time.monotonic() - started - accounting, 3)
        stderr_text = stderr_file.read_text(encoding="utf-8", errors="replace")
        hook_file = step_capture_dir / "hook-events.jsonl"
        return ContainerStepOutput(
            exit_code=exit_code,
            agent_seconds=elapsed,
            timed_out=timed_out,
            docker_image_id=self.image_id,
            prompt_sha256=prompt_hash,
            stderr_text=stderr_text,
            session_jsonl=session_file,
            hook_jsonl=hook_file if hook_file.is_file() else None,
            telemetry=telemetry,
        )

    def current_patch(self) -> bytes:
        regular_tree(self.workspace)
        subprocess.run(["git", "add", "-A", "."], cwd=self.workspace, env=self.git_env, check=True)
        diff_proc = subprocess.run(
            ["git", "diff", "--binary", "HEAD"],
            cwd=self.workspace,
            env=self.git_env,
            capture_output=True,
            check=True,
        )
        return diff_proc.stdout

    def finalize(
        self,
        *,
        deliverables_dir: Path,
        snapshot_dir: Path,
        patch_out_path: Path,
    ) -> None:
        # Remove injected condition artifacts so blind Jev/grading never sees condition identity
        cleanup_targets = set(self.injection.cleanup_before_diff)
        cleanup_targets.add(".claude")
        for rel in cleanup_targets:
            if Path(rel).is_absolute() or ".." in Path(rel).parts:
                raise ValueError("Invalid cleanup path")
            target = self.workspace / rel
            if target.is_symlink() or target.is_file():
                target.unlink(missing_ok=True)
            elif target.is_dir():
                shutil.rmtree(target, ignore_errors=True)

        node_mods = self.workspace / "node_modules"
        if node_mods.is_symlink():
            node_mods.unlink()

        patch_out_path.parent.mkdir(parents=True, exist_ok=True)
        patch_out_path.write_bytes(self.current_patch())

        deliverables_dir.mkdir(parents=True, exist_ok=True)
        changed = subprocess.run(
            ["git", "diff", "--name-only", "--no-renames", "-z", "HEAD"],
            cwd=self.workspace,
            env=self.git_env,
            capture_output=True,
            check=True,
        )
        for name in changed.stdout.split(b"\0"):
            if not name:
                continue
            rel = Path(os.fsdecode(name))
            if rel.is_absolute() or ".." in rel.parts:
                raise ValueError("Invalid deliverable path")
            src_file = self.workspace / rel
            if src_file.is_file() and "node_modules" not in rel.parts:
                dst_file = deliverables_dir / rel
                dst_file.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(src_file, dst_file)

        if snapshot_dir.exists():
            shutil.rmtree(snapshot_dir)
        shutil.copytree(
            self.workspace,
            snapshot_dir,
            ignore=shutil.ignore_patterns(".git", "__pycache__", "node_modules"),
        )


@contextmanager
def stage_workspace(
    root: Path,
    row: MatrixRow,
    attempt_dir: Path,
) -> Iterator[StagedWorkspace]:
    """Create isolated git workspace + run ConditionInjector + clean up on exit."""
    task_dir = root / "tasks" / row.task_id
    starter_dir = task_dir / "starter"
    if not starter_dir.is_dir():
        raise FileNotFoundError(f"Task '{row.task_id}' is missing starter/ at {task_dir}")

    image = resolve_docker_image(root)
    img_id = docker_image_id(image)
    lock_dir = root / "artifacts" / row.study_id
    from evalcore.runner import load_or_verify_freeze

    lock = load_or_verify_freeze(root, row.study_id)
    if row not in lock.matrix or not img_id or lock.docker_image_id != img_id:
        raise ValueError("Frozen image changed")
    regular_tree(starter_dir)

    with tempfile.TemporaryDirectory(prefix=f"evalcore-{row.run_id}-") as tmp:
        stage = Path(tmp)
        workspace = stage / "workspace"
        control = stage / "control"
        control.mkdir(parents=True, exist_ok=True)
        shutil.copytree(
            starter_dir,
            workspace,
            ignore=shutil.ignore_patterns(
                "__pycache__", "node_modules", ".DS_Store", ".pytest_cache", ".git"
            ),
        )

        git_env = {
            **os.environ,
            "GIT_CONFIG_GLOBAL": "/dev/null",
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_AUTHOR_NAME": "evalcore",
            "GIT_AUTHOR_EMAIL": "evalcore@local",
            "GIT_COMMITTER_NAME": "evalcore",
            "GIT_COMMITTER_EMAIL": "evalcore@local",
        }
        subprocess.run(["git", "init", "-q"], cwd=workspace, env=git_env, check=True)
        subprocess.run(["git", "add", "-A"], cwd=workspace, env=git_env, check=True)
        subprocess.run(
            ["git", "commit", "-q", "--allow-empty", "-m", "baseline"],
            cwd=workspace,
            env=git_env,
            check=True,
        )

        load_experiment_plugin(root)
        injector = build_injector(row.condition_spec)
        inj_ctx = InjectionContext(
            root=root,
            row=row,
            condition_spec=row.condition_spec,
            provider=row.provider,
        )
        injection = injector.inject(workspace, control, inj_ctx)

        # Commit any explicit baseline files (e.g. initial MEMORY.md) so patch captures only agent edits
        if injection.baseline_commit_paths:
            for rel in injection.baseline_commit_paths:
                subprocess.run(
                    ["git", "add", "--", rel], cwd=workspace, env=git_env, check=False
                )
            subprocess.run(
                ["git", "commit", "-q", "--allow-empty", "-m", "baseline-memory"],
                cwd=workspace,
                env=git_env,
                check=False,
            )

        staged = StagedWorkspace(
            root=root,
            row=row,
            stage_dir=stage,
            workspace=workspace,
            control=control,
            injection=injection,
            image=image,
            image_id=img_id,
            lock_dir=lock_dir,
            git_env=git_env,
        )
        yield staged
