"""Configuration loading, skill orthogonality enforcement, and matrix generation."""

from __future__ import annotations

import hashlib
import importlib.util
import os
import random
import sys
from pathlib import Path
from typing import Any

import yaml
from dotenv import load_dotenv

from evalcore.schemas import Condition, ExecutionMode, MatrixRow, ModelSpec, TokenUsage

# Discipline skills have cross-task spillover on arbitrary coding tasks and MUST NEVER
# be mounted as distractors for another task.
NON_DISTRACTOR_SKILLS: frozenset[str] = frozenset(
    {"systematic-debugging", "test-driven-development"}
)

ASSETS_DIR = Path(__file__).resolve().parent / "assets"
_LOADED_PLUGINS: set[Path] = set()


def load_experiment_plugin(root: Path) -> None:
    """Import `<root>/experiment.py` once if present so custom injectors/probes register."""
    plugin_path = (root / "experiment.py").resolve()
    if plugin_path in _LOADED_PLUGINS or not plugin_path.is_file():
        return
    _LOADED_PLUGINS.add(plugin_path)
    mod_name = f"evalcore_exp_{hashlib.sha1(str(plugin_path).encode('utf-8')).hexdigest()[:10]}"
    root_str = str(root.resolve())
    if root_str not in sys.path:
        sys.path.insert(0, root_str)
    spec = importlib.util.spec_from_file_location(mod_name, plugin_path)
    if spec is None or spec.loader is None:
        return
    mod = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = mod
    spec.loader.exec_module(mod)
    reg = getattr(mod, "register", None)
    if callable(reg):
        reg()


def project_root(start: Path | None = None) -> Path:
    current = (start or Path.cwd()).resolve()
    for candidate in (current, *current.parents):
        if (candidate / "specs" / "study.yaml").is_file():
            return candidate
    raise FileNotFoundError(
        "Could not locate experiment root (missing specs/study.yaml)."
    )


def load_yaml(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    with path.open("r", encoding="utf-8") as fh:
        data = yaml.safe_load(fh)
    return data if isinstance(data, dict) else {}


def load_env(root: Path) -> None:
    env_file = root / ".env"
    if env_file.is_file():
        load_dotenv(env_file, override=False)


def typesafe_api_key(root: Path) -> str:
    load_env(root)
    key = os.environ.get("TYPESAFE_API_KEY", "").strip()
    if not key:
        raise RuntimeError(
            "TYPESAFE_API_KEY is not set. Copy .env.example to .env and add your Jev API key."
        )
    return key


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def load_study_spec(root: Path) -> dict[str, Any]:
    path = root / "specs" / "study.yaml"
    if not path.is_file():
        raise FileNotFoundError(f"Missing study spec: {path}")
    return load_yaml(path)


def load_rubric_spec(root: Path) -> dict[str, Any]:
    custom = root / "specs" / "rubric-global.yaml"
    if custom.is_file():
        return load_yaml(custom)
    return load_yaml(ASSETS_DIR / "rubric-global.yaml")


def load_pricing_spec(root: Path) -> dict[str, Any]:
    base = load_yaml(ASSETS_DIR / "pricing.yaml")
    custom = load_yaml(root / "specs" / "pricing.yaml")
    if not custom:
        return base
    merged_models = {**(base.get("models") or {}), **(custom.get("models") or {})}
    return {**base, **custom, "models": merged_models}


def load_skill_registry(root: Path) -> dict[str, Any]:
    return load_yaml(root / "specs" / "skill-registry.yaml")


def estimate_api_equivalent_cost(
    root: Path, model: str, tokens: TokenUsage | None, *, provider: str | None = None
) -> float | None:
    from evalcore.approval import plan_for
    from evalcore.costs import KEYS, Rates, buckets, price
    from evalcore.spending import settings

    if (root / "specs/plan.yaml").exists():
        rate = settings(root, plan_for(root)).rates.get(model)
    else:
        spec = load_pricing_spec(root)
        if spec.get("currency") != "USD" or spec.get("schema_version") != 1:
            return None
        raw = spec.get("models", {}).get(model, {})
        rate = Rates(**{k: raw.get(k + "_per_mtok") for k in KEYS})
    cost = price(rate, buckets(provider or infer_provider(model), tokens))
    return float(cost) if cost is not None else None


def infer_provider(model: str) -> str:
    low = model.strip().lower()
    if low.startswith("gemini-"):
        return "gemini"
    if low.startswith(("gpt-", "o1", "o3", "o4", "codex", "openai/")):
        return "codex"
    return "claude"


def normalize_model_specs(
    raw_models: list[Any], default_effort: str = "medium"
) -> list[ModelSpec]:
    specs: list[ModelSpec] = []
    for item in raw_models:
        if isinstance(item, ModelSpec):
            specs.append(item)
        elif isinstance(item, str):
            specs.append(
                ModelSpec(
                    id=item,
                    provider=infer_provider(item),
                    effort="default" if infer_provider(item) == "gemini" else default_effort,
                )
            )
        elif isinstance(item, dict):
            mid = str(item["id"])
            provider = str(item.get("provider") or infer_provider(mid))
            specs.append(
                ModelSpec(
                    id=mid,
                    provider=provider,
                    effort=str(item.get("effort") or ("default" if provider == "gemini" else default_effort)),
                )
            )
        else:
            raise TypeError(f"Unsupported model entry in study.yaml: {item!r}")
    return specs


def resolve_orthogonal_distractors(
    task_id: str, target_skill: str, registry: dict[str, Any], count: int = 5
) -> list[str]:
    """Select `count` strictly domain-orthogonal distractor skills with zero spillover."""
    skills_cfg: dict[str, Any] = registry.get("skills", {})
    explicit: list[str] | None = registry.get("task_distractors", {}).get(task_id)

    if explicit is not None:
        chosen = list(explicit)
    else:
        target_domain = (skills_cfg.get(target_skill) or {}).get("domain", "")
        chosen = [
            name
            for name, meta in skills_cfg.items()
            if name != target_skill
            and name not in NON_DISTRACTOR_SKILLS
            and meta.get("allow_as_distractor", True)
            and meta.get("domain") != target_domain
        ][:count]

    if len(chosen) != count:
        raise ValueError(
            f"Task {task_id} requires exactly {count} orthogonal distractors, got {len(chosen)}: {chosen}"
        )
    if target_skill in chosen:
        raise ValueError(f"Task {task_id} target skill '{target_skill}' appeared in distractors.")
    forbidden = set(chosen) & NON_DISTRACTOR_SKILLS
    if forbidden:
        raise ValueError(
            f"Task {task_id} includes non-orthogonal discipline skill(s) as distractors: {sorted(forbidden)}"
        )
    if len(set(chosen)) != len(chosen):
        raise ValueError(f"Task {task_id} contains duplicate distractors: {chosen}")
    return chosen


def _resolve_condition_spec(
    cond_id: str,
    study: dict[str, Any],
    spec: dict[str, Any],
    *,
    target_skill: str | None,
    installed_skills: list[str],
    preload_skill: str | None,
) -> dict[str, Any]:
    """Resolve condition specification from study/top-level `conditions_spec`, or skill-eval defaults."""
    study_conds = study.get("conditions_spec") or {}
    root_conds = spec.get("conditions_spec") or {}
    raw = study_conds.get(cond_id) or root_conds.get(cond_id)
    if isinstance(raw, dict):
        return {"id": cond_id, **raw}

    # Backward-compatible skill-eval condition semantics
    if cond_id == "A":
        return {"id": "A", "injector": "none", "params": {"deny_skill": bool(target_skill)}}
    if cond_id == "B":
        return {
            "id": "B",
            "injector": "skills",
            "params": {
                "mode": "installed",
                "skills": installed_skills,
                "target_skill": target_skill,
            },
        }
    if cond_id == "C1":
        return {
            "id": "C1",
            "injector": "skills",
            "params": {
                "mode": "explicit",
                "skills": installed_skills,
                "target_skill": target_skill,
            },
        }
    if cond_id == "C2":
        return {
            "id": "C2",
            "injector": "skills",
            "params": {
                "mode": "preloaded",
                "preload_skill": preload_skill or target_skill,
                "target_skill": target_skill,
            },
        }
    return {"id": cond_id, "injector": "none", "params": {}}


def build_matrix(root: Path, study_id: str) -> list[MatrixRow]:
    spec = load_study_spec(root)
    studies = spec.get("studies", {})
    if study_id not in studies:
        raise ValueError(f"Unknown study '{study_id}'. Available: {sorted(studies)}")

    study = studies[study_id]
    runtime = spec.get("runtime", {})
    registry = load_skill_registry(root)
    tasks_list = list(spec.get("tasks", []))

    study_tasks = study.get("tasks")
    if study_tasks:
        known_ids = {t["id"] for t in tasks_list}
        unknown = [tid for tid in study_tasks if tid not in known_ids]
        if unknown:
            raise ValueError(f"Study '{study_id}' references unknown task(s): {unknown}")
        allowed = set(study_tasks)
        tasks_list = [t for t in tasks_list if t["id"] in allowed]

    distractor_count = int(runtime.get("distractor_count_per_task", 5))
    default_effort = str(study.get("effort", "medium"))
    model_specs = normalize_model_specs(list(study.get("models", [])), default_effort=default_effort)
    phase = study.get("phase", "main")
    conditions: list[Condition] = list(study.get("conditions", ["A"]))
    repetitions = int(study.get("repetitions", 4 if phase == "main" else 2))
    default_exec_mode: ExecutionMode = study.get(
        "execution_mode", runtime.get("execution_mode", "single_turn")
    )
    default_max_turns = int(runtime.get("default_max_turns", 45))
    default_timeout = int(runtime.get("default_timeout_seconds", 900))
    task_by_id = {t["id"]: t for t in spec.get("tasks", [])}

    rows: list[MatrixRow] = []

    blocks = study.get("blocks")
    if isinstance(blocks, list) and blocks:
        for blk_idx, blk in enumerate(blocks, start=1):
            blk_id = str(blk.get("id") or f"block_{blk_idx}")
            blk_task_ids = list(blk.get("tasks") or [t["id"] for t in tasks_list])
            unknown = [tid for tid in blk_task_ids if tid not in task_by_id]
            if unknown:
                raise ValueError(
                    f"Study '{study_id}' block '{blk_id}' references unknown task(s): {unknown}"
                )
            blk_conditions: list[Condition] = list(blk.get("conditions") or conditions)
            blk_effort = str(blk.get("effort") or default_effort)
            blk_models = (
                normalize_model_specs(list(blk["models"]), default_effort=blk_effort)
                if blk.get("models")
                else model_specs
            )
            blk_reps = int(blk.get("repetitions", repetitions))
            blk_exec_default: ExecutionMode = blk.get("execution_mode", default_exec_mode)

            for tid in blk_task_ids:
                task = task_by_id[tid]
                target_skill = task.get("target_skill")
                target_mechanism = task.get("target_mechanism") or target_skill
                distractors: list[str] = []
                if target_skill and registry.get("skills"):
                    distractors = resolve_orthogonal_distractors(
                        tid, target_skill, registry, count=distractor_count
                    )
                max_turns = int(blk.get("max_turns", task.get("max_turns", default_max_turns)))
                timeout_seconds = int(
                    blk.get("timeout_seconds", task.get("timeout_seconds", default_timeout))
                )
                task_exec_mode: ExecutionMode = task.get("execution_mode", blk_exec_default)
                stage2 = blk.get("stage2") or task.get("stage2") or study.get("stage2")

                for condition in blk_conditions:
                    installed = (
                        sorted([target_skill, *distractors])
                        if (target_skill and condition in ("B", "C1"))
                        else []
                    )
                    preload = target_skill if (target_skill and condition == "C2") else None
                    cond_spec = _resolve_condition_spec(
                        condition,
                        study,
                        spec,
                        target_skill=target_skill,
                        installed_skills=installed,
                        preload_skill=preload,
                    )
                    c_params = cond_spec.get("params") or {}
                    if cond_spec.get("injector") == "skills":
                        if c_params.get("skills"):
                            installed = list(c_params["skills"])
                        if c_params.get("preload_skill"):
                            preload = str(c_params["preload_skill"])
                    eff_exec_mode: ExecutionMode = cond_spec.get("execution_mode", task_exec_mode)

                    for mspec in blk_models:
                        for rep in range(1, blk_reps + 1):
                            rows.append(
                                MatrixRow(
                                    run_id="",
                                    study_id=study_id,
                                    phase=phase,
                                    task_id=tid,
                                    archetype=str(task.get("archetype", "general")),
                                    target_skill=target_skill,
                                    target_mechanism=target_mechanism,
                                    condition=condition,
                                    condition_spec=cond_spec,
                                    provider=mspec.provider,
                                    model=mspec.id,
                                    effort=mspec.effort,
                                    repeat=rep,
                                    execution_mode=eff_exec_mode,
                                    installed_skills=installed,
                                    preload_skill=preload,
                                    max_turns=max_turns,
                                    timeout_seconds=timeout_seconds,
                                    stage2=stage2,
                                    block=blk_id,
                                )
                            )
    else:
        for task in tasks_list:
            task_id = task["id"]
            target_skill = task.get("target_skill")
            target_mechanism = task.get("target_mechanism") or target_skill
            distractors = []
            if target_skill and registry.get("skills"):
                distractors = resolve_orthogonal_distractors(
                    task_id, target_skill, registry, count=distractor_count
                )

            max_turns = int(task.get("max_turns", default_max_turns))
            timeout_seconds = int(task.get("timeout_seconds", default_timeout))
            exec_mode: ExecutionMode = task.get("execution_mode", default_exec_mode)
            stage2 = task.get("stage2") or study.get("stage2")

            for condition in conditions:
                installed = (
                    sorted([target_skill, *distractors])
                    if (target_skill and condition in ("B", "C1"))
                    else []
                )
                preload = target_skill if (target_skill and condition == "C2") else None
                cond_spec = _resolve_condition_spec(
                    condition,
                    study,
                    spec,
                    target_skill=target_skill,
                    installed_skills=installed,
                    preload_skill=preload,
                )
                # If condition_spec specifies skill list explicitly, sync installed_skills/preload_skill
                c_params = cond_spec.get("params") or {}
                if cond_spec.get("injector") == "skills":
                    if c_params.get("skills"):
                        installed = list(c_params["skills"])
                    if c_params.get("preload_skill"):
                        preload = str(c_params["preload_skill"])
                eff_exec_mode: ExecutionMode = cond_spec.get("execution_mode", exec_mode)

                for profile_index, mspec in enumerate(model_specs):
                    if phase == "calibration":
                        gate = spec.get("calibration_gate") or {}
                        if gate.get("pilot_scope") == "standard" and (
                            gate["assignment"][task_id][profile_index] != condition
                        ):
                            continue
                    for rep in range(1, repetitions + 1):
                        rows.append(
                            MatrixRow(
                                run_id="",
                                study_id=study_id,
                                phase=phase,
                                task_id=task_id,
                                archetype=str(task.get("archetype", "general")),
                                target_skill=target_skill,
                                target_mechanism=target_mechanism,
                                condition=condition,
                                condition_spec=cond_spec,
                                provider=mspec.provider,
                                model=mspec.id,
                                effort=mspec.effort,
                                repeat=rep,
                                execution_mode=eff_exec_mode,
                                installed_skills=installed,
                                preload_skill=preload,
                                max_turns=max_turns,
                                timeout_seconds=timeout_seconds,
                                stage2=stage2,
                            )
                        )

    # Optional C2 (always-on system preload) ablation block
    c2_cfg = study.get("c2_ablation") or {}
    if c2_cfg.get("enabled"):
        c2_tasks = set(c2_cfg.get("tasks", []))
        c2_reps = int(c2_cfg.get("repetitions", 3))
        for task in tasks_list:
            if task["id"] not in c2_tasks:
                continue
            target_skill = task.get("target_skill")
            max_turns = int(task.get("max_turns", default_max_turns))
            timeout_seconds = int(task.get("timeout_seconds", default_timeout))
            exec_mode = task.get("execution_mode", default_exec_mode)
            cond_spec = _resolve_condition_spec(
                "C2",
                study,
                spec,
                target_skill=target_skill,
                installed_skills=[],
                preload_skill=target_skill,
            )
            for mspec in model_specs:
                for rep in range(1, c2_reps + 1):
                    rows.append(
                        MatrixRow(
                            run_id="",
                            study_id=study_id,
                            phase=phase,
                            task_id=task["id"],
                            archetype=str(task.get("archetype", "general")),
                            target_skill=target_skill,
                            target_mechanism=task.get("target_mechanism") or target_skill,
                            condition="C2",
                            condition_spec=cond_spec,
                            provider=mspec.provider,
                            model=mspec.id,
                            effort=mspec.effort,
                            repeat=rep,
                            execution_mode=exec_mode,
                            installed_skills=[],
                            preload_skill=target_skill,
                            max_turns=max_turns,
                            timeout_seconds=timeout_seconds,
                            stage2=task.get("stage2") or study.get("stage2"),
                        )
                    )

    rng = random.Random(int(study["seed"]))
    rng.shuffle(rows)
    prefix = "CAL" if phase == "calibration" else "RUN"
    width = max(3, len(str(len(rows))))
    for idx, row in enumerate(rows, start=1):
        row.run_id = f"{prefix}-{idx:0{width}d}"
    return rows


def render_user_prompt(
    base_prompt: str,
    condition: Condition,
    target_skill: str | None = None,
    *,
    prefix: str = "",
    suffix: str = "",
) -> str:
    """Apply condition-specific prompt policy cleanly."""
    clean = base_prompt.strip()
    if prefix or suffix:
        parts = [p.strip() for p in (prefix, clean, suffix) if p and p.strip()]
        return "\n\n".join(parts) + "\n"
    if condition == "C1" and target_skill:
        return (
            f"Before implementing, invoke the `{target_skill}` skill using the Skill tool "
            f"and follow its instructions and references for this task.\n\n{clean}\n"
        )
    return f"{clean}\n"
