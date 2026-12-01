"""OS Credential Manager storage & daily 2FA token cache (SEC-001, DATA-005).

Stores Groww API Key/Secret, TOTP secret, daily 2FA access token, and
Telegram bot token in Windows Credential Manager via ``keyring`` (DPAPI),
with a protocol abstraction for unit testing without touching OS keyring.

AGENT-006: Secrets MUST NEVER be logged or returned in API/UI payloads.
Single Responsibility: Credential persistence & daily token validity checks.
"""

from __future__ import annotations

import base64
import contextlib
import hashlib
import hmac
import json
import struct
import time
from dataclasses import dataclass
from datetime import date, datetime
from typing import Protocol
from zoneinfo import ZoneInfo

import keyring
import keyring.errors

IST = ZoneInfo("Asia/Kolkata")
SERVICE_NAME = "QuantPulse.Workstation"

KEY_GROWW_API_KEY = "groww_api_key"
KEY_GROWW_API_SECRET = "groww_api_secret"
KEY_GROWW_TOTP_SECRET = "groww_totp_secret"
KEY_GROWW_DAILY_TOKEN = "groww_daily_token_json"
KEY_TELEGRAM_BOT_TOKEN = "telegram_bot_token"


def generate_totp_code(secret_or_code: str, *, for_time: int | None = None) -> str:
    """Return a 6-digit RFC 6238 TOTP code from a Base32 secret (or direct 6-digit OTP)."""
    cleaned = "".join(secret_or_code.strip().split())
    if not cleaned:
        raise ValueError("Empty TOTP secret/code.")
    if cleaned.isdigit() and len(cleaned) == 6:
        return cleaned

    normalized = cleaned.upper()
    padding = (-len(normalized)) % 8
    secret_bytes = base64.b32decode(normalized + ("=" * padding), casefold=True)
    epoch = int(time.time()) if for_time is None else int(for_time)
    counter = epoch // 30
    msg = struct.pack(">Q", counter)
    digest = hmac.new(secret_bytes, msg, hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    code_int = (struct.unpack(">I", digest[offset : offset + 4])[0] & 0x7FFFFFFF) % 1_000_000
    return f"{code_int:06d}"


class CredentialBackend(Protocol):
    """Interface Segregation: minimal secret store contract (AGENT-013)."""

    def get_secret(self, name: str) -> str | None:
        ...

    def set_secret(self, name: str, value: str) -> None:
        ...

    def delete_secret(self, name: str) -> None:
        ...


class KeyringCredentialBackend:
    """OS-backed Credential Manager store via ``keyring`` (Windows DPAPI)."""

    def __init__(self, service_name: str = SERVICE_NAME) -> None:
        self._service = service_name

    def get_secret(self, name: str) -> str | None:
        return keyring.get_password(self._service, name)

    def set_secret(self, name: str, value: str) -> None:
        if not value:
            raise ValueError(f"Refusing to store empty secret for {name!r}")
        keyring.set_password(self._service, name, value)

    def delete_secret(self, name: str) -> None:
        with contextlib.suppress(keyring.errors.PasswordDeleteError):
            keyring.delete_password(self._service, name)


class InMemoryCredentialBackend:
    """Ephemeral in-memory store for isolated unit tests (AGENT-006 safe)."""

    def __init__(self) -> None:
        self._store: dict[str, str] = {}

    def get_secret(self, name: str) -> str | None:
        return self._store.get(name)

    def set_secret(self, name: str, value: str) -> None:
        if not value:
            raise ValueError(f"Refusing to store empty secret for {name!r}")
        self._store[name] = value

    def delete_secret(self, name: str) -> None:
        self._store.pop(name, None)


@dataclass(frozen=True, slots=True)
class DailyTokenRecord:
    """Cached daily Groww 2FA access token tagged with IST trading date."""

    access_token: str
    trading_date_ist: str  # YYYY-MM-DD in Asia/Kolkata


class CredentialService:
    """High-level credential manager with 1-token-per-trading-day caching (DATA-005)."""

    def __init__(self, backend: CredentialBackend | None = None) -> None:
        self._backend: CredentialBackend = backend or KeyringCredentialBackend()

    def set_groww_credentials(
        self,
        *,
        api_key: str,
        api_secret: str | None = None,
        totp_secret: str | None = None,
    ) -> None:
        if not api_key or (not api_secret and not totp_secret):
            raise ValueError(
                "Provide Groww API key along with API secret or TOTP secret."
            )
        self._backend.set_secret(KEY_GROWW_API_KEY, api_key.strip())
        if api_secret and api_secret.strip():
            self._backend.set_secret(KEY_GROWW_API_SECRET, api_secret.strip())
        if totp_secret and totp_secret.strip():
            self._backend.set_secret(KEY_GROWW_TOTP_SECRET, totp_secret.strip())
        # Force fresh token minting next authenticate() when credentials change
        self.clear_daily_token()

    def get_groww_credentials(self) -> tuple[str | None, str | None, str | None]:
        return (
            self._backend.get_secret(KEY_GROWW_API_KEY),
            self._backend.get_secret(KEY_GROWW_API_SECRET),
            self._backend.get_secret(KEY_GROWW_TOTP_SECRET),
        )

    def has_groww_credentials(self) -> bool:
        """Return True iff API key and at least one secret/TOTP exist (no secret leakage)."""
        api_key, api_secret, totp_secret = self.get_groww_credentials()
        return bool(api_key and (api_secret or totp_secret))

    def get_credential_status(self) -> dict[str, bool]:
        """Return boolean-only presence flags for UI telemetry (AGENT-006 safe)."""
        api_key, api_secret, totp_secret = self.get_groww_credentials()
        return {
            "has_groww_api_key": bool(api_key),
            "has_groww_api_secret": bool(api_secret),
            "has_groww_totp_secret": bool(totp_secret),
            "has_valid_daily_token": bool(self.get_valid_daily_token()),
            "has_telegram_bot_token": bool(self.get_telegram_bot_token()),
        }

    def cache_daily_token(
        self,
        access_token: str,
        *,
        now_ist: datetime | None = None,
    ) -> DailyTokenRecord:
        """Persist today's Groww access token without printing/logging it."""
        ref_date = now_ist.astimezone(IST).date() if now_ist else datetime.now(IST).date()
        today_str = ref_date.isoformat()
        payload = json.dumps(
            {"access_token": access_token, "trading_date_ist": today_str}
        )
        self._backend.set_secret(KEY_GROWW_DAILY_TOKEN, payload)
        return DailyTokenRecord(access_token=access_token, trading_date_ist=today_str)

    def get_valid_daily_token(self, *, today_ist: date | None = None) -> str | None:
        """Return cached access token only if minted on the current IST trading day."""
        raw = self._backend.get_secret(KEY_GROWW_DAILY_TOKEN)
        if not raw:
            return None
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            return None
        current_day = (today_ist or datetime.now(IST).date()).isoformat()
        if data.get("trading_date_ist") != current_day:
            return None
        token = data.get("access_token")
        return str(token) if token else None

    def clear_daily_token(self) -> None:
        self._backend.delete_secret(KEY_GROWW_DAILY_TOKEN)

    def set_telegram_bot_token(self, bot_token: str) -> None:
        self._backend.set_secret(KEY_TELEGRAM_BOT_TOKEN, bot_token)

    def get_telegram_bot_token(self) -> str | None:
        return self._backend.get_secret(KEY_TELEGRAM_BOT_TOKEN)
