"""Optional non-blocking webhook notifications (`ntfy.sh`, Telegram, or JSON webhook)."""

from __future__ import annotations

import json
import os
import ssl
from pathlib import Path
from typing import Any
from urllib.request import Request, urlopen


def _build_ssl_context() -> ssl.SSLContext:
    ctx = ssl.create_default_context()
    if ctx.cert_store_stats().get("x509_ca", 0) > 0:
        return ctx
    candidates: list[Path] = []
    try:
        import certifi  # type: ignore[import-not-found]

        candidates.append(Path(certifi.where()))
    except ImportError:
        pass
    candidates.extend(
        [
            Path("/etc/ssl/cert.pem"),
            Path("/opt/homebrew/etc/openssl@3/cert.pem"),
            Path("/etc/ssl/certs/ca-certificates.crt"),
        ]
    )
    for ca_path in candidates:
        if ca_path.is_file():
            ctx.load_verify_locations(cafile=str(ca_path))
            return ctx
    return ctx


class WebhookNotifier:
    """Dispatches optional progress, quota-pause, and completion notifications."""

    def __init__(
        self,
        *,
        ntfy_url: str | None = None,
        ntfy_token: str | None = None,
        telegram_bot_token: str | None = None,
        telegram_chat_id: str | None = None,
        webhook_url: str | None = None,
        timeout: int = 10,
    ) -> None:
        self.ntfy_url = (ntfy_url or os.environ.get("EVALCORE_NTFY_URL") or "").strip()
        self.ntfy_token = (ntfy_token or os.environ.get("EVALCORE_NTFY_TOKEN") or "").strip()
        self.telegram_bot_token = (
            telegram_bot_token or os.environ.get("EVALCORE_TELEGRAM_BOT_TOKEN") or ""
        ).strip()
        self.telegram_chat_id = (
            telegram_chat_id or os.environ.get("EVALCORE_TELEGRAM_CHAT_ID") or ""
        ).strip()
        self.webhook_url = (webhook_url or os.environ.get("EVALCORE_WEBHOOK_URL") or "").strip()
        self.timeout = timeout

    @property
    def enabled(self) -> bool:
        return bool(
            self.ntfy_url
            or (self.telegram_bot_token and self.telegram_chat_id)
            or self.webhook_url
        )

    def notify(
        self,
        event: str,
        title: str,
        message: str,
        *,
        extra: dict[str, Any] | None = None,
    ) -> bool:
        if not self.enabled:
            return False

        ok = True
        ctx = _build_ssl_context()

        if self.ntfy_url:
            headers = {"Title": title, "Priority": "default"}
            if self.ntfy_token:
                headers["Authorization"] = f"Bearer {self.ntfy_token}"
            req = Request(
                self.ntfy_url,
                data=message.encode("utf-8"),
                headers=headers,
                method="POST",
            )
            try:
                with urlopen(req, timeout=self.timeout, context=ctx):
                    pass
            except Exception:  # noqa: BLE001
                ok = False

        if self.telegram_bot_token and self.telegram_chat_id:
            tg_url = f"https://api.telegram.org/bot{self.telegram_bot_token}/sendMessage"
            payload = {"chat_id": self.telegram_chat_id, "text": f"{title}\n{message}"}
            req = Request(
                tg_url,
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            try:
                with urlopen(req, timeout=self.timeout, context=ctx):
                    pass
            except Exception:  # noqa: BLE001
                ok = False

        if self.webhook_url:
            payload = {
                "event": event,
                "title": title,
                "message": message,
                "extra": extra or {},
            }
            req = Request(
                self.webhook_url,
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            try:
                with urlopen(req, timeout=self.timeout, context=ctx):
                    pass
            except Exception:  # noqa: BLE001
                ok = False

        return ok
