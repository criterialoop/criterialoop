"""Study-local subscription execution and quota reset handling."""

import json
import math
import re
import time
from datetime import datetime

# Keep image defaults and provider API keys out of subscription runs.
API_ENV = (
    "OPENAI_API_KEY",
    "CODEX_API_KEY",
    "OPENAI_BASE_URL",
    "ANTHROPIC_API_KEY",
    "ANTHROPIC_AUTH_TOKEN",
    "ANTHROPIC_BASE_URL",
    "CLAUDE_CODE_OAUTH_TOKEN",
    "CLAUDE_CODE_USE_BEDROCK",
    "CLAUDE_CODE_USE_VERTEX",
    "CLAUDE_CODE_USE_FOUNDRY",
)


def check_subscription(provider, credential):
    """Validate only the bytes already destined for this agent. Never log them."""
    try:
        data = json.loads(credential)
    except (UnicodeError, ValueError):
        data = None
    if isinstance(data, dict):
        if provider == "claude":
            oauth = data.get("claudeAiOauth")
            if (
                isinstance(oauth, dict)
                and oauth.get("subscriptionType") in ("pro", "max", "team", "enterprise")
                and oauth.get("accessToken")
                and not data.get("apiKey")
            ):
                return
        if provider == "codex":
            tokens = data.get("tokens")
            if (
                data.get("auth_mode") == "chatgpt"
                and not data.get("OPENAI_API_KEY")
                and isinstance(tokens, dict)
                and tokens.get("access_token")
            ):
                return
    raise ValueError("Expected a Claude or ChatGPT subscription login")


def _delays(obj):
    if not isinstance(obj, dict):
        return
    for key, value in obj.items():
        if isinstance(value, dict):
            yield from _delays(value)
        elif key in (
            "resetsAt",
            "resets_at",
            "reset_at",
            "resets_in_seconds",
            "retry_after_seconds",
        ):
            try:
                if isinstance(value, bool):
                    continue
                if isinstance(value, str) and "T" in value:
                    stamp = datetime.fromisoformat(value)
                    if stamp.tzinfo is None:
                        continue
                    seconds = stamp.timestamp()
                else:
                    seconds = float(value)
                if key not in ("resets_in_seconds", "retry_after_seconds"):
                    if seconds >= 1e12:
                        seconds /= 1000
                    seconds -= time.time()
                if 0 < seconds <= 8 * 86400:
                    yield math.ceil(seconds)
            except (ValueError, TypeError, OverflowError, OSError):
                continue


def quota_delay(events, message):
    """Wait through the last reported blocking window, including a weekly reset."""
    wait = max((s for ev in events for s in _delays(ev)), default=0)
    if wait:
        return max(60, wait + 30)
    # Do not interpret a window label like "5 hour limit" as time remaining.
    low = message.lower()
    for part in re.findall(
        r"(?:in|after|wait|retry-after:)\s+((?:\d{1,6}\s*(?:days?|hours?|hrs?|minutes?|mins?|seconds?|secs?|[dhms])\b[\s,]*)+)",
        low,
    ):
        duration = sum(
            int(n) * {"d": 86400, "h": 3600, "m": 60, "s": 1}[unit]
            for n, unit in re.findall(r"(\d+)\s*([dhms])", part)
        )
        if 0 < duration <= 8 * 86400:
            wait = max(wait, duration)
    if wait:
        return max(60, wait + 30)
    if re.search(r"weekly|seven_day|7[- ]day", low):
        return 7 * 86400 + 30
    if re.search(r"five_hour|5[- ]?h", low):
        return 5 * 3600 + 30
    return 900
