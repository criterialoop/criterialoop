"""Built-in ConditionInjector implementations for all research weeks."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

from evalcore.config import sha256_file
from evalcore.injectors.base import ConditionInjector, InjectionContext, InjectionRecord


def _copy_tree(src: Path, dst: Path) -> None:
    if dst.exists():
        shutil.rmtree(dst)
    shutil.copytree(
        src,
        dst,
        ignore=shutil.ignore_patterns("probes.yaml", ".DS_Store", "__pycache__"),
    )


def _toml_literal(val: Any) -> str:
    if isinstance(val, bool):
        return "true" if val else "false"
    if isinstance(val, (int, float)):
        return str(val)
    if isinstance(val, str):
        return json.dumps(val)
    if isinstance(val, list):
        return "[" + ", ".join(_toml_literal(x) for x in val) + "]"
    if isinstance(val, dict):
        inner = ", ".join(f"{k} = {_toml_literal(v)}" for k, v in val.items())
        return "{ " + inner + " }"
    return json.dumps(str(val))


class NoopInjector(ConditionInjector):
    kind = "none"

    def inject(
        self, workspace: Path, control: Path, ctx: InjectionContext
    ) -> InjectionRecord:
        _ = workspace, control
        params = ctx.condition_spec.get("params") or {}
        deny = ["Skill"] if params.get("deny_skill") else []
        return InjectionRecord(
            prompt_prefix=str(ctx.condition_spec.get("prompt_prefix") or ""),
            prompt_suffix=str(ctx.condition_spec.get("prompt_suffix") or ""),
            extra_denied_tools=deny,
            metadata={"injector": "none"},
        )


class SkillInjector(ConditionInjector):
    kind = "skills"

    def inject(
        self, workspace: Path, control: Path, ctx: InjectionContext
    ) -> InjectionRecord:
        params = ctx.condition_spec.get("params") or {}
        mode = str(params.get("mode") or "installed")
        skills: list[str] = list(params.get("skills") or ctx.row.installed_skills or [])
        target_skill = params.get("target_skill") or ctx.row.target_skill
        preload_skill = params.get("preload_skill") or ctx.row.preload_skill

        injected_ws: list[str] = []
        cleanup: list[str] = []
        sys_files: list[str] = []
        allowed: list[str] = []
        denied: list[str] = []
        codex_overrides: list[str] = []
        preload_hash: str | None = None
        prompt_prefix = str(ctx.condition_spec.get("prompt_prefix") or "")
        prompt_suffix = str(ctx.condition_spec.get("prompt_suffix") or "")

        if mode in ("installed", "explicit"):
            allowed.append("Skill")
            rel_root = ".agents/skills" if ctx.provider == "codex" else ".claude/skills"
            skills_root = workspace / rel_root
            skills_root.mkdir(parents=True, exist_ok=True)
            for sname in skills:
                src = ctx.root / "skills" / sname
                if not src.is_dir():
                    raise FileNotFoundError(f"Missing skill directory: {src}")
                _copy_tree(src, skills_root / sname)
                injected_ws.append(f"{rel_root}/{sname}")
            cleanup.append(rel_root)
            if rel_root != ".claude/skills":
                cleanup.append(".claude/skills")
            if mode == "explicit" and target_skill and not prompt_prefix:
                prompt_prefix = (
                    f"Before implementing, invoke the `{target_skill}` skill using the Skill tool "
                    "and follow its instructions and references for this task."
                )
        elif mode == "preloaded":
            denied.append("Skill")
            sname = preload_skill or target_skill
            if not sname:
                raise ValueError("SkillInjector mode='preloaded' requires preload_skill or target_skill.")
            preload_src = ctx.root / "skills" / str(sname) / "SKILL.md"
            if not preload_src.is_file():
                raise FileNotFoundError(f"Missing preload SKILL.md: {preload_src}")
            preload_dst = control / "preload-skill.md"
            shutil.copyfile(preload_src, preload_dst)
            preload_hash = sha256_file(preload_dst)
            sys_files.append("preload-skill.md")
            if ctx.provider == "codex":
                dev_text = preload_src.read_text(encoding="utf-8")
                codex_overrides.append(f"developer_instructions={_toml_literal(dev_text)}")

        return InjectionRecord(
            injected_workspace_paths=injected_ws,
            cleanup_before_diff=cleanup,
            system_prompt_files=sys_files,
            prompt_prefix=prompt_prefix,
            prompt_suffix=prompt_suffix,
            extra_allowed_tools=allowed,
            extra_denied_tools=denied,
            codex_config_overrides=codex_overrides,
            preload_sha256=preload_hash,
            metadata={
                "injector": "skills",
                "mode": mode,
                "installed_skills": skills,
                "preload_skill": preload_skill if mode == "preloaded" else None,
            },
        )


class ContextRulesInjector(ConditionInjector):
    kind = "context_rules"

    def inject(
        self, workspace: Path, control: Path, ctx: InjectionContext
    ) -> InjectionRecord:
        params = ctx.condition_spec.get("params") or {}
        files = list(params.get("files") or [])
        sys_files_cfg = list(params.get("system_prompt_files") or [])
        inline_content = params.get("inline_content")
        inline_dest = str(params.get("inline_dest") or "CLAUDE.md")

        injected_ws: list[str] = []
        cleanup: list[str] = []
        baseline_commit: list[str] = []
        sys_files: list[str] = []
        codex_overrides: list[str] = []
        mounted_rules: list[str] = []
        memory_files: list[str] = []
        preload_hash: str | None = None

        if inline_content is not None:
            files.append(
                {
                    "content": str(inline_content),
                    "dest": inline_dest,
                    "commit_into_baseline": bool(params.get("commit_into_baseline", False)),
                    "cleanup_before_diff": bool(params.get("cleanup_before_diff", True)),
                }
            )

        for entry in files:
            dest_rel = str(entry["dest"]).lstrip("/")
            dst = workspace / dest_rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            if entry.get("src"):
                src = ctx.root / str(entry["src"])
                if not src.is_file():
                    raise FileNotFoundError(f"Missing context/rules source file: {src}")
                shutil.copyfile(src, dst)
            elif "content" in entry:
                dst.write_text(str(entry["content"]), encoding="utf-8")
            else:
                raise ValueError(f"ContextRulesInjector file entry requires 'src' or 'content': {entry}")

            injected_ws.append(dest_rel)
            commit_base = bool(entry.get("commit_into_baseline", False))
            should_clean = bool(entry.get("cleanup_before_diff", not commit_base))
            if commit_base:
                baseline_commit.append(dest_rel)
                memory_files.append(dest_rel)
            else:
                mounted_rules.append(dest_rel)
            if should_clean:
                cleanup.append(dest_rel)

        for idx, rel_src in enumerate(sys_files_cfg, start=1):
            src = ctx.root / str(rel_src)
            if not src.is_file():
                raise FileNotFoundError(f"Missing system_prompt_file: {src}")
            cname = f"context-system-{idx}.md"
            dst = control / cname
            shutil.copyfile(src, dst)
            sys_files.append(cname)
            if preload_hash is None:
                preload_hash = sha256_file(dst)
            if ctx.provider == "codex":
                codex_overrides.append(
                    f"developer_instructions={_toml_literal(src.read_text(encoding='utf-8'))}"
                )

        return InjectionRecord(
            injected_workspace_paths=injected_ws,
            cleanup_before_diff=cleanup,
            baseline_commit_paths=baseline_commit,
            system_prompt_files=sys_files,
            prompt_prefix=str(ctx.condition_spec.get("prompt_prefix") or ""),
            prompt_suffix=str(ctx.condition_spec.get("prompt_suffix") or ""),
            codex_config_overrides=codex_overrides,
            preload_sha256=preload_hash,
            metadata={
                "injector": "context_rules",
                "mounted_rules": mounted_rules,
                "memory_files": memory_files,
                "system_prompt_files": sys_files,
            },
        )


class HookInjector(ConditionInjector):
    kind = "hooks"

    def inject(
        self, workspace: Path, control: Path, ctx: InjectionContext
    ) -> InjectionRecord:
        params = ctx.condition_spec.get("params") or {}
        hook_scripts = list(params.get("scripts") or [])
        hooks_cfg: dict[str, list[dict[str, Any]]] = dict(params.get("hooks") or {})
        mount_in_workspace = bool(params.get("mount_in_workspace", False))

        injected_ws: list[str] = []
        cleanup: list[str] = []
        copied_scripts: list[str] = []
        codex_overrides: list[str] = []

        control_hooks_dir = control / "exp_hooks"
        if hook_scripts:
            control_hooks_dir.mkdir(parents=True, exist_ok=True)

        for item in hook_scripts:
            src = ctx.root / str(item["src"])
            if not src.is_file():
                raise FileNotFoundError(f"Missing hook script: {src}")
            name = str(item.get("name") or src.name)
            dst_ctrl = control_hooks_dir / name
            shutil.copyfile(src, dst_ctrl)
            dst_ctrl.chmod(0o755)
            copied_scripts.append(f"/control/exp_hooks/{name}")
            if mount_in_workspace:
                ws_rel = f".claude/hooks/{name}"
                dst_ws = workspace / ws_rel
                dst_ws.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(src, dst_ws)
                dst_ws.chmod(0o755)
                injected_ws.append(ws_rel)
                cleanup.append(".claude/hooks")

        if hooks_cfg and ctx.provider == "codex":
            # Codex supports hooks.json inside CODEX_HOME or workspace .codex/hooks.json
            ws_codex_hooks = workspace / ".codex" / "hooks.json"
            ws_codex_hooks.parent.mkdir(parents=True, exist_ok=True)
            ws_codex_hooks.write_text(
                json.dumps({"hooks": hooks_cfg}, indent=2), encoding="utf-8"
            )
            injected_ws.append(".codex/hooks.json")
            cleanup.append(".codex")
            codex_overrides.append("features.codex_hooks=true")

        return InjectionRecord(
            injected_workspace_paths=injected_ws,
            cleanup_before_diff=cleanup,
            prompt_prefix=str(ctx.condition_spec.get("prompt_prefix") or ""),
            prompt_suffix=str(ctx.condition_spec.get("prompt_suffix") or ""),
            extra_hooks=hooks_cfg,
            codex_config_overrides=codex_overrides,
            metadata={
                "injector": "hooks",
                "injected_hooks": list(hooks_cfg.keys()),
                "hook_scripts": copied_scripts,
            },
        )


class McpInjector(ConditionInjector):
    kind = "mcp"

    def inject(
        self, workspace: Path, control: Path, ctx: InjectionContext
    ) -> InjectionRecord:
        _ = workspace
        params = ctx.condition_spec.get("params") or {}
        servers: dict[str, Any] = dict(params.get("servers") or {})
        server_files = list(params.get("server_files") or [])
        explicit_tools = list(params.get("allowed_tools") or [])

        if server_files:
            srv_dir = control / "mcp_servers"
            srv_dir.mkdir(parents=True, exist_ok=True)
            for item in server_files:
                src = ctx.root / str(item["src"])
                if not src.is_file():
                    raise FileNotFoundError(f"Missing MCP server file: {src}")
                name = str(item.get("name") or src.name)
                dst = srv_dir / name
                shutil.copyfile(src, dst)
                dst.chmod(0o755)

        allowed: list[str] = list(explicit_tools)
        codex_overrides: list[str] = []
        for sname, scfg in servers.items():
            if not explicit_tools:
                allowed.append(f"mcp__{sname}__*")
            for k, v in (scfg or {}).items():
                codex_overrides.append(f"mcp_servers.{sname}.{k}={_toml_literal(v)}")

        return InjectionRecord(
            prompt_prefix=str(ctx.condition_spec.get("prompt_prefix") or ""),
            prompt_suffix=str(ctx.condition_spec.get("prompt_suffix") or ""),
            extra_allowed_tools=allowed,
            mcp_servers=servers,
            codex_config_overrides=codex_overrides,
            metadata={
                "injector": "mcp",
                "mcp_servers": sorted(servers.keys()),
                "target_server": params.get("target_server") or ctx.row.target_mechanism,
            },
        )


class CompositeInjector(ConditionInjector):
    kind = "composite"

    def inject(
        self, workspace: Path, control: Path, ctx: InjectionContext
    ) -> InjectionRecord:
        from evalcore.injectors.registry import get_injector

        params = ctx.condition_spec.get("params") or {}
        sub_specs = list(params.get("injectors") or [])
        record = InjectionRecord(
            prompt_prefix=str(ctx.condition_spec.get("prompt_prefix") or ""),
            prompt_suffix=str(ctx.condition_spec.get("prompt_suffix") or ""),
        )
        for sub in sub_specs:
            kind = str(sub.get("injector") or "none")
            sub_ctx = ctx.model_copy(update={"condition_spec": sub})
            part = get_injector(kind).inject(workspace, control, sub_ctx)
            record = record.merge(part)
        return record
