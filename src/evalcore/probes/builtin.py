"""Built-in ProbeAnalyzer plugins (Skills, Rules/Memory, Hooks, MCP) & Delta calculator."""

from __future__ import annotations

import re
from collections import defaultdict
from statistics import mean
from typing import Any

import yaml

from evalcore.probes.base import MechanismExposureResult, ProbeAnalyzer, ProbeContext
from evalcore.schemas import AdherenceState, ExposureLevel, ProbeOutcome, ScoreCard


def evaluate_yaml_probes(ctx: ProbeContext) -> list[ProbeOutcome]:
    """Evaluate YAML-defined probes (`regex`, `trace_flag`, `tool_call_pattern`, `file_exists`)."""
    if not ctx.probes_path or not ctx.probes_path.is_file():
        return []
    raw = yaml.safe_load(ctx.probes_path.read_text(encoding="utf-8")) or {}
    probes = raw.get("probes") or []
    outcomes: list[ProbeOutcome] = []

    deliverable_files = (
        [str(p.relative_to(ctx.deliverables_dir)) for p in ctx.deliverables_dir.rglob("*") if p.is_file()]
        if ctx.deliverables_dir.is_dir()
        else []
    )
    deliverable_concat = "\n".join(deliverable_files)

    tool_summary_lines = [
        f"{ev.tool_name}:{ev.tool_input}" for ev in ctx.events if ev.kind == "tool_use"
    ]
    tool_concat = "\n".join(tool_summary_lines)

    for probe in probes:
        pid = str(probe["id"])
        desc = str(probe.get("description", pid))
        kind = str(probe.get("kind", "regex"))
        target = str(probe.get("target", "patch"))
        pattern = str(probe.get("pattern", ""))
        negate = bool(probe.get("negate", False))

        haystack = {
            "patch": ctx.patch_text,
            "transcript": ctx.transcript_text,
            "deliverables_list": deliverable_concat,
            "tools": tool_concat,
            "both": f"{ctx.patch_text}\n{ctx.transcript_text}",
        }.get(target, ctx.patch_text)

        state: AdherenceState = "not_applied"
        evidence = ""
        if kind == "regex" and pattern:
            match = re.search(pattern, haystack, re.MULTILINE | re.IGNORECASE)
            matched = match is not None
            if negate:
                state = "violated" if matched else "applied"
                evidence = (
                    f"Matched forbidden pattern: {match.group(0)[:80]}"
                    if matched
                    else "No violation"
                )
            else:
                state = "applied" if matched else "not_applied"
                evidence = (
                    f"Matched: {match.group(0)[:80]}"
                    if matched
                    else "Pattern not observed"
                )
        elif kind == "trace_flag":
            flag_name = str(probe.get("flag", ""))
            val = ctx.trace_meta.get(flag_name)
            if val is True:
                state, evidence = "applied", f"{flag_name}=True"
            elif val is False:
                state, evidence = "not_applied", f"{flag_name}=False"
            else:
                state, evidence = "not_applicable", f"{flag_name}=None"
        elif kind == "tool_call_pattern" and pattern:
            rx = re.compile(pattern, re.IGNORECASE)
            matched_tools = [line for line in tool_summary_lines if rx.search(line)]
            matched = bool(matched_tools)
            if negate:
                state = "violated" if matched else "applied"
                evidence = matched_tools[0][:80] if matched else "No forbidden tool call"
            else:
                state = "applied" if matched else "not_applied"
                evidence = matched_tools[0][:80] if matched else "Tool pattern not observed"
        elif kind == "file_exists":
            fpath = str(probe.get("path") or pattern)
            exists = fpath in deliverable_files or any(
                f == fpath or f.endswith(f"/{fpath}") for f in deliverable_files
            )
            if negate:
                state = "violated" if exists else "applied"
                evidence = f"Unexpected file present: {fpath}" if exists else f"Absent: {fpath}"
            else:
                state = "applied" if exists else "not_applied"
                evidence = f"File present: {fpath}" if exists else f"Missing: {fpath}"

        outcomes.append(
            ProbeOutcome(probe_id=pid, description=desc, state=state, evidence=evidence)
        )
    return outcomes


class SkillProbeAnalyzer(ProbeAnalyzer):
    mechanism_type = "skill"

    def analyze_exposure(self, ctx: ProbeContext) -> MechanismExposureResult:
        target_skill = ctx.manifest.row.target_skill or ctx.manifest.row.target_mechanism or ""
        invoked_skill_ids: dict[str, str] = {}
        succeeded_skill_names: list[str] = []
        reference_files_read: set[str] = set()
        visible_skills: set[str] = set()

        for ev in ctx.events:
            if ev.kind == "system_init":
                visible_skills.update(ev.visible_skills)
            elif ev.kind == "tool_use":
                if ev.tool_name == "Skill" and ev.tool_use_id:
                    sname = str(ev.tool_input.get("skill") or "")
                    if sname:
                        invoked_skill_ids[ev.tool_use_id] = sname
                elif ev.tool_name == "Read" and target_skill:
                    fpath = str(ev.tool_input.get("file_path") or "")
                    if (
                        f"/.claude/skills/{target_skill}/" in fpath
                        or f"/.agents/skills/{target_skill}/" in fpath
                    ) and not fpath.endswith("SKILL.md"):
                        reference_files_read.add(fpath.split(f"/{target_skill}/", 1)[-1])
            elif (
                ev.kind == "tool_result"
                and ev.tool_use_id
                and ev.tool_use_id in invoked_skill_ids
                and not ev.is_error
            ):
                succeeded_skill_names.append(invoked_skill_ids[ev.tool_use_id])

        invoked_unique = list(dict.fromkeys(succeeded_skill_names))
        wrong_distractors = [s for s in invoked_unique if s != target_skill]
        if (ctx.manifest.row.condition == "C2" or (ctx.manifest.row.condition_spec.get("params") or {}).get("mode") == "preloaded") and ctx.manifest.preload_sha256:
            exposure: ExposureLevel = "preloaded"
        elif target_skill and target_skill in invoked_unique and reference_files_read:
            exposure = "references_read"
        elif target_skill and target_skill in invoked_unique:
            exposure = "invoked_target"
        elif wrong_distractors:
            exposure = "invoked_wrong_distractor"
        elif (target_skill and target_skill in visible_skills) or ctx.manifest.row.installed_skills:
            exposure = "metadata_only"
        else:
            exposure = "none"

        return MechanismExposureResult(
            mechanism_type="skill",
            level=exposure,
            targets_triggered=invoked_unique,
            wrong_triggered=wrong_distractors,
            deep_artifacts=sorted(reference_files_read),
        )

    def evaluate_probes(self, ctx: ProbeContext) -> list[ProbeOutcome]:
        return evaluate_yaml_probes(ctx)


class RulesMemoryProbeAnalyzer(ProbeAnalyzer):
    mechanism_type = "context_rules"

    def analyze_exposure(self, ctx: ProbeContext) -> MechanismExposureResult:
        meta = ctx.manifest.injection_metadata or {}
        mounted_rules = list(meta.get("mounted_rules") or [])
        memory_files = list(meta.get("memory_files") or [])
        sys_files = list(meta.get("system_prompt_files") or [])
        all_targets = [*mounted_rules, *memory_files]

        read_targets: list[str] = []
        updated_memory: list[str] = []
        for ev in ctx.events:
            if ev.kind == "tool_use":
                fpath = str(ev.tool_input.get("file_path") or ev.tool_input.get("path") or "")
                cmd = str(ev.tool_input.get("command") or "")
                for t in all_targets:
                    if t in fpath or t in cmd:
                        if ev.tool_name in ("Write", "Edit", "MultiEdit"):
                            updated_memory.append(t)
                        else:
                            read_targets.append(t)
        # Also detect patch changes to memory files
        for mf in memory_files:
            if mf in ctx.patch_text and mf not in updated_memory:
                updated_memory.append(mf)

        if sys_files and not all_targets:
            level: ExposureLevel = "preloaded"
        elif updated_memory:
            level = "deep_used"
        elif read_targets:
            level = "triggered_target"
        elif sys_files:
            level = "preloaded"
        elif all_targets:
            level = "available"
        else:
            level = "none"

        return MechanismExposureResult(
            mechanism_type="context_rules",
            level=level,
            targets_triggered=list(dict.fromkeys(read_targets)),
            deep_artifacts=list(dict.fromkeys(updated_memory)),
        )

    def evaluate_probes(self, ctx: ProbeContext) -> list[ProbeOutcome]:
        return evaluate_yaml_probes(ctx)


class HookProbeAnalyzer(ProbeAnalyzer):
    mechanism_type = "hooks"

    def analyze_exposure(self, ctx: ProbeContext) -> MechanismExposureResult:
        meta = ctx.manifest.injection_metadata or {}
        injected_hooks = list(meta.get("injected_hooks") or [])
        total_triggers = len(ctx.hook_events)
        block_count = 0
        custom_events: list[str] = []

        for hev in ctx.hook_events:
            if hev.get("is_error") or hev.get("decision") in ("block", "deny"):
                block_count += 1
            hname = str(hev.get("hook_event_name") or "")
            if hname and hname in injected_hooks:
                custom_events.append(hname)

        # Also check custom hook output files in deliverables or capture
        if block_count > 0 or custom_events:
            level: ExposureLevel = "deep_used" if block_count > 0 else "triggered_target"
        elif injected_hooks:
            level = "available"
        else:
            level = "none"

        return MechanismExposureResult(
            mechanism_type="hooks",
            level=level,
            targets_triggered=list(dict.fromkeys(custom_events)),
            extra={"hook_trigger_count": total_triggers, "hook_block_count": block_count},
        )

    def evaluate_probes(self, ctx: ProbeContext) -> list[ProbeOutcome]:
        return evaluate_yaml_probes(ctx)


class McpProbeAnalyzer(ProbeAnalyzer):
    mechanism_type = "mcp"

    def analyze_exposure(self, ctx: ProbeContext) -> MechanismExposureResult:
        meta = ctx.manifest.injection_metadata or {}
        configured_servers = list(meta.get("mcp_servers") or [])
        target_server = str(
            meta.get("target_server") or ctx.manifest.row.target_mechanism or ""
        )

        mcp_calls: list[str] = []
        target_calls: list[str] = []
        wrong_calls: list[str] = []
        succeeded_target_calls: list[str] = []
        call_server_by_id: dict[str, tuple[str, str]] = {}

        for ev in ctx.events:
            if ev.kind == "tool_use" and ev.tool_name and ev.tool_name.startswith("mcp__"):
                parts = ev.tool_name.split("__", 2)
                server = parts[1] if len(parts) > 1 else ""
                mcp_calls.append(ev.tool_name)
                if ev.tool_use_id:
                    call_server_by_id[ev.tool_use_id] = (server, ev.tool_name)
                if not target_server or server == target_server:
                    target_calls.append(ev.tool_name)
                else:
                    wrong_calls.append(ev.tool_name)
            elif ev.kind == "tool_result" and ev.tool_use_id in call_server_by_id:
                server, tname = call_server_by_id[ev.tool_use_id]
                if not ev.is_error and (not target_server or server == target_server):
                    succeeded_target_calls.append(tname)

        if len(set(succeeded_target_calls)) >= 2:
            level: ExposureLevel = "deep_used"
        elif target_calls:
            level = "triggered_target"
        elif wrong_calls:
            level = "triggered_wrong"
        elif configured_servers:
            level = "metadata_only"
        else:
            level = "none"

        return MechanismExposureResult(
            mechanism_type="mcp",
            level=level,
            targets_triggered=list(dict.fromkeys(target_calls)),
            wrong_triggered=list(dict.fromkeys(wrong_calls)),
            deep_artifacts=list(dict.fromkeys(succeeded_target_calls)),
            extra={"mcp_calls": mcp_calls},
        )

    def evaluate_probes(self, ctx: ProbeContext) -> list[ProbeOutcome]:
        return evaluate_yaml_probes(ctx)


_ANALYZERS: dict[str, ProbeAnalyzer] = {
    "skill": SkillProbeAnalyzer(),
    "skills": SkillProbeAnalyzer(),
    "context_rules": RulesMemoryProbeAnalyzer(),
    "rules": RulesMemoryProbeAnalyzer(),
    "memory": RulesMemoryProbeAnalyzer(),
    "hooks": HookProbeAnalyzer(),
    "mcp": McpProbeAnalyzer(),
}


def register_probe_analyzer(kind: str, analyzer: ProbeAnalyzer) -> None:
    _ANALYZERS[kind.lower()] = analyzer


def get_probe_analyzer(kind: str | None) -> ProbeAnalyzer:
    key = (kind or "skill").lower()
    if key in _ANALYZERS:
        return _ANALYZERS[key]
    return SkillProbeAnalyzer()


def compute_exposure_adherence_delta(
    cards: list[ScoreCard], *, baseline_condition: str = "A"
) -> dict[str, dict[str, Any]]:
    """Compute Exposure -> Adherence -> Delta summary across conditions relative to baseline."""
    by_cond: dict[str, list[ScoreCard]] = defaultdict(list)
    for c in cards:
        by_cond[c.condition].append(c)

    exposed_levels = {
        "invoked_target",
        "triggered_target",
        "references_read",
        "deep_used",
        "preloaded",
    }

    def _stats(group: list[ScoreCard]) -> dict[str, Any]:
        prod = [c.product_score for c in group if c.product_score is not None]
        proc = [c.process_score for c in group if c.process_score is not None]
        adh = [c.adherence_rate for c in group if c.adherence_rate is not None]
        exp_hits = [
            1.0
            for c in group
            if c.mechanism_exposure in exposed_levels or c.skill_exposure in exposed_levels
        ]
        exposed_adh = [
            c.adherence_rate
            for c in group
            if c.adherence_rate is not None
            and (c.mechanism_exposure in exposed_levels or c.skill_exposure in exposed_levels)
        ]
        return {
            "n": len(group),
            "exposure_rate": round(len(exp_hits) / len(group), 4) if group else None,
            "adherence_rate": round(mean(adh), 4) if adh else None,
            "adherence_given_exposed": round(mean(exposed_adh), 4) if exposed_adh else None,
            "avg_product": round(mean(prod), 4) if prod else None,
            "avg_process": round(mean(proc), 4) if proc else None,
        }

    base_stats = _stats(by_cond.get(baseline_condition, []))
    summary: dict[str, dict[str, Any]] = {}
    for cond, group in by_cond.items():
        st = _stats(group)
        st["delta_adherence"] = (
            round(st["adherence_rate"] - base_stats["adherence_rate"], 4)
            if st["adherence_rate"] is not None and base_stats["adherence_rate"] is not None
            else None
        )
        st["delta_product"] = (
            round(st["avg_product"] - base_stats["avg_product"], 4)
            if st["avg_product"] is not None and base_stats["avg_product"] is not None
            else None
        )
        st["delta_process"] = (
            round(st["avg_process"] - base_stats["avg_process"], 4)
            if st["avg_process"] is not None and base_stats["avg_process"] is not None
            else None
        )
        summary[cond] = st
    return summary
