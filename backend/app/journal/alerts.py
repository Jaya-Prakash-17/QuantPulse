"""Opt-in Desktop & Telegram alerts with strict privacy scrubbing (PAPER-006, SEC-008).

Disabled by default. Never transmits broker account IDs, total net worth,
capital balances, or secret tokens in alert payloads.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from enum import Enum
from typing import Protocol

import httpx

from backend.app.core.config import settings
from backend.app.core.credentials import CredentialService

logger = logging.getLogger(__name__)

_SECRET_SCRUB_RE = re.compile(
    r"(account[_\s-]*id|net[_\s-]*worth|total[_\s-]*capital|api[_\s-]*key|bot[_\s-]*token|"
    r"bearer\s+\S+)\s*[:=]\s*\S+",
    flags=re.IGNORECASE,
)


class AlertEventType(str, Enum):
    CONFIRMED_CLOSE = "CONFIRMED_CLOSE"
    LOT1_TARGET_HIT = "LOT1_TARGET_HIT"
    STALE_FEED = "STALE_FEED"
    CIRCUIT_BREAKER_TRANSITION = "CIRCUIT_BREAKER_TRANSITION"


class AlertSink(Protocol):
    """Dependency-inverted alert delivery sink."""

    async def send(self, *, title: str, body: str) -> None:
        ...


@dataclass(frozen=True, slots=True)
class DispatchedAlert:
    """In-memory record of an alert payload after privacy sanitization."""

    channel: str
    event_type: AlertEventType
    title: str
    body: str


class TelegramAlertSink:
    """Delivers opt-in Telegram messages reading bot token strictly from keyring."""

    def __init__(
        self,
        *,
        chat_id: str,
        credentials: CredentialService | None = None,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self._chat_id = chat_id
        self._credentials = credentials or CredentialService()
        self._client = http_client

    async def send(self, *, title: str, body: str) -> None:
        bot_token = self._credentials.get_telegram_bot_token()
        if not bot_token or not self._chat_id:
            logger.debug("Telegram opt-in enabled but token/chat_id not configured.")
            return
        url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
        payload = {"chat_id": self._chat_id, "text": f"[{title}] {body}"}
        if self._client is not None:
            resp = await self._client.post(url, json=payload)
            resp.raise_for_status()
            return
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(url, json=payload)
            resp.raise_for_status()


def sanitize_alert_text(text: str) -> str:
    """Remove any accidental account ID, net worth, or secret key-value snippets (SEC-008)."""
    return _SECRET_SCRUB_RE.sub("[REDACTED]", text).strip()


class AlertService:
    """Opt-in notifier disabled by default per SEC-008 & PAPER-006."""

    def __init__(
        self,
        *,
        telegram_enabled: bool | None = None,
        desktop_enabled: bool | None = None,
        telegram_sink: AlertSink | None = None,
        desktop_sink: AlertSink | None = None,
    ) -> None:
        self.telegram_enabled = (
            telegram_enabled
            if telegram_enabled is not None
            else settings.alerts.telegram_enabled
        )
        self.desktop_enabled = (
            desktop_enabled
            if desktop_enabled is not None
            else settings.alerts.desktop_enabled
        )
        self._telegram_sink = telegram_sink
        self._desktop_sink = desktop_sink
        self.dispatched: list[DispatchedAlert] = []

    async def notify(
        self,
        *,
        event_type: AlertEventType,
        title: str,
        message: str,
    ) -> list[DispatchedAlert]:
        """Dispatch alert ONLY to explicitly enabled opt-in channels."""
        clean_title = sanitize_alert_text(title)
        clean_body = sanitize_alert_text(f"[{event_type.value}] {message}")
        sent: list[DispatchedAlert] = []

        if self.desktop_enabled and self._desktop_sink is not None:
            await self._desktop_sink.send(title=clean_title, body=clean_body)
            rec = DispatchedAlert("DESKTOP", event_type, clean_title, clean_body)
            self.dispatched.append(rec)
            sent.append(rec)

        if self.telegram_enabled and self._telegram_sink is not None:
            await self._telegram_sink.send(title=clean_title, body=clean_body)
            rec = DispatchedAlert("TELEGRAM", event_type, clean_title, clean_body)
            self.dispatched.append(rec)
            sent.append(rec)

        return sent
