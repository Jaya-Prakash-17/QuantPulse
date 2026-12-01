"""QuantPulse Core Configuration — SOLID Open/Closed config loader.

Loads config.yaml + .env overrides via pydantic-settings.
AGENT-005: execution_mode defaults to PAPER_ONLY and MUST NOT be overridden in V1.
AGENT-012: Volatile rates (STT, API limits) live in config/cost_schedules.yaml,
           NOT hardcoded here — see docs/SOURCE_REGISTER.md.
"""

from __future__ import annotations

import enum
from pathlib import Path
from typing import Any

import yaml
from pydantic import Field, field_validator
from pydantic_settings import BaseSettings

# ---------------------------------------------------------------------------
# Resolve repo root (AGENT-001: project-root sandbox)
# ---------------------------------------------------------------------------
_THIS_FILE = Path(__file__).resolve()
REPO_ROOT = _THIS_FILE.parents[3]  # backend/app/core/config.py -> repo root


class ExecutionMode(str, enum.Enum):
    """PRD-001 / AGENT-005: V1 hard-locks to PAPER_ONLY."""
    PAPER_ONLY = "PAPER_ONLY"


class DuckDBSettings(BaseSettings):
    live_limit_mb: int = 256
    backtest_limit_mb: int = 512
    threads: int = 2


class StorageSettings(BaseSettings):
    data_dir: str = "data"
    data_storage_cap_gb: float = 2.0
    os_free_disk_min_mb: int = 500
    parquet_compression: str = "ZSTD"
    rollup_1m_to_15m_after_days: int = 90


class SQLiteSettings(BaseSettings):
    db_path: str = "data/quantpulse.db"
    journal_mode: str = "WAL"
    foreign_keys: bool = True
    busy_timeout_ms: int = 5000
    backup_keep_count: int = 7


class GrowwRateLimitSettings(BaseSettings):
    auth_max_per_day: int = 5
    live_data_req_per_sec: int = 4
    live_data_req_per_min: int = 180
    non_trading_req_per_sec: int = 8
    non_trading_req_per_min: int = 300
    ws_max_instruments: int = 200


class FeedSettings(BaseSettings):
    tick_queue_maxsize: int = 10000
    stale_threshold_sec: int = 15
    clock_drift_warn_ms: int = 3000
    market_hours_start_ist: str = "09:15"
    market_hours_end_ist: str = "15:30"
    live_quote_polling_enabled: bool = False
    quote_poll_interval_sec: int = 15


class LoggingSettings(BaseSettings):
    level: str = "INFO"
    format: str = "json"
    max_bytes: int = 10_485_760
    backup_count: int = 5
    redact_patterns: list[str] = Field(
        default_factory=lambda: [
            "Authorization", "api_key", "token", "secret", "bot_token",
        ]
    )


class AlertSettings(BaseSettings):
    telegram_enabled: bool = False
    desktop_enabled: bool = False


class RiskSettings(BaseSettings):
    default_accuracy_pct: int = 21
    min_losses_to_unlock: int = 30
    max_futures_lots: int = 2
    max_notional_pct: float = 20.0
    max_concurrent_positions: int = 5


class AppSettings(BaseSettings):
    """Top-level application settings.

    Loaded from config.yaml with optional .env overrides (prefix QUANTPULSE_).
    """

    model_config = {
        "env_prefix": "QUANTPULSE_",
        "env_nested_delimiter": "__",
        "extra": "ignore",
    }

    name: str = "QuantPulse"
    version: str = "0.1.0"
    execution_mode: ExecutionMode = ExecutionMode.PAPER_ONLY
    bind_host: str = "127.0.0.1"
    bind_port: int = 8000

    duckdb: DuckDBSettings = Field(default_factory=DuckDBSettings)
    storage: StorageSettings = Field(default_factory=StorageSettings)
    sqlite: SQLiteSettings = Field(default_factory=SQLiteSettings)
    groww_rate_limits: GrowwRateLimitSettings = Field(
        default_factory=GrowwRateLimitSettings
    )
    feed: FeedSettings = Field(default_factory=FeedSettings)
    logging: LoggingSettings = Field(default_factory=LoggingSettings)
    alerts: AlertSettings = Field(default_factory=AlertSettings)
    risk: RiskSettings = Field(default_factory=RiskSettings)

    @field_validator("execution_mode")
    @classmethod
    def _enforce_paper_only(cls, v: ExecutionMode) -> ExecutionMode:
        """AGENT-005 / PRD-001: V1 hard lock — reject any non-PAPER_ONLY value."""
        if v != ExecutionMode.PAPER_ONLY:
            raise ValueError(
                "V1 execution mode MUST be PAPER_ONLY. "
                "Live execution is disabled until V2 (see DEC-01)."
            )
        return v


def _load_yaml(path: Path) -> dict[str, Any]:
    """Load a YAML file, returning empty dict if missing."""
    if path.is_file():
        with open(path, encoding="utf-8") as f:
            return yaml.safe_load(f) or {}
    return {}


def _parse_dotenv_overrides(env_path: Path) -> dict[str, Any]:
    """Parse optional non-secret QUANTPULSE_* overrides from .env (P2-04)."""
    if not env_path.is_file():
        return {}
    env_map: dict[str, str] = {}
    with open(env_path, encoding="utf-8") as handle:
        for raw_line in handle:
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, val = line.split("=", 1)
            key = key.strip()
            val = val.strip().strip('"').strip("'")
            if key.upper().startswith("QUANTPULSE_"):
                env_map[key[len("QUANTPULSE_") :].lower()] = val

    overrides: dict[str, Any] = {}
    for flat_key, val in env_map.items():
        if "__" in flat_key:
            section, sub_key = flat_key.split("__", 1)
            bucket = overrides.setdefault(section, {})
            if isinstance(bucket, dict):
                bucket[sub_key] = val
        else:
            overrides[flat_key] = val
    return overrides


def load_settings(config_path: Path | None = None) -> AppSettings:
    """Build AppSettings from config.yaml -> .env -> environment variables.

    Hierarchy (highest wins): env vars > .env > config.yaml > defaults.
    """
    import os

    if config_path is None:
        config_path = REPO_ROOT / "config.yaml"

    raw = _load_yaml(config_path)

    # Flatten the 'app' key if present (config.yaml nests under `app:`)
    merged: dict[str, Any] = dict(raw.get("app", {}))
    for section in (
        "duckdb", "storage", "sqlite", "groww_rate_limits",
        "feed", "logging", "alerts", "risk",
    ):
        if section in raw and isinstance(raw[section], dict):
            merged[section] = dict(raw[section])

    dotenv_ov = _parse_dotenv_overrides(REPO_ROOT / ".env")
    for key, val in dotenv_ov.items():
        if isinstance(val, dict) and isinstance(merged.get(key), dict):
            merged[key].update(val)
        else:
            merged[key] = val

    # Environment variables always win over .env and config.yaml
    for env_key, env_val in os.environ.items():
        if not env_key.upper().startswith("QUANTPULSE_"):
            continue
        trimmed = env_key[len("QUANTPULSE_") :].lower()
        if "__" in trimmed:
            section, sub_key = trimmed.split("__", 1)
            if section in (
                "duckdb", "storage", "sqlite", "groww_rate_limits",
                "feed", "logging", "alerts", "risk",
            ):
                bucket = merged.setdefault(section, {})
                if isinstance(bucket, dict):
                    bucket[sub_key] = env_val
        else:
            merged[trimmed] = env_val

    return AppSettings(**merged)


# Module-level singleton — import `settings` elsewhere
settings: AppSettings = load_settings()
