"""OpenAI Codex CLI AgentAdapter (`codex exec --json` + separate auth volume)."""

from __future__ import annotations

import json
import re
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


def build_codex_ephemeral_wrapper(*, persist_session: bool = False) -> str:
    """Wrap container command with ephemeral HOME/CODEX_HOME and atomic `auth.json` sync."""
    if persist_session:
        codex_init = """EPHEMERAL_CODEX_DIR="/ephemeral-session/codex-home"
mkdir -p "${EPHEMERAL_CODEX_DIR}"
if [ -f "/codex-auth-sync/auth.json" ] && [ ! -f "${EPHEMERAL_CODEX_DIR}/auth.json" ]; then
  cp "/codex-auth-sync/auth.json" "${EPHEMERAL_CODEX_DIR}/auth.json" 2>/dev/null || true
fi"""
    else:
        codex_init = """EPHEMERAL_CODEX_DIR="/home/runner/.codex-ephemeral-$$"
mkdir -p "${EPHEMERAL_CODEX_DIR}"
if [ -f "/codex-auth-sync/auth.json" ]; then
  cp "/codex-auth-sync/auth.json" "${EPHEMERAL_CODEX_DIR}/auth.json" 2>/dev/null || true
fi"""

    return f"""#!/usr/bin/env bash
set -euo pipefail

{codex_init}

BEFORE_SHA=""
if [ -f "${{EPHEMERAL_CODEX_DIR}}/auth.json" ]; then
  BEFORE_SHA="$(sha256sum "${{EPHEMERAL_CODEX_DIR}}/auth.json" 2>/dev/null | awk '{{print $1}}' || true)"
fi

export CODEX_HOME="${{EPHEMERAL_CODEX_DIR}}"
export HOME="/tmp/home-ephemeral-$$"
mkdir -p "${{HOME}}"
export GIT_CONFIG_GLOBAL=/dev/null
export GIT_CONFIG_NOSYSTEM=1

set +e
"$@" < /control/prompt.txt
RC=$?
set -e

if [ -s "${{EPHEMERAL_CODEX_DIR}}/auth.json" ] && [ -d "/codex-auth-sync" ]; then
  AFTER_SHA="$(sha256sum "${{EPHEMERAL_CODEX_DIR}}/auth.json" 2>/dev/null | awk '{{print $1}}' || true)"
  if [ -n "${{AFTER_SHA}}" ] && [ "${{AFTER_SHA}}" != "${{BEFORE_SHA}}" ]; then
    if python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); assert isinstance(d, dict) and d' "${{EPHEMERAL_CODEX_DIR}}/auth.json" 2>/dev/null; then
      TMP_AUTH="/codex-auth-sync/auth.json.tmp.$$"
      if cp "${{EPHEMERAL_CODEX_DIR}}/auth.json" "${{TMP_AUTH}}" 2>/dev/null; then
        chmod 600 "${{TMP_AUTH}}" 2>/dev/null || true
        mv -f "${{TMP_AUTH}}" /codex-auth-sync/auth.json 2>/dev/null || rm -f "${{TMP_AUTH}}" 2>/dev/null || true
      fi
    fi
  fi
fi

exit "${{RC}}"
"""


class CodexAdapter(AgentAdapter):
    provider = "codex"
    default_auth_volume = "evalcore-codex-auth"

    def auth_mount_spec(self, volume: str) -> str:
        return f"{volume}:/codex-auth-sync:rw"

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
                    f"{volume}:/codex-auth-sync:rw",
                    image,
                    "bash",
                    "-c",
                    (
                        'TMP="/home/runner/.codex-auth-check-$$"; mkdir -p "$TMP"; '
                        'if [ -f "/codex-auth-sync/auth.json" ]; then cp /codex-auth-sync/auth.json "$TMP/auth.json"; fi; '
                        'BEFORE_SHA=""; '
                        'if [ -f "$TMP/auth.json" ]; then BEFORE_SHA="$(sha256sum "$TMP/auth.json" | awk \'{print $1}\' || true)"; fi; '
                        'set +e; OUT="$(CODEX_HOME="$TMP" codex login status 2>&1)"; RC=$?; set -e; '
                        'if [ -s "$TMP/auth.json" ] && [ -d "/codex-auth-sync" ]; then '
                        'AFTER_SHA="$(sha256sum "$TMP/auth.json" | awk \'{print $1}\' || true)"; '
                        'if [ -n "$AFTER_SHA" ] && [ "$AFTER_SHA" != "$BEFORE_SHA" ]; then '
                        'if python3 -c \'import json,sys; d=json.load(open(sys.argv[1])); assert isinstance(d, dict) and d\' "$TMP/auth.json" 2>/dev/null; then '
                        'TMP_AUTH="/codex-auth-sync/auth.json.tmp.$$"; '
                        'cp "$TMP/auth.json" "$TMP_AUTH" && chmod 600 "$TMP_AUTH" && mv -f "$TMP_AUTH" /codex-auth-sync/auth.json || rm -f "$TMP_AUTH" 2>/dev/null || true; '
                        'fi; fi; fi; '
                        'echo "$OUT"; exit "$RC"'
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

        combined = (proc.stdout + "\n" + proc.stderr).strip()
        low = combined.lower()
        logged_in = proc.returncode == 0 and "not logged" not in low and "logged out" not in low
        return logged_in, {"loggedIn": logged_in, "returncode": proc.returncode, "raw": combined}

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
                f"{volume}:/codex-auth",
                image,
                "chown",
                "-R",
                "runner:runner",
                "/codex-auth",
            ],
            check=True,
        )
        print(
            f"Opening Codex device login inside volume '{volume}'. "
            "Follow the device code prompt to persist credentials cleanly."
        )
        subprocess.run(
            [
                "docker",
                "run",
                "--rm",
                "-it",
                "-v",
                f"{volume}:/codex-auth",
                "-e",
                "CODEX_HOME=/codex-auth",
                image,
                "codex",
                "login",
                "--device-auth",
            ],
            check=True,
        )
        logged_in, auth_info = self.check_auth_volume(image, volume, lock_dir=lock_dir)
        print(f"Auth status for volume '{volume}':", json.dumps(auth_info, indent=2))
        if not logged_in:
            raise RuntimeError(
                f"Codex authentication did not persist in volume '{volume}'."
            )

    def build_auth_wrapper(self, *, persist_session: bool = False) -> str:
        return build_codex_ephemeral_wrapper(persist_session=persist_session)

    def prepare_control(self, ctx: AdapterRunContext, assets_dir: Path) -> None:
        _ = assets_dir
        ctx.control_dir.mkdir(parents=True, exist_ok=True)
        wrapper = self.build_auth_wrapper(persist_session=(ctx.persist_session_dir is not None))
        wrapper_path = ctx.control_dir / "run-wrapper.sh"
        wrapper_path.write_text(wrapper, encoding="utf-8")
        wrapper_path.chmod(0o755)
        (ctx.control_dir / "prompt.txt").write_text(ctx.prompt_text, encoding="utf-8")

    def build_command(self, ctx: AdapterRunContext) -> list[str]:
        model = ctx.model or ctx.row.model
        effort = ctx.effort or ctx.row.effort
        base_flags = [
            "--json",
            "--model",
            model,
            "--dangerously-bypass-approvals-and-sandbox",
            "--skip-git-repo-check",
            "--ignore-user-config",
            "-c",
            f'model_reasoning_effort="{effort}"',
        ]
        if ctx.injection.extra_hooks:
            base_flags.append("--dangerously-bypass-hook-trust")
        if ctx.persist_session_dir is None:
            base_flags.append("--ephemeral")
        for override in ctx.injection.codex_config_overrides:
            base_flags.extend(["-c", override])

        if ctx.resume_session_id:
            return [
                "codex",
                "exec",
                "resume",
                ctx.resume_session_id,
                *base_flags,
                "-",
            ]
        return [
            "codex",
            "exec",
            "--cd",
            "/workspace",
            *base_flags,
            "-",
        ]

    def docker_env(self, ctx: AdapterRunContext) -> dict[str, str]:
        env = {
            "GIT_CONFIG_GLOBAL": "/dev/null",
            "GIT_CONFIG_NOSYSTEM": "1",
        }
        env.update(ctx.extra_env)
        return env

    def parse_telemetry(self, session_jsonl: Path) -> SessionTelemetry:
        events = _iter_jsonl(session_jsonl)
        models: set[str] = set()
        session_id: str | None = None
        total_in = 0
        total_cached = 0
        total_out = 0
        saw_usage = False
        terminal_subtype: str | None = None
        is_error = False
        error_msg: str | None = None

        for ev in events:
            etype = str(ev.get("type") or "")
            if etype == "thread.started":
                tid = ev.get("thread_id") or ev.get("session_id")
                if isinstance(tid, str) and tid:
                    session_id = tid
            if isinstance(ev.get("model"), str) and ev["model"]:
                models.add(ev["model"])
            if etype == "turn.completed":
                terminal_subtype = "success"
                usage = ev.get("usage")
                if isinstance(usage, dict):
                    saw_usage = True
                    total_in += int(usage.get("input_tokens") or 0)
                    total_cached += int(usage.get("cached_input_tokens") or 0)
                    total_out += int(usage.get("output_tokens") or 0)
            elif etype in ("turn.failed", "error"):
                is_error = True
                terminal_subtype = etype
                err_obj = ev.get("error") if isinstance(ev.get("error"), dict) else {}
                error_msg = str(
                    ev.get("message") or err_obj.get("message") or ev.get("code") or etype
                )

        tokens = (
            TokenUsage(
                input_tokens=total_in,
                cache_read_input_tokens=total_cached,
                output_tokens=total_out,
            )
            if saw_usage
            else None
        )
        return SessionTelemetry(
            actual_models=sorted(models),
            tokens=tokens,
            terminal_subtype=terminal_subtype,
            provider_cost_usd=None,
            session_id=session_id,
            is_error=is_error,
            result_message=error_msg,
        )

    def normalize_events(self, session_jsonl: Path) -> list[NormalizedEvent]:
        out: list[NormalizedEvent] = []
        turn = 0
        for ev in _iter_jsonl(session_jsonl):
            etype = str(ev.get("type") or "")
            if etype == "thread.started":
                out.append(NormalizedEvent(kind="system_init", raw=ev))
            elif etype == "turn.started":
                turn += 1
                out.append(NormalizedEvent(kind="assistant_turn", turn_index=turn, raw=ev))
            elif etype in ("item.completed", "item.started") and isinstance(ev.get("item"), dict):
                if etype == "item.started":
                    # Avoid double-counting started vs completed; only emit on completed
                    continue
                item = ev["item"]
                itype = str(item.get("type") or "")
                iid = str(item.get("id") or f"codex-{len(out)}")
                if itype == "reasoning":
                    out.append(
                        NormalizedEvent(
                            kind="thinking",
                            turn_index=turn or 1,
                            content=str(item.get("text") or ""),
                            raw=item,
                        )
                    )
                elif itype == "agent_message":
                    out.append(
                        NormalizedEvent(
                            kind="text",
                            turn_index=turn or 1,
                            content=str(item.get("text") or ""),
                            raw=item,
                        )
                    )
                elif itype == "command_execution":
                    cmd = str(item.get("command") or "")
                    exit_code = item.get("exit_code")
                    is_err = isinstance(exit_code, int) and exit_code != 0
                    status = str(item.get("status") or "")
                    if status == "failed":
                        is_err = True
                    out.append(
                        NormalizedEvent(
                            kind="tool_use",
                            turn_index=turn or 1,
                            tool_use_id=iid,
                            tool_name="Bash",
                            tool_input={"command": cmd},
                            raw=item,
                        )
                    )
                    out.append(
                        NormalizedEvent(
                            kind="tool_result",
                            turn_index=turn or 1,
                            tool_use_id=iid,
                            tool_name="Bash",
                            content=str(item.get("aggregated_output") or ""),
                            is_error=is_err,
                            raw=item,
                        )
                    )
                elif itype == "file_change":
                    changes = item.get("changes") or []
                    for c_idx, ch in enumerate(changes):
                        if not isinstance(ch, dict):
                            continue
                        fpath = str(ch.get("path") or "")
                        ckind = str(ch.get("kind") or "update")
                        tname = "Write" if ckind == "add" else "Edit"
                        cid = f"{iid}-{c_idx}"
                        out.append(
                            NormalizedEvent(
                                kind="tool_use",
                                turn_index=turn or 1,
                                tool_use_id=cid,
                                tool_name=tname,
                                tool_input={"file_path": fpath},
                                raw=ch,
                            )
                        )
                        out.append(
                            NormalizedEvent(
                                kind="tool_result",
                                turn_index=turn or 1,
                                tool_use_id=cid,
                                tool_name=tname,
                                content=f"{ckind}: {fpath}",
                                is_error=(item.get("status") == "failed"),
                                raw=ch,
                            )
                        )
                elif itype == "mcp_tool_call":
                    server = str(item.get("server") or "mcp")
                    tool = str(item.get("tool") or "tool")
                    tname = f"mcp__{server}__{tool}"
                    err = item.get("error")
                    res = item.get("result")
                    out.append(
                        NormalizedEvent(
                            kind="tool_use",
                            turn_index=turn or 1,
                            tool_use_id=iid,
                            tool_name=tname,
                            tool_input=(
                                item.get("arguments")
                                if isinstance(item.get("arguments"), dict)
                                else {}
                            ),
                            raw=item,
                        )
                    )
                    out.append(
                        NormalizedEvent(
                            kind="tool_result",
                            turn_index=turn or 1,
                            tool_use_id=iid,
                            tool_name=tname,
                            content=json.dumps(err or res or "", ensure_ascii=False),
                            is_error=bool(err) or (item.get("status") == "failed"),
                            raw=item,
                        )
                    )
            elif etype in ("turn.failed", "error"):
                out.append(
                    NormalizedEvent(
                        kind="error",
                        turn_index=turn or 1,
                        content=str(ev.get("message") or ev.get("error") or etype),
                        is_error=True,
                        raw=ev,
                    )
                )
            elif etype == "turn.completed":
                out.append(NormalizedEvent(kind="result", content="completed", is_error=False, raw=ev))
        return out

    def detect_quota_rejection(
        self, session_jsonl: Path, stderr_text: str
    ) -> tuple[bool, int]:
        texts: list[str] = [stderr_text]
        for ev in _iter_jsonl(session_jsonl):
            if ev.get("type") in ("error", "turn.failed"):
                texts.append(json.dumps(ev, ensure_ascii=False))
        combined = "\n".join(texts).lower()
        if any(
            tok in combined
            for tok in (
                "rate limit",
                "rate_limit",
                "usage limit",
                "usage_limit",
                "hit your usage limit",
                "too many requests",
                "429",
                "quota",
            )
        ):
            m = re.search(r"(\d+)\s*(second|sec|minute|min|hour|hr)", combined)
            if m:
                n = int(m.group(1))
                unit = m.group(2)
                if unit.startswith("h"):
                    wait = n * 3600
                elif unit.startswith("m"):
                    wait = n * 60
                else:
                    wait = n
                return True, max(60, min(wait + 30, 6 * 3600))
            return True, 900
        return False, 0

    def detect_auth_failure(
        self, session_jsonl: Path, stderr_text: str
    ) -> str | None:
        texts: list[str] = [stderr_text]
        for ev in _iter_jsonl(session_jsonl):
            if ev.get("type") in ("error", "turn.failed"):
                texts.append(json.dumps(ev, ensure_ascii=False))
        combined = "\n".join(texts).lower()
        for tok in (
            "not logged in",
            "authentication",
            "unauthorized",
            "invalid_api_key",
            "codex login",
            "401",
        ):
            if tok in combined:
                return f"codex_auth_error: {tok}"
        return None
