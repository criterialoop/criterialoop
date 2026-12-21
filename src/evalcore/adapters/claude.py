"""Claude Code CLI AgentAdapter with atomic `.credentials.json` sync and host flock."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

from evalcore.adapters.base import (
    AdapterRunContext,
    AgentAdapter,
    NormalizedEvent,
    SessionTelemetry,
    provider_auth_lock,
)
from evalcore.schemas import TokenUsage

BUILTIN_DENIED_SKILLS = ("Skill(design)", "Skill(doctor)", "Skill(plugin-authoring)")
BASE_ALLOWED_TOOLS = ("Read", "Write", "Edit", "MultiEdit", "Glob", "Grep", "Bash")


def _iter_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    events: list[dict[str, Any]] = []
    with path.open("r", encoding="utf-8", errors="replace") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(obj, dict):
                events.append(obj)
    return events


def _stringify_content(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, dict):
                if item.get("type") == "text":
                    parts.append(str(item.get("text", "")))
                else:
                    parts.append(json.dumps(item, ensure_ascii=False))
            else:
                parts.append(str(item))
        return "\n".join(parts)
    return "" if content is None else json.dumps(content, ensure_ascii=False)


def build_claude_settings(ctx: AdapterRunContext) -> dict[str, Any]:
    """Build strict per-run Claude Code settings + merged capture and condition hooks."""
    tools = list(BASE_ALLOWED_TOOLS)
    for t in ctx.injection.extra_allowed_tools:
        if t not in tools:
            tools.append(t)

    deny = [
        "Agent",
        "Task",
        "WebSearch",
        "WebFetch",
        "NotebookEdit",
        *BUILTIN_DENIED_SKILLS,
    ]
    for d in ctx.injection.extra_denied_tools:
        if d not in deny:
            deny.append(d)
    # Remove any explicitly denied tool from allow list
    deny_set = set(deny)
    tools = [t for t in tools if t not in deny_set]

    capture_hook_cmd = "python3 /control/capture_hook.py /capture/hook-events.jsonl"
    hooks: dict[str, list[dict[str, Any]]] = {
        "PreToolUse": [
            {"matcher": "*", "hooks": [{"type": "command", "command": capture_hook_cmd}]}
        ],
        "PostToolUse": [
            {"matcher": "*", "hooks": [{"type": "command", "command": capture_hook_cmd}]}
        ],
    }
    for event_name, entries in ctx.injection.extra_hooks.items():
        hooks.setdefault(event_name, []).extend(entries)

    return {
        "permissions": {"defaultMode": "dontAsk", "allow": tools, "deny": deny},
        "disableBundledSkills": True,
        "disableClaudeAiConnectors": True,
        "hooks": hooks,
    }


def build_claude_ephemeral_wrapper(*, persist_session: bool = False) -> str:
    """Wrap container command to isolate HOME/CLAUDE_CONFIG_DIR and sync ONLY `.credentials.json`."""
    if persist_session:
        config_init = """EPHEMERAL_CLAUDE_DIR="/ephemeral-session/claude-config"
mkdir -p "${EPHEMERAL_CLAUDE_DIR}"
if [ -d "/claude-auth-sync" ] && [ ! -f "${EPHEMERAL_CLAUDE_DIR}/.credentials.json" ]; then
  cp -a /claude-auth-sync/. "${EPHEMERAL_CLAUDE_DIR}/" 2>/dev/null || true
fi"""
    else:
        config_init = """EPHEMERAL_CLAUDE_DIR="/tmp/claude-ephemeral-$$"
mkdir -p "${EPHEMERAL_CLAUDE_DIR}"
if [ -d "/claude-auth-sync" ]; then
  cp -a /claude-auth-sync/. "${EPHEMERAL_CLAUDE_DIR}/" 2>/dev/null || true
fi"""

    return f"""#!/usr/bin/env bash
set -euo pipefail

{config_init}

BEFORE_SHA=""
if [ -f "${{EPHEMERAL_CLAUDE_DIR}}/.credentials.json" ]; then
  BEFORE_SHA="$(sha256sum "${{EPHEMERAL_CLAUDE_DIR}}/.credentials.json" 2>/dev/null | awk '{{print $1}}' || true)"
fi

export CLAUDE_CONFIG_DIR="${{EPHEMERAL_CLAUDE_DIR}}"
export HOME="/tmp/home-ephemeral-$$"
mkdir -p "${{HOME}}"
export GIT_CONFIG_GLOBAL=/dev/null
export GIT_CONFIG_NOSYSTEM=1

set +e
"$@" < /control/prompt.txt
RC=$?
set -e

if [ -s "${{EPHEMERAL_CLAUDE_DIR}}/.credentials.json" ] && [ -d "/claude-auth-sync" ]; then
  AFTER_SHA="$(sha256sum "${{EPHEMERAL_CLAUDE_DIR}}/.credentials.json" 2>/dev/null | awk '{{print $1}}' || true)"
  if [ -n "${{AFTER_SHA}}" ] && [ "${{AFTER_SHA}}" != "${{BEFORE_SHA}}" ]; then
    if python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); assert isinstance(d, dict) and d' "${{EPHEMERAL_CLAUDE_DIR}}/.credentials.json" 2>/dev/null; then
      TMP_CRED="/claude-auth-sync/.credentials.json.tmp.$$"
      if cp "${{EPHEMERAL_CLAUDE_DIR}}/.credentials.json" "${{TMP_CRED}}" 2>/dev/null; then
        chmod 600 "${{TMP_CRED}}" 2>/dev/null || true
        mv -f "${{TMP_CRED}}" /claude-auth-sync/.credentials.json 2>/dev/null || rm -f "${{TMP_CRED}}" 2>/dev/null || true
      fi
    fi
  fi
fi

exit "${{RC}}"
"""


class ClaudeAdapter(AgentAdapter):
    provider = "claude"
    default_auth_volume = "evalcore-claude-auth"

    def auth_mount_spec(self, volume: str) -> str:
        return f"{volume}:/claude-auth-sync:rw"

    def check_auth_volume(
        self, image: str, volume: str, *, lock_dir: Path | None = None
    ) -> tuple[bool, dict[str, Any]]:
        inspect_proc = subprocess.run(
            ["docker", "volume", "inspect", volume],
            capture_output=True,
            text=True,
            check=False,
        )
        if inspect_proc.returncode != 0:
            return False, {"loggedIn": False, "error": f"Docker volume '{volume}' does not exist yet."}

        def _run_check() -> subprocess.CompletedProcess[str]:
            return subprocess.run(
                [
                    "docker",
                    "run",
                    "--rm",
                    "-v",
                    f"{volume}:/claude-auth-sync:rw",
                    image,
                    "bash",
                    "-lc",
                    (
                        'TMP="/tmp/auth-check-$$"; mkdir -p "$TMP"; '
                        'cp -a /claude-auth-sync/. "$TMP/" 2>/dev/null || true; '
                        'BEFORE_SHA=""; '
                        'if [ -f "$TMP/.credentials.json" ]; then '
                        'BEFORE_SHA="$(sha256sum "$TMP/.credentials.json" 2>/dev/null | awk \'{print $1}\' || true)"; '
                        'fi; '
                        'set +e; CLAUDE_CONFIG_DIR="$TMP" claude auth status; RC=$?; set -e; '
                        'if [ -s "$TMP/.credentials.json" ] && [ -d "/claude-auth-sync" ]; then '
                        'AFTER_SHA="$(sha256sum "$TMP/.credentials.json" 2>/dev/null | awk \'{print $1}\' || true)"; '
                        'if [ -n "$AFTER_SHA" ] && [ "$AFTER_SHA" != "$BEFORE_SHA" ]; then '
                        'if python3 -c \'import json,sys; d=json.load(open(sys.argv[1])); assert isinstance(d, dict) and d\' "$TMP/.credentials.json" 2>/dev/null; then '
                        'TMP_CRED="/claude-auth-sync/.credentials.json.tmp.$$"; '
                        'if cp "$TMP/.credentials.json" "$TMP_CRED" 2>/dev/null; then '
                        'chmod 600 "$TMP_CRED" 2>/dev/null || true; '
                        'mv -f "$TMP_CRED" /claude-auth-sync/.credentials.json 2>/dev/null || rm -f "$TMP_CRED" 2>/dev/null || true; '
                        'fi; fi; fi; fi; '
                        'exit "$RC"'
                    ),
                ],
                capture_output=True,
                text=True,
                check=False,
            )

        if lock_dir is not None:
            with provider_auth_lock(lock_dir, self.provider):
                proc = _run_check()
        else:
            proc = _run_check()

        raw_out = proc.stdout.strip()
        if raw_out.startswith("{"):
            try:
                data = json.loads(raw_out)
                if isinstance(data, dict):
                    return bool(data.get("loggedIn")), data
            except json.JSONDecodeError:
                pass
        return False, {
            "loggedIn": False,
            "returncode": proc.returncode,
            "raw": (proc.stdout + "\n" + proc.stderr).strip(),
        }

    def login_volume(
        self, image: str, volume: str, *, lock_dir: Path | None = None
    ) -> None:
        subprocess.run(["docker", "volume", "create", volume], check=True)
        subprocess.run(
            [
                "docker",
                "run",
                "--rm",
                "--user",
                "root",
                "-v",
                f"{volume}:/claude-auth",
                image,
                "chown",
                "-R",
                "runner:runner",
                "/claude-auth",
            ],
            check=True,
        )
        print(
            f"Opening interactive Claude login inside volume '{volume}'. "
            "Complete browser sign-in to persist credentials cleanly."
        )
        subprocess.run(
            [
                "docker",
                "run",
                "--rm",
                "-it",
                "-v",
                f"{volume}:/claude-auth",
                "-e",
                "CLAUDE_CONFIG_DIR=/claude-auth",
                image,
                "claude",
                "auth",
                "login",
            ],
            check=True,
        )
        logged_in, auth_info = self.check_auth_volume(image, volume, lock_dir=lock_dir)
        print(f"Auth status for volume '{volume}':", json.dumps(auth_info, indent=2))
        if not logged_in:
            raise RuntimeError(
                f"Claude authentication did not persist in volume '{volume}' (loggedIn={auth_info.get('loggedIn')})."
            )

    def build_auth_wrapper(self, *, persist_session: bool = False) -> str:
        return build_claude_ephemeral_wrapper(persist_session=persist_session)

    def prepare_control(self, ctx: AdapterRunContext, assets_dir: Path) -> None:
        ctx.control_dir.mkdir(parents=True, exist_ok=True)
        settings = build_claude_settings(ctx)
        (ctx.control_dir / "settings.json").write_text(
            json.dumps(settings, indent=2), encoding="utf-8"
        )
        mcp_payload = {"mcpServers": ctx.injection.mcp_servers}
        (ctx.control_dir / "mcp.json").write_text(
            json.dumps(mcp_payload, indent=2) + "\n", encoding="utf-8"
        )
        hook_src = assets_dir / "capture_hook.py"
        if hook_src.is_file():
            shutil.copyfile(hook_src, ctx.control_dir / "capture_hook.py")
        wrapper = self.build_auth_wrapper(persist_session=(ctx.persist_session_dir is not None))
        wrapper_path = ctx.control_dir / "run-wrapper.sh"
        wrapper_path.write_text(wrapper, encoding="utf-8")
        wrapper_path.chmod(0o755)
        (ctx.control_dir / "prompt.txt").write_text(ctx.prompt_text, encoding="utf-8")

    def build_command(self, ctx: AdapterRunContext) -> list[str]:
        settings = build_claude_settings(ctx)
        tools_csv = ",".join(settings["permissions"]["allow"])
        model = ctx.model or ctx.row.model
        effort = ctx.effort or ctx.row.effort

        args = [
            "claude",
            "-p",
            "--model",
            model,
            "--effort",
            effort,
            "--max-turns",
            str(ctx.max_turns),
            "--output-format",
            "stream-json",
            "--verbose",
            "--include-partial-messages",
            "--setting-sources",
            "project",
            "--settings",
            "/control/settings.json",
            "--strict-mcp-config",
            "--mcp-config",
            "/control/mcp.json",
            "--no-chrome",
            "--permission-mode",
            "dontAsk",
            "--tools",
            tools_csv,
        ]
        if ctx.persist_session_dir is None:
            args.append("--no-session-persistence")
        if ctx.resume_session_id:
            args.extend(["--resume", ctx.resume_session_id])
        if "Skill" in settings["permissions"]["deny"]:
            args.append("--disable-slash-commands")
        for rel_sys in ctx.injection.system_prompt_files:
            args.extend(["--append-system-prompt-file", f"/control/{rel_sys}"])
        return args

    def docker_env(self, ctx: AdapterRunContext) -> dict[str, str]:
        env = {
            "GIT_CONFIG_GLOBAL": "/dev/null",
            "GIT_CONFIG_NOSYSTEM": "1",
            "CLAUDE_CODE_DISABLE_BUNDLED_SKILLS": "1",
            "DISABLE_DOCTOR_COMMAND": "1",
            "DISABLE_PLUGIN_AUTOLOAD": "1",
        }
        env.update(ctx.extra_env)
        return env

    def parse_telemetry(self, session_jsonl: Path) -> SessionTelemetry:
        events = _iter_jsonl(session_jsonl)
        models: set[str] = set()
        final_result: dict[str, Any] | None = None
        session_id: str | None = None

        for ev in events:
            if isinstance(ev.get("session_id"), str) and ev["session_id"]:
                session_id = ev["session_id"]
            if ev.get("type") == "assistant":
                msg = ev.get("message")
                if isinstance(msg, dict):
                    model = msg.get("model")
                    if isinstance(model, str) and model.startswith("claude-"):
                        models.add(model)
            elif ev.get("type") == "result":
                final_result = ev

        tokens: TokenUsage | None = None
        terminal_subtype: str | None = None
        provider_cost: float | None = None
        is_error = False
        result_msg: str | None = None
        if final_result:
            terminal_subtype = final_result.get("subtype")
            is_error = bool(final_result.get("is_error"))
            raw_res = str(final_result.get("result") or "").strip()
            result_msg = raw_res or None
            raw_cost = final_result.get("total_cost_usd")
            provider_cost = float(raw_cost) if isinstance(raw_cost, (int, float)) else None
            usage = final_result.get("usage")
            if isinstance(usage, dict):
                tokens = TokenUsage(
                    input_tokens=int(usage.get("input_tokens") or 0),
                    cache_creation_input_tokens=int(usage.get("cache_creation_input_tokens") or 0),
                    cache_read_input_tokens=int(usage.get("cache_read_input_tokens") or 0),
                    output_tokens=int(usage.get("output_tokens") or 0),
                )
        return SessionTelemetry(
            actual_models=sorted(models),
            tokens=tokens,
            terminal_subtype=terminal_subtype,
            provider_cost_usd=provider_cost,
            session_id=session_id,
            is_error=is_error,
            result_message=result_msg,
        )

    def normalize_events(self, session_jsonl: Path) -> list[NormalizedEvent]:
        out: list[NormalizedEvent] = []
        turn = 0
        for ev in _iter_jsonl(session_jsonl):
            etype = ev.get("type")
            if etype == "system" and ev.get("subtype") == "init":
                out.append(
                    NormalizedEvent(
                        kind="system_init",
                        visible_skills=list(ev.get("skills") or []),
                        visible_tools=list(ev.get("tools") or []),
                        raw=ev,
                    )
                )
                continue
            if etype == "rate_limit_event":
                out.append(NormalizedEvent(kind="rate_limit", raw=ev))
                continue
            if etype == "result":
                out.append(
                    NormalizedEvent(
                        kind="result",
                        content=str(ev.get("result") or ""),
                        is_error=bool(ev.get("is_error")),
                        raw=ev,
                    )
                )
                continue

            msg = ev.get("message")
            if not isinstance(msg, dict) or not isinstance(msg.get("content"), list):
                continue

            if etype == "assistant":
                turn += 1
                model = msg.get("model") if isinstance(msg.get("model"), str) else None
                out.append(NormalizedEvent(kind="assistant_turn", turn_index=turn, model=model, raw=ev))
                for block in msg["content"]:
                    if not isinstance(block, dict):
                        continue
                    btype = block.get("type")
                    if btype == "thinking":
                        out.append(
                            NormalizedEvent(
                                kind="thinking",
                                turn_index=turn,
                                content=str(block.get("thinking") or ""),
                                model=model,
                                raw=block,
                            )
                        )
                    elif btype == "text":
                        out.append(
                            NormalizedEvent(
                                kind="text",
                                turn_index=turn,
                                content=str(block.get("text") or ""),
                                model=model,
                                raw=block,
                            )
                        )
                    elif btype == "tool_use":
                        out.append(
                            NormalizedEvent(
                                kind="tool_use",
                                turn_index=turn,
                                tool_use_id=str(block.get("id") or ""),
                                tool_name=str(block.get("name") or "unknown"),
                                tool_input=(
                                    block.get("input") if isinstance(block.get("input"), dict) else {}
                                ),
                                model=model,
                                raw=block,
                            )
                        )
            elif etype == "user":
                for block in msg["content"]:
                    if not isinstance(block, dict) or block.get("type") != "tool_result":
                        continue
                    out.append(
                        NormalizedEvent(
                            kind="tool_result",
                            tool_use_id=str(block.get("tool_use_id") or ""),
                            content=_stringify_content(block.get("content")),
                            is_error=bool(block.get("is_error")),
                            raw=block,
                        )
                    )
        return out

    def detect_quota_rejection(
        self, session_jsonl: Path, stderr_text: str
    ) -> tuple[bool, int]:
        import time as _time

        for ev in _iter_jsonl(session_jsonl):
            if (
                ev.get("type") == "rate_limit_event"
                and (ev.get("rate_limit_info") or {}).get("status") == "rejected"
            ):
                resets_at = (ev.get("rate_limit_info") or {}).get("resetsAt")
                if isinstance(resets_at, (int, float)):
                    wait = max(60, int(resets_at - _time.time()) + 30)
                    return True, min(wait, 6 * 3600)
                return True, 900

        low = stderr_text.lower()
        if "rate limit" in low or ("limit" in low and "resets" in low):
            m = re.search(r"(\d+)\s*(minute|min|hour|hr)", low)
            if m:
                n = int(m.group(1))
                wait = n * 3600 if m.group(2).startswith("h") else n * 60
                return True, max(60, min(wait + 60, 6 * 3600))
            return True, 900
        return False, 0

    def detect_auth_failure(
        self, session_jsonl: Path, stderr_text: str
    ) -> str | None:
        for ev in _iter_jsonl(session_jsonl):
            if ev.get("error") == "authentication_failed":
                return "authentication_failed"
            if ev.get("type") == "result" and ev.get("is_error") is True:
                res_str = str(ev.get("result") or "").strip()
                low_res = res_str.lower()
                if any(tok in low_res for tok in ("not logged in", "authentication", "please run /login")):
                    return res_str or "authentication_failed"
        if "not logged in" in stderr_text.lower():
            return "Not logged in (stderr)"
        return None
