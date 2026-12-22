"""Bounded local inventory. No provider CLI, credential contents, pulls or account calls."""

import re
import subprocess

from evalcore.adapters.registry import get_adapter
from evalcore.costs import KEYS
from evalcore.profiles import assess, validate_profiles
from evalcore.sandbox import (
    container_limits,
    python_profile_mount,
    resolve_auth_volume,
    resolve_docker_image,
)
from evalcore.spending import paths, settings

PACKAGES = {
    "claude": "@anthropic-ai/claude-code",
    "codex": "@openai/codex",
    "gemini": "@google/gemini-cli",
}


def probe(*args):
    try:
        result = subprocess.run(["docker", *args], capture_output=True, timeout=7, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return None, ""
    return result.returncode, result.stdout.decode("ascii", errors="replace").strip()


def image_id(tag):
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._:/@-]*", tag):
        return None
    code, image = probe("image", "inspect", "--format", "{{.Id}}", tag)
    if code == 0 and re.fullmatch("sha256:[a-f0-9]{64}", image):
        return image
    return None


def volume_status(volume):
    # Inventory only. Never attach credential storage during planning.
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]*", volume):
        return "invalid"
    code, _ = probe("volume", "inspect", "--format", "{{.Name}}", volume)
    return {0: "registered", 1: "not_found"}.get(code, "unknown")


def check_python_shells(image):
    """Check both provider shell modes offline, with the same profile as a run."""
    code, _ = probe(
        "run",
        "--rm",
        *container_limits(),
        *python_profile_mount(),
        "--network=none",
        "--entrypoint",
        "/bin/bash",
        image,
        "-ec",
        """
        export HOME="$(mktemp -d)"
        for mode in -c -lc; do
            /bin/bash "$mode" '
                set -e
                for name in python python3; do
                    test "$(command -v "$name")" = "/opt/evalcore-py/bin/$name"
                    prefix=$("$name" -c "import sys; print(sys.prefix)")
                    test "$prefix" = /opt/evalcore-py
                done
            '
        done
        """,
    )
    if code != 0:
        raise ValueError(
            "Python ortamı doğrulanamadı. Bash ve giriş kabuğunda python ile python3 aynı CriteriaLoop ortamını kullanmalı."
        )


def inspect_cli(image, provider):
    if not image or provider not in PACKAGES:
        return "unknown", None
    code, version = probe(
        "run",
        "--rm",
        *container_limits(),
        "--network=none",
        "--entrypoint",
        "python3",
        image,
        "-c",
        "import json,shutil,sys,pathlib; "
        "p=shutil.which(sys.argv[1]); "
        "p or sys.exit(42); "
        "f=pathlib.Path(p).parent.parent/'lib/node_modules'/sys.argv[2]/'package.json'; "
        "print(json.loads(f.read_text())['version'] if f.is_file() else '')",
        provider,
        PACKAGES[provider],
    )
    if code != 0:
        return ("missing" if code == 42 else "unknown"), None
    return "present", version if re.fullmatch(
        r"\d+\.\d+\.\d+(?:[-.][a-zA-Z0-9.-]+)?", version
    ) else None


def pilot_history(root, plan):
    """Count only sealed, completed pilot runs with an exact model observation."""
    from evalcore.runner import verified_runs

    counts = {}
    if (root / "artifacts" / plan.pilot / "runs").is_dir():
        for _, manifest in verified_runs(root, plan.pilot):
            row = manifest.row
            if manifest.status == "completed" and manifest.actual_models == [row.model]:
                key = row.provider, row.model, row.effort
                counts[key] = counts.get(key, 0) + 1
    return counts


def dashboard(root, plan):
    cfg = settings(root, plan)
    observed = pilot_history(root, plan)
    image = image_id(resolve_docker_image(root))
    providers = {}
    rows = []
    for i, p in enumerate(plan.profiles):
        if p.provider not in providers:
            volume = resolve_auth_volume(root, p.provider, get_adapter(p.provider))
            cli, version = inspect_cli(image, p.provider)
            providers[p.provider] = {
                "cli": cli,
                "version": version,
                "volume": volume_status(volume),
            }
        rates = cfg.rates[p.id].model_dump()
        rows.append(
            {
                **p.model_dump(),
                **assess(p.provider, p.id, p.effort),
                "missing": [k for k in KEYS if rates[k] is None],
                "usage": cfg.usage[i] is not None,
                "observed": observed.get((p.provider, p.id, p.effort), 0),
            }
        )
    try:
        validate_profiles(plan)
        issue = None
    except ValueError as exc:
        issue = str(exc)
    return {
        "image": image,
        "providers": providers,
        "profiles": rows,
        "issue": issue,
        "saved": paths(root)[0].is_file(),
        "judge": plan.judge,
        "jev": cfg.jev,
        "jev_input_per_mtok": cfg.jev_input_per_mtok,
        "cap": cfg.cap,
        "access": "unverified",
    }
