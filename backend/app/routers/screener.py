"""Screener watchlists, Sahil 5-Param MTF scan, and Chart Inspector endpoints."""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

import pandas as pd
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select

from backend.app.core.logging_setup import redact_secrets
from backend.app.indicators.technical import (
    adx_dmi,
    ema,
    modified_bollinger,
    obv,
    rsi,
)
from backend.app.models.database import AsyncSessionLocal, write_session
from backend.app.models.tables import ScreenerSignal, Watchlist
from backend.app.services.reconciler import HistoricalBackfillService
from backend.app.services.runtime_state import AppRuntimeState
from backend.app.storage.corporate_actions import summarize_recent_corporate_action_warning
from backend.app.storage.duckdb_client import DuckDBMode, duckdb_connection
from backend.app.storage.parquet_store import parquet_path, read_candles
from backend.app.strategy.sahil_5param import STYLE_MATRIX, Sahil5ParamStrategy, StyleProfile

router = APIRouter(prefix="/api/v1", tags=["screener_charts"])

_SAFE_SYMBOL_RE = r"^[A-Za-z0-9._-]{1,50}$"
_MAX_INTRADAY_LOOKBACK_DAYS: dict[str, int] = {
    "1m": 7,
    "5m": 30,
    "15m": 90,
    "1H": 180,
}


class WatchlistCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    segment: Literal["CASH", "FNO"]
    symbols: list[str] = Field(default_factory=list)


class ScreenerScanRequest(BaseModel):
    symbols: list[str] = Field(min_length=1, max_length=1000)
    exchange: Literal["NSE", "BSE"] = "NSE"
    segment: Literal["CASH", "FNO"] = "CASH"
    style_profile: StyleProfile = StyleProfile.SWING_CORE
    directions: list[Literal["LONG", "SHORT"]] = Field(default=["LONG", "SHORT"])


class BackfillRequest(BaseModel):
    symbols: list[str] = Field(min_length=1, max_length=200)
    exchange: Literal["NSE", "BSE"] = "NSE"
    segment: Literal["CASH", "FNO"] = "CASH"
    intervals: list[Literal["1m", "5m", "15m", "1H", "1D", "1W", "1M"]] = Field(
        default=["1M", "1W", "1D", "1H", "15m"]
    )
    lookback_days: int = Field(default=365, ge=1, le=1825)


@router.get("/screener/watchlists")
async def list_watchlists() -> list[dict[str, Any]]:
    async with AsyncSessionLocal() as session:
        rows = list((await session.execute(select(Watchlist))).scalars().all())
    return [
        {
            "id": w.id,
            "name": w.name,
            "segment": w.segment,
            "symbols": json.loads(w.symbols_json),
            "created_at": w.created_at.isoformat(),
        }
        for w in rows
    ]


@router.post("/screener/watchlists")
async def create_watchlist(
    payload: WatchlistCreateRequest, request: Request
) -> dict[str, Any]:
    clean_name = payload.name.strip()
    clean_symbols = [s.strip().upper() for s in payload.symbols if s.strip()]
    async with write_session() as session:
        existing = (
            await session.execute(select(Watchlist).where(Watchlist.name == clean_name))
        ).scalar_one_or_none()
        if existing is not None:
            existing.segment = payload.segment
            existing.symbols_json = json.dumps(clean_symbols)
            await session.flush()
            wl_id = existing.id
        else:
            wl = Watchlist(
                name=clean_name,
                segment=payload.segment,
                symbols_json=json.dumps(clean_symbols),
            )
            session.add(wl)
            await session.flush()
            wl_id = wl.id

    runtime: AppRuntimeState = request.app.state.runtime
    if runtime.broker_connected:
        await runtime.start_watchlist_feed()
    return {"id": wl_id, "name": clean_name, "segment": payload.segment}


@router.get("/screener/signals")
async def list_recent_signals(limit: int = 100) -> list[dict[str, Any]]:
    safe_limit = max(1, min(limit, 500))
    async with AsyncSessionLocal() as session:
        stmt = (
            select(ScreenerSignal)
            .order_by(ScreenerSignal.detected_at_utc.desc())
            .limit(safe_limit)
        )
        rows = list((await session.execute(stmt)).scalars().all())
    return [
        {
            "id": s.id,
            "detected_at_utc": s.detected_at_utc.isoformat(),
            "bar_close_time_utc": s.bar_close_time_utc.isoformat(),
            "symbol": s.symbol,
            "segment": s.segment,
            "strategy_key": s.strategy_key,
            "style_profile": s.style_profile,
            "direction": s.direction,
            "bar_state": s.bar_state,
            "tf_score": s.tf_score,
            "adx_14": s.adx_14,
            "plus_di": s.plus_di,
            "minus_di": s.minus_di,
            "rsi_5": s.rsi_5,
            "atr_value": s.atr_value,
            "obv_status": s.obv_status,
            "price_action_tag": s.price_action_tag,
            "status": s.status,
            "entry_price": s.entry_price,
            "stop_loss": s.stop_loss,
            "lot1_target": s.lot1_target,
        }
        for s in rows
    ]


def _scan_symbol_sync(
    *,
    exchange: str,
    segment: str,
    symbol: str,
    style: StyleProfile,
    directions: list[str],
) -> list[dict[str, Any]]:
    tf = STYLE_MATRIX[style]
    exec_df = read_candles(exchange, segment, tf.exec_tf, symbol)
    if exec_df.empty:
        return []
    mom_df = (
        exec_df
        if tf.momentum_tf == tf.exec_tf
        else read_candles(exchange, segment, tf.momentum_tf, symbol)
    )
    trend_df = (
        mom_df
        if tf.trend_tf == tf.momentum_tf
        else read_candles(exchange, segment, tf.trend_tf, symbol)
    )
    if mom_df.empty:
        mom_df = exec_df
    if trend_df.empty:
        trend_df = mom_df

    def _optional_tf_df(interval: str) -> pd.DataFrame | None:
        if interval == tf.exec_tf:
            return exec_df
        if interval == tf.momentum_tf and not mom_df.empty:
            return mom_df
        if interval == tf.trend_tf and not trend_df.empty:
            return trend_df
        loaded = read_candles(exchange, segment, interval, symbol)
        return loaded if not loaded.empty else None

    monthly_df = _optional_tf_df("1M")
    weekly_df = _optional_tf_df("1W")
    daily_df = _optional_tf_df("1D")
    ca_warning = summarize_recent_corporate_action_warning(
        daily_df if daily_df is not None else exec_df
    )

    strategy = Sahil5ParamStrategy()
    results: list[dict[str, Any]] = []
    for direction in directions:
        sig = strategy.evaluate(
            symbol=symbol,
            segment=segment,
            style=style,
            direction=direction,
            trend_df=trend_df,
            momentum_df=mom_df,
            exec_df=exec_df,
            monthly_df=monthly_df,
            weekly_df=weekly_df,
            daily_df=daily_df,
        )
        results.append(
            {
                "symbol": sig.symbol,
                "segment": sig.segment,
                "style_profile": sig.style_profile.value,
                "direction": sig.direction,
                "bar_state": sig.bar_state,
                "is_confirmed_entry": sig.is_confirmed_entry,
                "status": sig.status,
                "rejection_reason": sig.rejection_reason,
                "tf_score": sig.tf_score,
                "adx_14": sig.adx_14,
                "rsi_5": sig.rsi_5,
                "atr_value": sig.atr_value,
                "obv_status": sig.obv_status,
                "price_action_tag": sig.price_action_tag,
                "entry_price": sig.entry_price,
                "stop_loss": sig.stop_loss,
                "lot1_target": sig.lot1_target,
                "bar_close_time_utc": sig.bar_close_time_utc.isoformat(),
                "corporate_action_warning": ca_warning,
                "options_regime_alert": (
                    {
                        "adx_14": sig.options_regime_alert.adx_14,
                        "regime_label": sig.options_regime_alert.regime_label,
                        "banner_text": sig.options_regime_alert.banner_text,
                    }
                    if sig.options_regime_alert
                    else None
                ),
            }
        )
    return results


@router.post("/screener/scan")
async def scan_screener(payload: ScreenerScanRequest) -> dict[str, Any]:
    """Run Sahil 5-Param scan across requested symbols & return results."""
    all_rows: list[dict[str, Any]] = []
    for sym in payload.symbols:
        rows = await asyncio.to_thread(
            _scan_symbol_sync,
            exchange=payload.exchange,
            segment=payload.segment,
            symbol=sym,
            style=payload.style_profile,
            directions=list(payload.directions),
        )
        all_rows.extend(rows)
    return {"count": len(all_rows), "signals": all_rows}


def _effective_lookback_days(interval: str, requested_days: int) -> int:
    if interval in _MAX_INTRADAY_LOOKBACK_DAYS:
        return min(requested_days, _MAX_INTRADAY_LOOKBACK_DAYS[interval])
    if requested_days >= 365:
        if interval == "1M":
            return max(requested_days, 1825)
        if interval == "1W":
            return max(requested_days, 540)
    return requested_days


@router.post("/screener/backfill")
async def backfill_screener_candles(
    payload: BackfillRequest, request: Request
) -> dict[str, Any]:
    """Fetch Groww historical candles into Parquet for requested symbols & intervals."""
    runtime: AppRuntimeState = request.app.state.runtime
    if runtime.credentials.has_groww_credentials() and not runtime.broker_connected:
        raise HTTPException(
            status_code=400,
            detail="Groww credentials exist but session is disconnected. Connect Groww first.",
        )

    svc = HistoricalBackfillService(runtime.adapter)
    end_utc = datetime.now(UTC)
    total_bars = 0
    results: list[dict[str, Any]] = []

    for raw_sym in payload.symbols:
        sym = raw_sym.strip().upper()
        if not sym or ".." in sym or "/" in sym or "\\" in sym:
            continue
        groww_sym = await runtime.resolve_groww_symbol(
            exchange=payload.exchange, segment=payload.segment, trading_symbol=sym
        )
        for interval in payload.intervals:
            days = _effective_lookback_days(interval, payload.lookback_days)
            start_utc = end_utc - timedelta(days=days)
            try:
                saved = await svc.backfill_symbol(
                    exchange=payload.exchange,
                    segment=payload.segment,
                    groww_symbol=groww_sym,
                    trading_symbol=sym,
                    interval=interval,
                    start_time_utc=start_utc,
                    end_time_utc=end_utc,
                )
                total_bars += saved
                results.append(
                    {
                        "symbol": sym,
                        "groww_symbol": groww_sym,
                        "interval": interval,
                        "bars_saved": saved,
                    }
                )
            except Exception as exc:
                results.append(
                    {
                        "symbol": sym,
                        "groww_symbol": groww_sym,
                        "interval": interval,
                        "bars_saved": 0,
                        "error": redact_secrets(str(exc))[:200],
                    }
                )

    return {
        "status": "ok",
        "broker_mode": runtime.broker_mode,
        "total_bars_saved": total_bars,
        "results": results,
    }


def _load_chart_payload_sync(
    *,
    exchange: str,
    segment: str,
    interval: str,
    symbol: str,
    runtime: AppRuntimeState,
    limit: int,
) -> dict[str, Any]:
    path = parquet_path(exchange, segment, interval, symbol)
    if not path.is_file():
        return {"symbol": symbol, "interval": interval, "candles": [], "obv_state": "EMPTY"}

    with duckdb_connection(mode=DuckDBMode.LIVE) as conn:
        df = conn.execute(
            "SELECT * FROM read_parquet(?) ORDER BY bar_open_time DESC LIMIT ?",
            [str(path.resolve()), int(limit)],
        ).fetchdf()

    df = df.sort_values("bar_open_time").reset_index(drop=True)

    # Append live forming provisional bar if present
    forming = runtime.aggregator.get_forming_bar(
        exchange=exchange,
        segment=segment,
        interval=interval,
        trading_symbol=symbol,
    )
    if forming is not None:
        live_row = pd.DataFrame(
            [
                {
                    "bar_open_time": pd.Timestamp(forming.bar_open_time),
                    "bar_close_time": pd.Timestamp(forming.bar_close_time),
                    "open": forming.open,
                    "high": forming.high,
                    "low": forming.low,
                    "close": forming.close,
                    "volume": forming.volume,
                    "oi": forming.oi,
                    "is_closed": False,
                    "source": "GROWW_LTP_AGG",
                }
            ]
        )
        df = pd.concat([df, live_row], ignore_index=True)

    ema20 = ema(df["close"], 20)
    ema50 = ema(df["close"], 50)
    bb = modified_bollinger(df["close"], 20, 1.0)
    rsi5 = rsi(df["close"], 5)
    obv_s = obv(df, closed_only=True)
    adx_df = adx_dmi(df, 14) if len(df) >= 28 else pd.DataFrame({"adx": [float("nan")] * len(df)})

    def _opt_floats(series: pd.Series) -> list[float | None]:
        return [None if pd.isna(v) else float(v) for v in series.tolist()]

    times_sec = [int(pd.Timestamp(ts).timestamp()) for ts in df["bar_open_time"].tolist()]
    opens = [float(v) for v in df["open"].tolist()]
    highs = [float(v) for v in df["high"].tolist()]
    lows = [float(v) for v in df["low"].tolist()]
    closes = [float(v) for v in df["close"].tolist()]
    volumes = [None if pd.isna(v) else int(v) for v in df["volume"].tolist()]
    closed_flags = [bool(v) for v in df["is_closed"].tolist()]
    ema20_vals = _opt_floats(ema20)
    ema50_vals = _opt_floats(ema50)
    bb_up_vals = _opt_floats(bb["upper"])
    bb_low_vals = _opt_floats(bb["lower"])
    rsi5_vals = _opt_floats(rsi5)
    obv_vals = _opt_floats(obv_s)
    adx14_vals = _opt_floats(adx_df["adx"])

    candles: list[dict[str, Any]] = [
        {
            "time": times_sec[i],
            "open": opens[i],
            "high": highs[i],
            "low": lows[i],
            "close": closes[i],
            "volume": volumes[i],
            "is_closed": closed_flags[i],
            "ema20": ema20_vals[i],
            "ema50": ema50_vals[i],
            "bb_upper": bb_up_vals[i],
            "bb_lower": bb_low_vals[i],
            "rsi5": rsi5_vals[i],
            "obv": obv_vals[i],
            "adx14": adx14_vals[i],
        }
        for i in range(len(df))
    ]

    obv_state = "PENDING_CLOSE" if forming is not None else "CLOSED"
    return {
        "symbol": symbol,
        "exchange": exchange,
        "segment": segment,
        "interval": interval,
        "obv_state": obv_state,
        "candles": candles,
    }


@router.get("/charts/{exchange}/{segment}/{interval}/{symbol}")
async def get_chart_series(
    exchange: Literal["NSE", "BSE"],
    segment: Literal["CASH", "FNO"],
    interval: Literal["1m", "3m", "5m", "15m", "30m", "1H", "1D", "1W", "1M"],
    symbol: str,
    request: Request,
    limit: int = 300,
) -> dict[str, Any]:
    """Query DuckDB/Parquet candles + indicators for Lightweight Charts v5."""
    if not symbol or ".." in symbol or "/" in symbol or "\\" in symbol:
        raise HTTPException(status_code=422, detail="Invalid symbol.")
    safe_limit = max(10, min(limit, 2000))
    runtime: AppRuntimeState = request.app.state.runtime
    if runtime.quote_poller is not None:
        runtime.quote_poller.set_active_chart_symbol(
            exchange=exchange, segment=segment, interval=interval, trading_symbol=symbol
        )
    return await asyncio.to_thread(
        _load_chart_payload_sync,
        exchange=exchange,
        segment=segment,
        interval=interval,
        symbol=symbol,
        runtime=runtime,
        limit=safe_limit,
    )
