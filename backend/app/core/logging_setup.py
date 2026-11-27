"""Secret-redacting rotating JSON logger (SEC-005, AGENT-006).

Writes rotating JSON logs (10 MB maxBytes, 5 backups by default) into
``data/logs/quantpulse.log`` and automatically redacts Authorization headers,
api_key, token, secret, and bot_token values.
"""

from __future__ import annotations

import json
import logging
import re
from datetime import UTC, datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

from backend.app.core.config import REPO_ROOT, settings

_BEARER_RE = re.compile(r"(?i)\b(Bearer)\s+([A-Za-z0-9._\-+/=]+)")
_SECRET_KV_RE = re.compile(
    r"(?i)\b(authorization|api_key|api_secret|totp_secret|token|access_token|"
    r"secret|bot_token|password)\b(\s*[:=]\s*)([^\s,;\"'\}]+)"
)


def redact_secrets(text: str) -> str:
    """Mask secret tokens and auth headers in log text (SEC-005)."""
    # Redact Bearer tokens first so 'Authorization: Bearer <jwt>' masks <jwt>
    masked = _BEARER_RE.sub(r"\1 [REDACTED]", text)
    return _SECRET_KV_RE.sub(r"\1\2[REDACTED]", masked)


class RedactingJSONFormatter(logging.Formatter):
    """Formats log records as single-line JSON with automatic secret redaction."""

    def format(self, record: logging.LogRecord) -> str:
        raw_msg = record.getMessage()
        payload: dict[str, Any] = {
            "ts_utc": datetime.fromtimestamp(record.created, tz=UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": redact_secrets(raw_msg),
        }
        if record.exc_info:
            payload["exception"] = redact_secrets(self.formatException(record.exc_info))
        return json.dumps(payload, ensure_ascii=True)


def configure_logging(*, log_dir: Path | None = None) -> RotatingFileHandler:
    """Attach a secret-redacting rotating JSON handler to the root logger."""
    target_dir = log_dir or (REPO_ROOT / settings.storage.data_dir / "logs")
    target_dir.mkdir(parents=True, exist_ok=True)
    log_file = target_dir / "quantpulse.log"

    handler = RotatingFileHandler(
        filename=str(log_file),
        maxBytes=settings.logging.max_bytes,
        backupCount=settings.logging.backup_count,
        encoding="utf-8",
    )
    handler.setFormatter(RedactingJSONFormatter())

    root_logger = logging.getLogger()
    level = getattr(logging, settings.logging.level.upper(), logging.INFO)
    root_logger.setLevel(level)
    # Avoid duplicate handlers for the same path
    for existing in list(root_logger.handlers):
        if (
            isinstance(existing, RotatingFileHandler)
            and existing.baseFilename == handler.baseFilename
        ):
            root_logger.removeHandler(existing)
            existing.close()
    root_logger.addHandler(handler)
    return handler
