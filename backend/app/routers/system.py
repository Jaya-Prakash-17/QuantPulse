"""System session, health telemetry, settings, credentials & backup router."""

from __future__ import annotations

import asyncio
import os
from pathlib import Path
from typing import Any

import psutil
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from backend.app.core.config import settings
from backend.app.journal.alerts import AlertEventType, AlertService
from backend.app.models.database import backup_sqlite_db
from backend.app.services.runtime_state import AppRuntimeState
from backend.app.storage.storage_guard import (
    get_data_dir_size_bytes,
    get_free_disk_bytes,
)
from backend.data.corporate_actions import (
    open_sqlite_conn,
    resolve_db_path,
)

router = APIRouter(prefix="/api/v1/system", tags=["system"])


class SettingsUpdateRequest(BaseModel):
    live_quote_polling_enabled: bool | None = None
    data_storage_cap_gb: float | None = Field(default=None, ge=0.5, le=20.0)
    desktop_alerts_enabled: bool | None = None
    telegram_alerts_enabled: bool | None = None


class CredentialsSaveRequest(BaseModel):
    groww_api_key: str | None = None
    groww_api_secret: str | None = None
    groww_totp_secret: str | None = None
    telegram_bot_token: str | None = None


class GrowwConnectRequest(BaseModel):
    force_refresh: bool = False
    sync_instruments: bool = True


def _get_runtime(request: Request) -> AppRuntimeState:
    return request.app.state.runtime  # type: ignore[no-any-return]


@router.get("/session")
async def get_session_bootstrap(request: Request) -> dict[str, str]:
    """Return per-boot CSRF/session token for same-origin React UI (SEC-002)."""
    runtime = _get_runtime(request)
    return {
        "csrf_token": runtime.session_token,
        "execution_mode": settings.execution_mode.value,
        "version": settings.version,
    }


def _load_sync_ledger_telemetry() -> dict[str, Any]:
    empty: dict[str, Any] = {
        "corporate_actions_count": 0,
        "fno_lot_sizes_count": 0,
        "nse_margin_rates_count": 0,
        "nse_margin_trade_date": None,
        "last_synced_bar_date": None,
        "split_suspect_symbols": [],
        "recent_sync_events": [],
    }
    db_file = resolve_db_path()
    if not db_file.is_file():
        return empty
    try:
        with open_sqlite_conn(db_file) as conn:
            tables = {
                str(r[0])
                for r in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ).fetchall()
            }
            ca_count = (
                int(conn.execute("SELECT COUNT(*) FROM corporate_actions").fetchone()[0])
                if "corporate_actions" in tables
                else 0
            )
            fno_lots_count = (
                int(conn.execute("SELECT COUNT(*) FROM fno_lot_sizes").fetchone()[0])
                if "fno_lot_sizes" in tables
                else 0
            )
            margins_count = (
                int(conn.execute("SELECT COUNT(*) FROM nse_margin_rates").fetchone()[0])
                if "nse_margin_rates" in tables
                else 0
            )
            margin_dt_row = (
                conn.execute("SELECT MAX(trade_date) FROM nse_margin_rates").fetchone()
                if "nse_margin_rates" in tables
                else None
            )
            margin_dt = (
                str(margin_dt_row[0])
                if margin_dt_row is not None and margin_dt_row[0]
                else None
            )
            suspects = (
                [
                    str(r[0])
                    for r in conn.execute(
                        "SELECT symbol FROM symbol_health "
                        "WHERE status IN ('SPLIT_SUSPECT', 'CORP_ACTION_PENDING') "
                        "ORDER BY symbol"
                    ).fetchall()
                ]
                if "symbol_health" in tables
                else []
            )
            last_bar_row = (
                conn.execute("SELECT MAX(last_bar_date) FROM symbol_health").fetchone()
                if "symbol_health" in tables
                else None
            )
            last_synced_bar_date = (
                str(last_bar_row[0])
                if last_bar_row is not None and last_bar_row[0]
                else None
            )
            events = (
                [
                    {
                        "id": int(r["id"]),
                        "event_time_utc": str(r["event_time_utc"]),
                        "symbol": str(r["symbol"]),
                        "event_type": str(r["event_type"]),
                        "details_json": str(r["details_json"]),
                    }
                    for r in conn.execute(
                        "SELECT id, event_time_utc, symbol, event_type, details_json "
                        "FROM sync_events "
                        "WHERE event_type IN ("
                        "'AUTO_HEALED_SPLIT', 'CORP_ACTION_PENDING', 'SPLIT_SUSPECT'"
                        ") ORDER BY id DESC LIMIT 10"
                    ).fetchall()
                ]
                if "sync_events" in tables
                else []
            )
            return {
                "corporate_actions_count": ca_count,
                "fno_lot_sizes_count": fno_lots_count,
                "nse_margin_rates_count": margins_count,
                "nse_margin_trade_date": margin_dt,
                "last_synced_bar_date": last_synced_bar_date,
                "split_suspect_symbols": suspects,
                "recent_sync_events": events,
            }
    except Exception:
        return empty


@router.get("/health")
async def get_system_health(request: Request) -> dict[str, Any]:
    """Return RSS RAM, DuckDB caps, data/ storage, WS status & dropped ticks (ARCH-005)."""
    runtime = _get_runtime(request)
    proc = psutil.Process(os.getpid())
    rss_mb = round(proc.memory_info().rss / (1024 * 1024), 2)
    data_bytes, free_bytes, ledger_telemetry = await asyncio.gather(
        asyncio.to_thread(get_data_dir_size_bytes),
        asyncio.to_thread(get_free_disk_bytes),
        asyncio.to_thread(_load_sync_ledger_telemetry),
    )
    data_mb = round(data_bytes / (1024 * 1024), 2)
    free_disk_mb = round(free_bytes / (1024 * 1024), 2)

    worker = runtime.feed_worker
    agg = runtime.aggregator
    poller = runtime.quote_poller

    return {
        "status": "ok",
        "execution_mode": settings.execution_mode.value,
        "version": settings.version,
        "process_rss_mb": rss_mb,
        "ram_target_mb": 350,
        "duckdb_live_limit_mb": settings.duckdb.live_limit_mb,
        "duckdb_backtest_limit_mb": settings.duckdb.backtest_limit_mb,
        "data_dir_used_mb": data_mb,
        "data_storage_cap_gb": settings.storage.data_storage_cap_gb,
        "os_free_disk_mb": free_disk_mb,
        "ws_running": worker.is_running if worker else False,
        "ws_queue_size": worker.queue_size if worker else 0,
        "dropped_overflow_ticks": worker.dropped_overflow_count if worker else 0,
        "dropped_out_of_order_ticks": agg.metrics.dropped_out_of_order,
        "ticks_processed": agg.metrics.ticks_processed,
        "is_feed_stale": agg.is_feed_stale(),
        "live_quote_polling_enabled": (
            poller.enabled if poller else settings.feed.live_quote_polling_enabled
        ),
        **ledger_telemetry,
        **runtime.get_broker_status(),
    }


@router.get("/settings")
async def get_settings_view(request: Request) -> dict[str, Any]:
    """Return non-secret runtime settings (never exposes keys/tokens)."""
    runtime = _get_runtime(request)
    poller = runtime.quote_poller
    return {
        "execution_mode": settings.execution_mode.value,
        "data_storage_cap_gb": settings.storage.data_storage_cap_gb,
        "live_quote_polling_enabled": (
            poller.enabled if poller else settings.feed.live_quote_polling_enabled
        ),
        "quote_poll_interval_sec": settings.feed.quote_poll_interval_sec,
        "desktop_alerts_enabled": settings.alerts.desktop_enabled,
        "telegram_alerts_enabled": settings.alerts.telegram_enabled,
        "ws_max_instruments": settings.groww_rate_limits.ws_max_instruments,
    }


@router.put("/settings")
async def update_settings_view(
    payload: SettingsUpdateRequest, request: Request
) -> dict[str, Any]:
    """Update toggleable Settings including DEC-07 Chart quote polling & storage cap."""
    runtime = _get_runtime(request)
    if payload.live_quote_polling_enabled is not None:
        settings.feed.live_quote_polling_enabled = payload.live_quote_polling_enabled
        if runtime.quote_poller is not None:
            runtime.quote_poller.set_enabled(payload.live_quote_polling_enabled)
    if payload.data_storage_cap_gb is not None:
        settings.storage.data_storage_cap_gb = payload.data_storage_cap_gb
    if payload.desktop_alerts_enabled is not None:
        settings.alerts.desktop_enabled = payload.desktop_alerts_enabled
    if payload.telegram_alerts_enabled is not None:
        settings.alerts.telegram_enabled = payload.telegram_alerts_enabled
    return await get_settings_view(request)


@router.post("/credentials")
async def save_credentials(
    payload: CredentialsSaveRequest, request: Request
) -> dict[str, Any]:
    """Store secrets in OS Credential Manager & immediately connect Groww (SEC-001)."""
    runtime = _get_runtime(request)
    creds = runtime.credentials
    saved_fields: list[str] = []

    api_key = (payload.groww_api_key or "").strip() or None
    api_secret = (payload.groww_api_secret or "").strip() or None
    totp_secret = (payload.groww_totp_secret or "").strip() or None
    telegram_token = (payload.telegram_bot_token or "").strip() or None

    if api_key and (api_secret or totp_secret):
        creds.set_groww_credentials(
            api_key=api_key,
            api_secret=api_secret,
            totp_secret=totp_secret,
        )
        saved_fields.append("groww_credentials")
    elif api_key:
        raise HTTPException(
            status_code=422,
            detail="Provide groww_api_secret or groww_totp_secret along with groww_api_key.",
        )

    if telegram_token:
        creds.set_telegram_bot_token(telegram_token)
        saved_fields.append("telegram_bot_token")

    if not saved_fields:
        raise HTTPException(
            status_code=422,
            detail=(
                "Provide groww_api_key with groww_api_secret/groww_totp_secret, "
                "or telegram_bot_token."
            ),
        )

    if "groww_credentials" in saved_fields:
        await runtime.connect_groww(force_refresh=True, sync_instruments=True)
    else:
        runtime.refresh_credential_status()

    return {"status": "saved", "fields": saved_fields, **runtime.get_broker_status()}


@router.post("/groww/connect")
async def connect_groww_broker(
    request: Request,
    payload: GrowwConnectRequest | None = None,
) -> dict[str, Any]:
    """Authenticate Groww adapter, sync daily instruments CSV & start live feed."""
    runtime = _get_runtime(request)
    opts = payload or GrowwConnectRequest()
    status_dict = await runtime.connect_groww(
        force_refresh=opts.force_refresh,
        sync_instruments=opts.sync_instruments,
    )
    return {"status": "ok" if runtime.broker_connected else "error", **status_dict}


@router.post("/backup")
async def trigger_sqlite_backup() -> dict[str, str]:
    """Create an immediate sqlite3.backup hot snapshot (ARCH-003)."""
    try:
        path: Path = await asyncio.to_thread(backup_sqlite_db)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {"status": "ok", "backup_file": path.name}


@router.post("/alerts/test")
async def send_test_alert() -> dict[str, Any]:
    """Dispatch an opt-in test alert (SEC-008)."""
    svc = AlertService()
    dispatched = await svc.notify(
        event_type=AlertEventType.CONFIRMED_CLOSE,
        title="QuantPulse Test Alert",
        message="Opt-in alert channel test (no account data included).",
    )
    return {"status": "ok", "sent_count": len(dispatched)}
