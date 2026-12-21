"""Gemini CLI, with an isolated API key and stream-json evidence."""

import json
import re
import subprocess

from evalcore.adapters.base import AgentAdapter, NormalizedEvent, SessionTelemetry
from evalcore.schemas import TokenUsage


def _iter_jsonl(path):
    if not path.is_file():
        return []
    events = []
    with path.open(encoding="utf-8", errors="replace") as lines:
        for line in lines:
            if not line.strip():
                continue
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                event = None
            events.append(
                event if isinstance(event, dict) else {"type": "error", "message": "Invalid stream"}
            )
    return events


def usage(stats):
    # Prompt includes cache reads. Never guess a tariff for unallocated tokens.
    if not all(
        type(stats.get(k)) is int and stats[k] >= 0
        for k in ("input_tokens", "cached", "output_tokens", "total_tokens")
    ):
        return None
    prompt, cached, output = stats["input_tokens"], stats["cached"], stats["output_tokens"]
    if cached > prompt or prompt + output != stats["total_tokens"]:
        return None
    return TokenUsage(
        input_tokens=prompt - cached, cache_read_input_tokens=cached, output_tokens=output
    )


def errors(path, stderr):
    return (
        stderr
        + "\n"
        + "\n".join(
            json.dumps(ev)
            for ev in _iter_jsonl(path)
            if ev.get("type") == "error"
            or (ev.get("type") == "result" and ev.get("status") == "error")
        )
    ).lower()


class GeminiAdapter(AgentAdapter):
    provider = "gemini"
    default_auth_volume = "evalcore-gemini-auth"
    credential_file = "api-key"

    def auth_mount_spec(self, volume):
        return f"{volume}:/credentials:ro"

    def check_auth_volume(self, image, volume, *, lock_dir=None):
        from evalcore.preflight import image_id, inspect_cli, probe, volume_status
        from evalcore.sandbox import container_limits

        pinned = image_id(image)
        cli, _ = inspect_cli(pinned, self.provider)
        state = "unknown"
        if cli == "present" and volume_status(volume) == "registered":
            code, _ = probe(
                "run",
                "--rm",
                *container_limits(),
                "--network=none",
                "--mount",
                f"type=volume,src={volume},dst=/auth,readonly,volume-nocopy",
                "--entrypoint",
                "/bin/sh",
                pinned,
                "-c",
                'test ! -L "$1" && test -f "$1" && test -r "$1" && test -s "$1"',
                "probe",
                "/auth/" + self.credential_file,
            )
            state = {0: "present", 1: "missing"}.get(code, "unknown")
        return state == "present" and cli == "present", {
            "credential": state,
            "cli": cli,
            "access": "unverified",
        }

    def login_volume(self, image, volume, *, lock_dir=None):
        from evalcore.preflight import image_id, inspect_cli

        pinned = image_id(image)
        if (
            not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]*", volume)
            or inspect_cli(pinned, self.provider)[0] != "present"
        ):
            raise ValueError("Check the volume name and build an image with Gemini CLI first")
        # A dedicated terminal reads the key directly inside Docker. No argv or env secret.
        subprocess.run(
            [
                "docker",
                "run",
                "--rm",
                "--pull=never",
                "--network=none",
                "--read-only",
                "--user",
                "0",
                "--cap-drop=ALL",
                "--cap-add=CHOWN",
                "--security-opt=no-new-privileges",
                "-it",
                "--mount",
                f"type=volume,src={volume},dst=/credentials,volume-nocopy",
                "--entrypoint",
                "bash",
                pinned,
                "-ec",
                """
umask 077
read -rsp 'Gemini API key (hidden): ' key
echo
[[ "$key" =~ ^[[:alnum:]_-]+$ ]]
tmp=$(mktemp /credentials/.key.XXXXXXXX)
printf '%s' "$key" > "$tmp"
chown runner:runner "$tmp"
mv -fT "$tmp" /credentials/api-key
""",
            ],
            check=True,
        )

    def build_auth_wrapper(self, *, persist_session=False):
        home = "/ephemeral-session/gemini" if persist_session else "$(mktemp -d)"
        return f"""#!/usr/bin/env bash
set -euo pipefail
umask 077
export HOME="{home}"
mkdir -p "$HOME/.gemini"
cp /control/gemini.json "$HOME/.gemini/settings.json"
key=$(cat)
[[ "$key" =~ ^[[:alnum:]_-]+$ ]]
export GEMINI_API_KEY="$key"
exec "$@" < /control/prompt.txt
"""

    def prepare_control(self, ctx, assets_dir):
        for name in (".gemini", ".env"):
            path = ctx.workspace_dir / name
            if path.exists() or path.is_symlink():
                raise ValueError("Gemini does not accept workspace configuration or .env files")
        directory = ctx.control_dir
        directory.mkdir(parents=True, exist_ok=True)
        wrapper = directory / "run-wrapper.sh"
        wrapper.write_text(
            self.build_auth_wrapper(persist_session=ctx.persist_session_dir is not None)
        )
        wrapper.chmod(0o755)
        (directory / "prompt.txt").write_text(ctx.prompt_text, encoding="utf-8")
        settings = {
            "model": {"maxSessionTurns": ctx.max_turns},
            "security": {
                "auth": {"selectedType": "gemini-api-key"},
                "environmentVariableRedaction": {"enabled": True, "blocked": ["GEMINI_API_KEY"]},
            },
            "advanced": {"ignoreLocalEnv": True},
            "tools": {"exclude": ["google_web_search", "web_fetch"]},
            "telemetry": {"enabled": False},
        }
        (directory / "gemini.json").write_text(json.dumps(settings))

    def build_command(self, ctx):
        model = ctx.model or ctx.row.model
        if ctx.row.condition_spec.get("injector", "none") not in {"none", "context_rules"}:
            raise ValueError("Unsupported Gemini intervention")
        if ctx.effort != "default" or not re.fullmatch(r"gemini-[a-z0-9][a-z0-9.-]*", model):
            raise ValueError("Gemini CLI needs an explicit gemini-* model and default effort")
        inj = ctx.injection
        if (
            inj.extra_hooks
            or inj.extra_allowed_tools
            or inj.extra_denied_tools
            or inj.mcp_servers
            or inj.codex_config_overrides
            or inj.system_prompt_files
        ):
            raise ValueError("Unsupported Gemini intervention")
        args = [
            "gemini",
            "--model",
            model,
            "--output-format",
            "stream-json",
            "--approval-mode",
            "yolo",
        ]
        if ctx.resume_session_id:
            if ctx.persist_session_dir is None or not re.fullmatch(
                r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,127}", ctx.resume_session_id
            ):
                raise ValueError("Invalid Gemini session")
            args += ["--resume", ctx.resume_session_id]
        return args

    def docker_env(self, ctx):
        return {
            "CI": "true",
            "GEMINI_CLI_TRUST_WORKSPACE": "true",
            "GIT_CONFIG_GLOBAL": "/dev/null",
            "GIT_CONFIG_NOSYSTEM": "1",
        }

    def parse_telemetry(self, session_jsonl):
        events = _iter_jsonl(session_jsonl)
        init = [ev for ev in events if ev.get("type") == "init"]
        results = [ev for ev in events if ev.get("type") == "result"]
        if (
            len(init) != 1
            or init[0] is not events[0]
            or len(results) != 1
            or results[0] is not events[-1]
        ):
            return SessionTelemetry(is_error=True, terminal_subtype="invalid_stream")
        result = results[0]
        stats = result.get("stats")
        if not isinstance(stats, dict):
            stats = {}
        models = stats.get("models")
        actual = sorted(models) if isinstance(models, dict) else []
        # Init describes the request. Only per-model final usage identifies the observed model.
        sid = init[0].get("session_id")
        failed = (
            result.get("status") != "success"
            or not isinstance(sid, str)
            or not sid
            or len(actual) != 1
            or actual[0] != init[0].get("model")
            or any(ev.get("type") == "error" and ev.get("severity") != "warning" for ev in events)
        )
        return SessionTelemetry(
            actual_models=actual,
            tokens=usage(stats) if not failed else None,
            terminal_subtype="error" if failed else "success",
            session_id=sid if isinstance(sid, str) else None,
            is_error=failed,
            result_message="Gemini error or missing model evidence" if failed else None,
        )

    def normalize_events(self, session_jsonl):
        out = []
        names = {
            "run_shell_command": "Bash",
            "read_file": "Read",
            "write_file": "Write",
            "replace": "Edit",
            "glob": "Glob",
            "grep_search": "Grep",
        }
        turn = 0
        in_message = False
        for ev in _iter_jsonl(session_jsonl):
            kind = ev.get("type")
            if kind == "init":
                out.append(NormalizedEvent(kind="system_init", model=ev.get("model"), raw=ev))
                in_message = False
            elif kind == "message" and ev.get("role") == "assistant":
                if not in_message:
                    turn += 1
                    out.append(NormalizedEvent(kind="assistant_turn", turn_index=turn, raw=ev))
                in_message = True
                out.append(
                    NormalizedEvent(
                        kind="text", turn_index=turn, content=str(ev.get("content", "")), raw=ev
                    )
                )
            elif kind == "tool_use":
                if not in_message:
                    turn += 1
                    out.append(NormalizedEvent(kind="assistant_turn", turn_index=turn, raw=ev))
                in_message = True
                name = str(ev.get("tool_name", ""))
                args = ev.get("parameters")
                args = dict(args) if isinstance(args, dict) else {}
                if "path" in args:
                    args.setdefault("file_path", args["path"])
                out.append(
                    NormalizedEvent(
                        kind="tool_use",
                        turn_index=turn,
                        tool_use_id=ev.get("tool_id"),
                        tool_name=names.get(name, name),
                        tool_input=args,
                        raw=ev,
                    )
                )
            elif kind == "tool_result":
                in_message = False
                out.append(
                    NormalizedEvent(
                        kind="tool_result",
                        turn_index=turn,
                        tool_use_id=ev.get("tool_id"),
                        content=str(ev.get("output", "")),
                        is_error=ev.get("status") != "success",
                        raw=ev,
                    )
                )
            elif kind == "result" or (kind == "error" and ev.get("severity") != "warning"):
                out.append(
                    NormalizedEvent(
                        kind=kind,
                        content=str(ev.get("message", "")),
                        is_error=ev.get("status") != "success",
                        raw=ev,
                    )
                )
        return out

    def detect_auth_failure(self, session_jsonl, stderr_text):
        if re.search(
            r"api.key.not.valid|api_key_invalid|unauthenticated|invalid api key|\b401\b",
            errors(session_jsonl, stderr_text),
        ):
            return "gemini_auth_error"
        return None

    def detect_quota_rejection(self, session_jsonl, stderr_text):
        if re.search(
            r"resource_exhausted|quota exceeded|rate limit|\b429\b",
            errors(session_jsonl, stderr_text),
        ):
            return True, 900
        return False, 0
