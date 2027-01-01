"""Screener watchlists, Sahil 5-Param MTF scan, and Chart Inspector endpoints."""

from __future__ import annotations

import asyncio
import concurrent.futures
import json
import logging
import time
from datetime import UTC, date, datetime, timedelta
from typing import Any, Literal
from zoneinfo import ZoneInfo

import pandas as pd
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select

from backend.app.brokers.nse_bhavcopy_adapter import (
    BhavcopyCheckpointStore,
    NSEBhavcopyClient,
    get_bhavcopy_sync_status,
)
from backend.app.core.logging_setup import redact_secrets
from backend.app.core.time_utils import build_trigger_date_meta
from backend.app.core.worker_pool import (
    get_shared_pool,
    get_shared_pool_max_workers,
    run_in_shared_pool,
    shutdown_shared_pool,
)
from backend.app.indicators.divergence import detect_rsi_divergences
from backend.app.indicators.technical import (
    adx_dmi,
    atr,
    ema,
    modified_bollinger,
    obv,
    rsi,
    sma,
    stochastic_k,
)
from backend.app.journal.paper_simulator import PaperTradingSimulator
from backend.app.models.database import AsyncSessionLocal, write_session
from backend.app.models.tables import ScreenerSignal, Watchlist
from backend.app.risk.matrix import RiskCapitalMode
from backend.app.risk.nse_margin import (
    get_nse_margin_summary,
    resolve_symbol_margin_rate,
    sync_official_nse_margins,
)
from backend.app.services.reconciler import HistoricalBackfillService
from backend.app.services.runtime_state import AppRuntimeState
from backend.app.storage.corporate_actions import summarize_recent_corporate_action_warning
from backend.app.storage.options_store import get_options_history_coverage
from backend.app.storage.parquet_store import (
    SCREENER_TAIL_ROWS,
    parquet_path,
    read_candles,
)
from backend.app.storage.replay_slicer import (
    is_mid_session_as_of,
    parse_as_of_utc,
    slice_candles_as_of,
)
from backend.app.strategy.gfs_strategy import GFS_DEFAULT_PARAMS, GFS_STRATEGY_KEYS
from backend.app.strategy.options_suggester import build_trade_suggester
from backend.app.strategy.price_action import scan_candle_patterns_for_chart
from backend.app.strategy.regime_gate import (
    RegimeArrays,
    get_latest_nifty_regime_status,
    load_nifty_daily_regime_df,
    precompute_regime_arrays,
)
from backend.app.strategy.registry import (
    ALL_STRATEGIES_KEY,
    ALL_STRATEGIES_PRIMARY_KEYS,
    ALL_STRATEGIES_SECONDARY_KEYS,
    AUDIT_TIER_RANK,
    STRATEGY_AUDIT_BENCHMARKS_2020_2026,
    build_audit_default_params,
)
from backend.app.strategy.sahil_5param import (
    MASTER_CUSTOM_DEFAULT_PARAMS,
    STYLE_MATRIX,
    SahilParams,
    StyleProfile,
)
from backend.app.strategy.setup_advisor import (
    evaluate_setup_advisor,
    evaluate_setup_advisor_all_strategies,
)
from backend.app.strategy.swing_scanners import (
    SCANNER_CATALOG,
    VALID_SCANNER_KEYS,
    evaluate_scanner_strategy,
    rank_scanner_rows,
)
from backend.data.corporate_actions import get_split_suspect_symbols
from backend.data.fno_lots import (
    get_fno_lot_map,
    resolve_contract_lot_size,
    sync_official_nse_lot_sizes,
)

router = APIRouter(prefix="/api/v1", tags=["screener_charts"])
_IST = ZoneInfo("Asia/Kolkata")
logger = logging.getLogger(__name__)


_SCREENER_MAX_WORKERS = get_shared_pool_max_workers()


def get_screener_pool() -> concurrent.futures.Executor:
    """Return the shared bounded worker pool (alias kept for backwards compatibility)."""
    return get_shared_pool()


def shutdown_screener_pool() -> None:
    """Shut down the shared worker pool (alias kept for backwards compatibility)."""
    shutdown_shared_pool()

_SAFE_SYMBOL_RE = r"^[A-Za-z0-9._&-]{1,64}$"
_MAX_INTRADAY_LOOKBACK_DAYS: dict[str, int] = {
    "1m": 7,
    "5m": 30,
    "15m": 90,
    "1H": 180,
}

_NIFTY50_CONSTITUENTS: frozenset[str] = frozenset(
    {
        "ADANIENT", "ADANIPORTS", "APOLLOHOSP", "ASIANPAINT", "AXISBANK",
        "BAJAJ-AUTO", "BAJFINANCE", "BAJAJFINSV", "BEL", "BHARTIARTL",
        "BPCL", "BRITANNIA", "CIPLA", "COALINDIA", "DRREDDY",
        "EICHERMOT", "ETERNAL", "GRASIM", "HCLTECH", "HDFCBANK",
        "HDFCLIFE", "HEROMOTOCO", "HINDALCO", "HINDUNILVR", "ICICIBANK",
        "INDUSINDBK", "INFY", "ITC", "JIOFIN", "JSWSTEEL",
        "KOTAKBANK", "LT", "M&M", "MARUTI", "NESTLEIND",
        "NTPC", "ONGC", "POWERGRID", "RELIANCE", "SBILIFE",
        "SBIN", "SHRIRAMFIN", "SUNPHARMA", "TCS", "TATACONSUM",
        "TMPV", "TATASTEEL", "TECHM", "TITAN", "TRENT",
        "ULTRACEMCO", "WIPRO",
    }
)

_NIFTY_NEXT_50_SET: frozenset[str] = frozenset(
    {
        "ABB", "ADANIENSOL", "ADANIGREEN", "ADANIPOWER", "AMBUJACEM",
        "ATGL", "BAJAJHFL", "BANKBARODA", "BOSCHLTD", "CANBK",
        "CGPOWER", "CHOLAFIN", "DABUR", "DLF", "DMART",
        "GAIL", "GODREJCP", "HAL", "HAVELLS", "ICICIGI",
        "ICICIPRULI", "INDHOTEL", "INDIGO", "IOC", "IRCTC",
        "IRFC", "JINDALSTEL", "JSWENERGY", "LICI", "LODHA",
        "LTIM", "MARICO", "MOTHERSON", "NAUKRI", "NHPC",
        "PFC", "PIDILITIND", "PNB", "RECLTD", "SHREECEM",
        "SIEMENS", "TORNTPHARM", "TVSMOTOR", "UNITDSPR", "VBL",
        "VEDL", "ZYDUSLIFE",
    }
)


class WatchlistCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    segment: Literal["CASH", "FNO"]
    symbols: list[str] = Field(default_factory=list)


class ScreenerScanRequest(BaseModel):
    symbols: list[str] = Field(min_length=1, max_length=1000)
    exchange: Literal["NSE", "BSE"] = "NSE"
    segment: Literal["CASH", "FNO"] = "CASH"
    strategy_key: str = "sahil_5param"
    style_profile: StyleProfile = StyleProfile.SWING_CORE
    directions: list[Literal["LONG", "SHORT"]] = Field(default=["LONG", "SHORT"])
    persist: bool = False
    include_secondary_scanners: bool = False
    # Optional V2.2a / V2.2a.1 / V2.2a.2 MASTER MTF (Custom) overrides
    sl_mode: Literal["atr", "swing_low", "daily_swing_low"] | None = None
    candle_tier_filter: Literal["OFF", "TIER_1", "TIER_1_2", "ALL"] | None = None
    candle_confirm_mode: Literal["high_break_stop", "close_above_high"] | None = None
    swing_lookback: int | None = Field(default=None, ge=3, le=20)
    sl_buffer_atr: float | None = Field(default=None, ge=0.0, le=2.0)
    min_sl_pct: float | None = Field(default=None, ge=0.0, le=5.0)
    max_sl_pct: float | None = Field(default=None, ge=1.0, le=25.0)
    lot1_rr: float | None = Field(default=None, ge=0.5, le=5.0)
    runner_trail_mode: Literal["atr_pivot", "daily_swing_low"] | None = None
    skip_last_15m_entries: bool | None = None
    skip_midday_chop: bool | None = None
    morning_only_entries: bool | None = None
    regime_gate_enabled: bool | None = None
    regime_gate_mode: Literal["off", "ema_50_200", "ema_20_50_200"] | None = None
    block_opposing_divergence: bool | None = None


class BhavcopySyncRequest(BaseModel):
    days_back: int = Field(default=5, ge=1, le=30)
    segment: Literal["CM", "FO", "BOTH"] = "BOTH"
    source: Literal["NSE", "GROWW"] = "NSE"
    symbols: list[str] | None = None
    rebuild_htf: bool = True
    auto_catchup: bool = True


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
            **build_trigger_date_meta(s.bar_close_time_utc),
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
    strategy_key: str,
    style: StyleProfile,
    directions: list[str],
    split_suspect_symbols: set[str] | None = None,
    sahil_params: SahilParams | None = None,
    nifty_regime_arrays: RegimeArrays | None = None,
    tail_rows_map: dict[str, int | None] | None = None,
    use_precomputed_cache: bool = True,
) -> list[dict[str, Any]]:
    eff_tail_map = SCREENER_TAIL_ROWS if tail_rows_map is None else tail_rows_map

    def _read_tf(iv: str) -> pd.DataFrame:
        t_rows = eff_tail_map.get(iv)
        if t_rows is not None:
            return read_candles(exchange, segment, iv, symbol, tail_rows=t_rows)
        return read_candles(exchange, segment, iv, symbol)

    tf = STYLE_MATRIX[style]
    exec_df = _read_tf(tf.exec_tf)
    eod_fallback_used = False
    # Degrade cleanly to 1W/1D/1D POSITIONAL_EOD_FALLBACK instead of silent 1D/1D/1D collapse
    if exec_df.empty and tf.exec_tf != "1D":
        daily_fallback = _read_tf("1D")
        if not daily_fallback.empty:
            exec_df = daily_fallback
            eod_fallback_used = True
    if exec_df.empty:
        return []

    if eod_fallback_used:
        mom_df = exec_df
        weekly_fb = _read_tf("1W")
        trend_df = weekly_fb if not weekly_fb.empty else exec_df
    else:
        mom_df = exec_df if tf.momentum_tf == tf.exec_tf else _read_tf(tf.momentum_tf)
        trend_df = mom_df if tf.trend_tf == tf.momentum_tf else _read_tf(tf.trend_tf)
    if mom_df.empty:
        mom_df = exec_df
    if trend_df.empty:
        trend_df = mom_df

    def _optional_tf_df(interval: str) -> pd.DataFrame | None:
        if interval == tf.exec_tf or (eod_fallback_used and interval == "1D"):
            return exec_df
        if interval == tf.momentum_tf and not mom_df.empty:
            return mom_df
        if interval == tf.trend_tf and not trend_df.empty:
            return trend_df
        loaded = _read_tf(interval)
        return loaded if not loaded.empty else None

    # Core MTF (sahil_5param/master_mtf_custom) + GFS + ema_score_leader all score 1M EMA/RSI.
    needs_monthly = (
        strategy_key
        in (
            "sahil_5param",
            "master_mtf_custom",
            "ema_score_leader",
            *GFS_STRATEGY_KEYS,
        )
        or tf.trend_tf == "1M"
    )
    monthly_df = _optional_tf_df("1M") if needs_monthly else None
    weekly_df = _optional_tf_df("1W")
    daily_df = _optional_tf_df("1D")
    ca_warning = summarize_recent_corporate_action_warning(
        daily_df if daily_df is not None else exec_df
    )
    is_split_suspect = split_suspect_symbols is not None and symbol in split_suspect_symbols
    if is_split_suspect and ca_warning is None:
        ca_warning = {
            "code": "SPLIT_SUSPECT",
            "message": (
                f"{symbol} is quarantined (SPLIT_SUSPECT: >25% overnight gap pending feed "
                "adjustment). Excluded from MTF Buy/Sell signals."
            ),
        }

    precomputed_divs: dict[str, str] | None = {} if use_precomputed_cache else None
    precomputed_pa: dict[tuple[int, str, str], Any] | None = (
        {} if use_precomputed_cache else None
    )
    results: list[dict[str, Any]] = []
    for direction in directions:
        row = evaluate_scanner_strategy(
            strategy_key=strategy_key,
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
            ca_warning=ca_warning,
            sahil_params=sahil_params,
            nifty_regime_arrays=nifty_regime_arrays,
            precomputed_divs=precomputed_divs,
            precomputed_pa=precomputed_pa,
        )
        if is_split_suspect:
            row["status"] = "REJECTED"
            row["rejection_reason"] = "SPLIT_SUSPECT_QUARANTINED"
            row["is_confirmed_entry"] = False
            row["entry_price"] = None
            row["stop_loss"] = None
            row["lot1_target"] = None
        row["data_mode"] = "EOD_FALLBACK" if eod_fallback_used else "NATIVE_TF"
        results.append(row)
    return results


_SUITABILITY_RANK: dict[str, int] = {
    "BUY_NOW": 0,
    "WAIT_BREAKOUT": 1,
    "WATCHLIST": 2,
}
_SCANNER_LABEL_MAP: dict[str, str] = {m.key: m.label for m in SCANNER_CATALOG}


def _enrich_all_strategies_row(
    row: dict[str, Any],
    *,
    strategy_key: str,
    preset_name: str,
) -> dict[str, Any]:
    """Attach normalized ALL-Strategies opportunity columns without mutating math."""
    bench = STRATEGY_AUDIT_BENCHMARKS_2020_2026.get(strategy_key) or {}
    tier = str(bench.get("tier") or "TIER_B")
    status = str(row.get("status") or "REJECTED")
    confirm_status = str(row.get("confirm_status") or "NONE")
    needs_break = (
        confirm_status in ("HIGH_BREAK_STOP", "LOW_BREAK_STOP", "WAIT_CLOSE_CONFIRM")
        or bool(row.get("needs_confirm"))
    )
    if status == "SIGNAL_FIRED" and not needs_break:
        verdict = "BUY_NOW"
    elif status in ("SIGNAL_FIRED", "PULLBACK_READY"):
        verdict = "WAIT_BREAKOUT"
    else:
        verdict = "WATCHLIST"

    ep_raw = row.get("entry_price")
    sl_raw = row.get("stop_loss")
    tp1_raw = row.get("lot1_target")
    entry_px = float(ep_raw) if isinstance(ep_raw, int | float) else None
    sl_px = float(sl_raw) if isinstance(sl_raw, int | float) else None
    tp1_px = float(tp1_raw) if isinstance(tp1_raw, int | float) else None
    sl_pct: float | None = None
    tp2_px: float | None = None
    rr_ratio: float | None = None
    if entry_px is not None and sl_px is not None and entry_px > 0 and sl_px != entry_px:
        risk = abs(entry_px - sl_px)
        sl_pct = round((risk / entry_px) * 100.0, 2)
        is_long = str(row.get("direction") or "LONG").upper() == "LONG"
        tp2_px = round(entry_px + 3.0 * risk if is_long else entry_px - 3.0 * risk, 2)
        if tp1_px is not None:
            rr_ratio = round(abs(tp1_px - entry_px) / risk, 2)

    div_prio = int(row.get("divergence_priority") or 0)
    pattern = str(row.get("pattern_badge") or row.get("price_action_tag") or "NONE")
    reason_sum = str(
        row.get("rejection_reason")
        or row.get("r2_trigger_tag")
        or row.get("divergence_note")
        or ("Confirmed entry" if verdict == "BUY_NOW" else "Setup active")
    )
    row["strategy_label"] = _SCANNER_LABEL_MAP.get(strategy_key, strategy_key)
    row["preset_name"] = preset_name
    row["audit_tier"] = tier
    row["suitability_verdict"] = verdict
    row["sl_pct"] = sl_pct
    row["tp1_price"] = tp1_px
    row["tp2_price"] = tp2_px
    row["rr_ratio"] = rr_ratio
    row["div_priority"] = div_prio
    row["candle_pattern"] = pattern
    row["reason_summary"] = reason_sum
    return row


def _scan_symbol_all_strategies_sync(
    *,
    exchange: str,
    segment: str,
    symbol: str,
    strategy_keys: tuple[str, ...],
    directions: list[str],
    split_suspect_symbols: set[str] | None = None,
    nifty_regime_arrays: RegimeArrays | None = None,
    tail_rows_map: dict[str, int | None] | None = None,
    use_precomputed_cache: bool = True,
) -> list[dict[str, Any]]:
    """Single-pass lazy Parquet read per symbol evaluated across all enabled strategies."""
    # Early quarantine skip — zero disk I/O for split-suspect symbols
    if split_suspect_symbols is not None and symbol in split_suspect_symbols:
        return []

    eff_tail_map = SCREENER_TAIL_ROWS if tail_rows_map is None else tail_rows_map
    resolved_cfgs: list[tuple[str, SahilParams, StyleProfile, str]] = [
        (sk, *build_audit_default_params(sk)) for sk in strategy_keys
    ]
    needed_tfs: set[str] = {"1D", "1W"}
    for sk, _cfg, style, _preset in resolved_cfgs:
        tf = STYLE_MATRIX[style]
        needed_tfs.update((tf.exec_tf, tf.momentum_tf, tf.trend_tf))
        if sk in (
            "sahil_5param",
            "master_mtf_custom",
            "ema_score_leader",
            *GFS_STRATEGY_KEYS,
        ):
            needed_tfs.add("1M")

    # Read each needed timeframe ONCE per symbol and reuse across every strategy (RAM/I/O safe)
    tf_frames: dict[str, pd.DataFrame] = {}
    for interval in sorted(needed_tfs):
        t_rows = eff_tail_map.get(interval)
        if t_rows is not None:
            tf_frames[interval] = read_candles(
                exchange, segment, interval, symbol, tail_rows=t_rows
            )
        else:
            tf_frames[interval] = read_candles(exchange, segment, interval, symbol)

    daily_df = tf_frames.get("1D", pd.DataFrame())
    weekly_df = tf_frames.get("1W", pd.DataFrame())
    monthly_df = tf_frames.get("1M", pd.DataFrame())
    hourly_df = tf_frames.get("1H", pd.DataFrame())
    if daily_df.empty and hourly_df.empty:
        return []

    ca_warning = summarize_recent_corporate_action_warning(
        daily_df if not daily_df.empty else hourly_df
    )
    monthly_opt = monthly_df if not monthly_df.empty else None
    weekly_opt = weekly_df if not weekly_df.empty else None
    daily_opt = daily_df if not daily_df.empty else None

    precomputed_divs: dict[str, str] | None = {} if use_precomputed_cache else None
    precomputed_pa: dict[tuple[int, str, str], Any] | None = (
        {} if use_precomputed_cache else None
    )

    results: list[dict[str, Any]] = []
    for strat_key, cfg, style, preset_name in resolved_cfgs:
        tf = STYLE_MATRIX[style]
        exec_src = tf_frames.get(tf.exec_tf, pd.DataFrame())
        eod_fallback = False
        if exec_src.empty and tf.exec_tf != "1D" and not daily_df.empty:
            exec_src = daily_df
            eod_fallback = True
        if exec_src.empty:
            continue
        if eod_fallback:
            mom_src = exec_src
            trend_src = weekly_df if not weekly_df.empty else exec_src
        else:
            mom_src = tf_frames.get(tf.momentum_tf, pd.DataFrame())
            trend_src = tf_frames.get(tf.trend_tf, pd.DataFrame())
        if mom_src.empty:
            mom_src = exec_src
        if trend_src.empty:
            trend_src = mom_src

        for direction in directions:
            if strat_key in GFS_STRATEGY_KEYS and direction == "SHORT":
                continue
            row = evaluate_scanner_strategy(
                strategy_key=strat_key,
                symbol=symbol,
                segment=segment,
                style=style,
                direction=direction,
                trend_df=trend_src,
                momentum_df=mom_src,
                exec_df=exec_src,
                monthly_df=monthly_opt,
                weekly_df=weekly_opt,
                daily_df=daily_opt,
                ca_warning=ca_warning,
                sahil_params=cfg,
                nifty_regime_arrays=nifty_regime_arrays,
                precomputed_divs=precomputed_divs,
                precomputed_pa=precomputed_pa,
            )
            if str(row.get("status") or "") not in (
                "SIGNAL_FIRED",
                "PULLBACK_READY",
                "WATCHING",
            ):
                continue
            row["data_mode"] = "EOD_FALLBACK" if eod_fallback else "NATIVE_TF"
            results.append(
                _enrich_all_strategies_row(
                    row,
                    strategy_key=strat_key,
                    preset_name=preset_name,
                )
            )
    return results


def _scan_chunk_all_strategies_worker(
    exchange: str,
    segment: str,
    symbols_chunk: list[str],
    strategy_keys: tuple[str, ...],
    directions: list[str],
    split_suspects: set[str],
    nifty_regime_arrays: RegimeArrays,
    tail_rows_map: dict[str, int | None] | None = None,
    use_precomputed_cache: bool = True,
) -> list[dict[str, Any]]:
    """Top-level picklable worker scanning a chunk of symbols across ALL strategies."""
    out: list[dict[str, Any]] = []
    for sym in symbols_chunk:
        out.extend(
            _scan_symbol_all_strategies_sync(
                exchange=exchange,
                segment=segment,
                symbol=sym,
                strategy_keys=strategy_keys,
                directions=directions,
                split_suspect_symbols=split_suspects,
                nifty_regime_arrays=nifty_regime_arrays,
                tail_rows_map=tail_rows_map,
                use_precomputed_cache=use_precomputed_cache,
            )
        )
    return out


def _scan_chunk_single_strategy_worker(
    exchange: str,
    segment: str,
    symbols_chunk: list[str],
    strategy_key: str,
    style: StyleProfile,
    directions: list[str],
    split_suspects: set[str],
    sahil_params: SahilParams | None,
    nifty_regime_arrays: RegimeArrays,
    tail_rows_map: dict[str, int | None] | None = None,
    use_precomputed_cache: bool = True,
) -> list[dict[str, Any]]:
    """Top-level picklable worker scanning a chunk of symbols for one strategy."""
    out: list[dict[str, Any]] = []
    for sym in symbols_chunk:
        out.extend(
            _scan_symbol_sync(
                exchange=exchange,
                segment=segment,
                symbol=sym,
                strategy_key=strategy_key,
                style=style,
                directions=directions,
                split_suspect_symbols=split_suspects,
                sahil_params=sahil_params,
                nifty_regime_arrays=nifty_regime_arrays,
                tail_rows_map=tail_rows_map,
                use_precomputed_cache=use_precomputed_cache,
            )
        )
    return out


def _resolve_confluence_timeframes(strategy_key: str, style_profile: str) -> tuple[str, str]:
    """Return (exec_tf, timeframe_stack) safely for ALL_STRATEGIES confluence summaries."""
    if strategy_key in GFS_STRATEGY_KEYS or strategy_key == "ema_score_leader":
        return "1D", "1M → 1W → 1D"
    try:
        tf = STYLE_MATRIX[StyleProfile(style_profile)]
        return tf.exec_tf, f"{tf.trend_tf} → {tf.momentum_tf} → {tf.exec_tf}"
    except ValueError:
        return "1D", "1M → 1W → 1D"


def _attach_confluence_metadata(all_rows_multi: list[dict[str, Any]]) -> None:
    """Attach same-direction and opposing-direction match summaries in O(N) time."""
    by_sym_dir: dict[tuple[str, str], dict[str, dict[str, Any]]] = {}
    for r in all_rows_multi:
        sym = str(r["symbol"])
        direction = str(r["direction"])
        strat_key = str(r["strategy_key"])
        style_str = str(r.get("style_profile") or "")
        exec_tf, tf_stack = _resolve_confluence_timeframes(strat_key, style_str)
        summary: dict[str, Any] = {
            "strategy_key": strat_key,
            "strategy_label": str(r.get("strategy_label") or strat_key),
            "preset_name": str(r.get("preset_name") or "Audit Default"),
            "audit_tier": str(r.get("audit_tier") or ""),
            "style_profile": style_str,
            "exec_tf": exec_tf,
            "timeframe_stack": tf_stack,
            "direction": direction,
            "suitability_verdict": str(r.get("suitability_verdict") or ""),
            "entry_price": r.get("entry_price"),
            "stop_loss": r.get("stop_loss"),
            "tp1_price": r.get("tp1_price") or r.get("lot1_target"),
            "rr_ratio": r.get("rr_ratio"),
        }
        bucket = by_sym_dir.setdefault((sym, direction), {})
        prev = bucket.get(strat_key)
        rank_new = (
            AUDIT_TIER_RANK.get(summary["audit_tier"], 9),
            _SUITABILITY_RANK.get(summary["suitability_verdict"], 9),
            strat_key,
        )
        if prev is None:
            bucket[strat_key] = summary
        else:
            rank_prev = (
                AUDIT_TIER_RANK.get(str(prev["audit_tier"]), 9),
                _SUITABILITY_RANK.get(str(prev["suitability_verdict"]), 9),
                strat_key,
            )
            if rank_new < rank_prev:
                bucket[strat_key] = summary

    sorted_by_sym_dir: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for key, strat_map in by_sym_dir.items():
        sorted_by_sym_dir[key] = sorted(
            strat_map.values(),
            key=lambda m: (
                AUDIT_TIER_RANK.get(str(m["audit_tier"]), 9),
                _SUITABILITY_RANK.get(str(m["suitability_verdict"]), 9),
                str(m["strategy_key"]),
            ),
        )

    for r in all_rows_multi:
        sym = str(r["symbol"])
        direction = str(r["direction"])
        opp_dir = "SHORT" if direction == "LONG" else "LONG"
        same_dir_matches = list(sorted_by_sym_dir.get((sym, direction), []))
        opp_dir_matches = list(sorted_by_sym_dir.get((sym, opp_dir), []))
        r["multi_strategy_confluence_count"] = len(same_dir_matches)
        r["confluence_matches"] = same_dir_matches
        r["opposing_strategy_matches"] = opp_dir_matches


def _attach_lot_metadata(
    rows: list[dict[str, Any]],
    *,
    segment: str,
    lot_map: dict[str, dict[str, Any]],
) -> None:
    for r in rows:
        if segment == "FNO":
            lot_meta = lot_map.get(str(r.get("symbol") or "").upper())
            r["lot_size"] = int(lot_meta["lot_size"]) if lot_meta else 1
            r["next_lot_size"] = lot_meta["next_lot_size"] if lot_meta else None
            r["lot_effective_month"] = lot_meta["effective_month"] if lot_meta else None
            r["lot_size_source"] = lot_meta["source"] if lot_meta else "DEFAULT_FALLBACK"
        else:
            r["lot_size"] = 1
            r["next_lot_size"] = None
            r["lot_effective_month"] = None
            r["lot_size_source"] = "CASH_EQUITY"


@router.get("/screener/strategies")
async def list_scanner_strategies() -> list[dict[str, Any]]:
    """Return available Swing/Positional scanner strategies from SCANNER_CATALOG."""
    return [
        {
            "key": m.key,
            "label": m.label,
            "description": m.description,
            "default_style": m.default_style,
            "eod_compatible": m.eod_compatible,
        }
        for m in SCANNER_CATALOG
    ]


@router.get("/screener/universe")
async def list_screener_universe(
    exchange: Literal["NSE", "BSE"] = "NSE",
    segment: Literal["CASH", "FNO"] = "FNO",
    interval: Literal["1D", "1H", "15m"] = "1D",
    preset: Literal["ACTIVE_FNO", "ALL_FNO", "NIFTY_50", "NIFTY_100", "CASH"] | None = None,
    limit: int = 500,
) -> dict[str, Any]:
    """List populated Parquet lake symbols for one-click universe & index scanning."""
    eff_segment = "CASH" if preset == "CASH" else segment
    sample_dir = parquet_path(exchange, eff_segment, interval, "_PLACEHOLDER_").parent
    if not sample_dir.is_dir():
        return {
            "exchange": exchange,
            "segment": eff_segment,
            "interval": interval,
            "preset": preset,
            "count": 0,
            "symbols": [],
        }
    safe_limit = max(1, min(limit, 4000))
    disk_symbols = sorted(p.stem for p in sample_dir.glob("*.parquet"))

    if preset == "ACTIVE_FNO":
        lot_map = await asyncio.to_thread(get_fno_lot_map)
        if lot_map:
            active_set = set(lot_map.keys())
            symbols = [s for s in disk_symbols if s.upper() in active_set]
        else:
            symbols = disk_symbols
    elif preset == "NIFTY_50":
        symbols = [s for s in disk_symbols if s.upper() in _NIFTY50_CONSTITUENTS]
    elif preset == "NIFTY_100":
        n100 = _NIFTY50_CONSTITUENTS | _NIFTY_NEXT_50_SET
        symbols = [s for s in disk_symbols if s.upper() in n100]
    else:
        symbols = disk_symbols

    return {
        "exchange": exchange,
        "segment": eff_segment,
        "interval": interval,
        "preset": preset,
        "total_available": len(symbols),
        "count": min(len(symbols), safe_limit),
        "symbols": symbols[:safe_limit],
    }


@router.get("/screener/lot-sizes")
async def list_fno_lot_sizes(symbols: str | None = None) -> dict[str, Any]:
    """Return official NSE F&O market lots stored in SQLite `fno_lot_sizes`."""
    sym_list = (
        [s.strip().upper() for s in symbols.split(",") if s.strip()] if symbols else None
    )
    lot_map = await asyncio.to_thread(get_fno_lot_map, symbols=sym_list)
    items = list(lot_map.values())
    eff_month = items[0]["effective_month"] if items else None
    return {"count": len(items), "effective_month": eff_month, "items": items}


@router.get("/screener/lot-sizes/{symbol}")
async def get_symbol_lot_size(
    symbol: str,
    segment: Literal["CASH", "FNO"] = "FNO",
) -> dict[str, Any]:
    """Resolve official NSE contract lot size for a single symbol & segment."""
    if not symbol or ".." in symbol or "/" in symbol or "\\" in symbol:
        raise HTTPException(status_code=422, detail="Invalid symbol.")
    lot, src, meta = await asyncio.to_thread(
        resolve_contract_lot_size,
        symbol=symbol.strip().upper(),
        segment=segment,
    )
    return {
        "symbol": symbol.strip().upper(),
        "segment": segment,
        "lot_size": lot,
        "next_lot_size": meta["next_lot_size"] if meta else None,
        "far_lot_size": meta["far_lot_size"] if meta else None,
        "effective_month": meta["effective_month"] if meta else None,
        "monthly_lots": meta["monthly_lots"] if meta else {},
        "source": src,
    }


@router.post("/screener/sync-lot-sizes")
async def sync_fno_lot_sizes_endpoint() -> dict[str, Any]:
    """Download official NSE `fo_mktlots.csv` and update SQLite `fno_lot_sizes`."""
    try:
        return await asyncio.to_thread(sync_official_nse_lot_sizes)
    except Exception as exc:
        raise HTTPException(
            status_code=502,
            detail=f"Failed syncing official NSE F&O lot sizes: {exc}",
        ) from exc


@router.get("/screener/margins")
async def get_nse_margins_overview() -> dict[str, Any]:
    """Return summary counts and latest trade date of SQLite `nse_margin_rates`."""
    return await asyncio.to_thread(get_nse_margin_summary)


@router.get("/screener/margins/{symbol}")
async def get_symbol_margin_rate_endpoint(
    symbol: str,
    segment: Literal["CASH", "FNO"] = "FNO",
) -> dict[str, Any]:
    """Resolve official NSE Clearing SPAN+ELM / Cash VaR+ELM margin rate for a symbol."""
    if not symbol or ".." in symbol or "/" in symbol or "\\" in symbol:
        raise HTTPException(status_code=422, detail="Invalid symbol.")
    rate = await asyncio.to_thread(
        resolve_symbol_margin_rate,
        symbol=symbol.strip().upper(),
        segment=segment,
    )
    return {
        "symbol": rate.symbol,
        "segment": rate.segment,
        "active_margin_pct": rate.active_margin_pct,
        "fno_margin_pct": rate.fno_margin_pct,
        "fno_span_pct": rate.fno_span_pct,
        "fno_elm_pct": rate.fno_elm_pct,
        "cash_delivery_pct": rate.cash_delivery_pct,
        "cash_upfront_pct": rate.cash_upfront_pct,
        "daily_volatility": rate.daily_volatility,
        "trade_date": rate.trade_date,
        "source": rate.source,
    }


@router.post("/screener/sync-margins")
async def sync_nse_margins_endpoint() -> dict[str, Any]:
    """Download official NSE Clearing `FOVOLT` & `C_VAR1` margins into SQLite."""
    try:
        return await asyncio.to_thread(sync_official_nse_margins)
    except Exception as exc:
        raise HTTPException(
            status_code=502,
            detail=f"Failed syncing official NSE Clearing margin archives: {exc}",
        ) from exc


class SetupEvaluateRequest(BaseModel):
    symbol: str = Field(min_length=1, max_length=64, pattern=_SAFE_SYMBOL_RE)
    exchange: Literal["NSE", "BSE"] = "NSE"
    segment: Literal["FNO", "CASH"] = "FNO"
    strategy_key: str = "master_mtf_custom"
    style_profile: StyleProfile = StyleProfile.SWING_CORE
    direction: Literal["BOTH", "LONG", "SHORT"] = "BOTH"
    capital: float = Field(default=1_000_000.0, gt=0.0, le=1_000_000_000.0)
    risk_capital_mode: Literal["DEDICATED_RISK", "CONSERVATIVE"] = "DEDICATED_RISK"
    sahil_params: dict[str, Any] | None = None
    option_lots: int = Field(default=2, ge=1, le=20)
    expiry_preference: Literal["auto", "current_month", "next_month"] = "auto"
    rollover_dte_days: int = Field(default=7, ge=0, le=15)


@router.post("/screener/evaluate")
async def evaluate_setup_endpoint(
    payload: SetupEvaluateRequest,
    request: Request,
) -> dict[str, Any]:
    """Interactive Trade Decision Advisor returning 4-state verdict + rule checks + suggester."""
    is_all = payload.strategy_key == ALL_STRATEGIES_KEY
    if not is_all and payload.strategy_key not in VALID_SCANNER_KEYS:
        raise HTTPException(
            status_code=422,
            detail=f"Unknown strategy_key {payload.strategy_key!r}.",
        )
    risk_mode = (
        RiskCapitalMode.DEDICATED_RISK
        if payload.risk_capital_mode == "DEDICATED_RISK"
        else RiskCapitalMode.CONSERVATIVE
    )
    if is_all:
        res = await asyncio.to_thread(
            evaluate_setup_advisor_all_strategies,
            symbol=payload.symbol,
            exchange=payload.exchange,
            segment=payload.segment,
            direction=payload.direction,
            capital=payload.capital,
            risk_capital_mode=risk_mode,
        )
    else:
        s_params: SahilParams | None = None
        if payload.sahil_params is not None:
            allowed = {f for f in SahilParams.__dataclass_fields__}
            filtered = {k: v for k, v in payload.sahil_params.items() if k in allowed}
            s_params = SahilParams(**filtered)
        res = await asyncio.to_thread(
            evaluate_setup_advisor,
            symbol=payload.symbol,
            exchange=payload.exchange,
            segment=payload.segment,
            strategy_key=payload.strategy_key,
            style_profile=payload.style_profile,
            direction=payload.direction,
            capital=payload.capital,
            risk_capital_mode=risk_mode,
            sahil_params=s_params,
        )

    # V2.7: On-demand 3-tier CASH vs F&O Option Trade Suggester (never runs in daily scan)
    evals = res.get("evaluations") or []
    rec_dir = str(res.get("recommended_direction") or "NONE")
    chosen_ev = next(
        (ev for ev in evals if ev.get("direction") == rec_dir),
        evals[0] if evals else None,
    )
    if chosen_ev is not None:
        ap = chosen_ev.get("action_plan") or {}
        runtime: AppRuntimeState | None = getattr(request.app.state, "runtime", None)
        res["trade_suggester"] = await build_trade_suggester(
            symbol=res["symbol"],
            exchange=payload.exchange,
            direction=str(chosen_ev.get("direction") or "LONG"),
            verdict=str(chosen_ev.get("verdict") or "WAIT_FOR_CONFIRMATION"),
            lot_size=int(res.get("lot_size") or 1),
            capital=payload.capital,
            one_r_inr=float(ap.get("one_r_inr") or 19_230.77),
            spot_entry=ap.get("entry_price"),
            spot_sl=ap.get("stop_loss"),
            spot_tp1=ap.get("lot1_target"),
            option_lots=payload.option_lots,
            expiry_preference=payload.expiry_preference,
            rollover_dte_days=payload.rollover_dte_days,
            runtime=runtime,
        )
    else:
        res["trade_suggester"] = None
    return res


@router.post("/screener/sync-options-snapshot")
async def sync_options_snapshot_endpoint() -> dict[str, Any]:
    """Fast 1-click refresh of latest-day NSE F&O option chain snapshot (~2s)."""
    client = NSEBhavcopyClient(delay_sec=0.0)
    try:
        return await client.sync_latest_options_snapshot(max_lookback_weekdays=5)
    except Exception as exc:
        raise HTTPException(
            status_code=502,
            detail=f"Failed refreshing NSE F&O options snapshot: {redact_secrets(str(exc))[:200]}",
        ) from exc


class OptionsHistorySyncRequest(BaseModel):
    days_back: int = Field(default=90, ge=1, le=1825)
    start_date: date | None = None
    end_date: date | None = None
    symbols: list[str] | None = None
    strikes_each_side: int = Field(default=5, ge=1, le=15)


@router.get("/screener/options-coverage")
async def get_options_coverage_endpoint() -> dict[str, Any]:
    """Return compact disk & date-range coverage of the options Parquet lake."""
    return await asyncio.to_thread(get_options_history_coverage)


@router.post("/screener/sync-options-history")
async def sync_options_history_endpoint(payload: OptionsHistorySyncRequest) -> dict[str, Any]:
    """Resumable ATM +/- 5 historical NSE F&O options backfill (isolated checkpoint)."""
    end_dt = payload.end_date or date.today()
    start_dt = payload.start_date or (end_dt - timedelta(days=payload.days_back))
    if start_dt > end_dt:
        raise HTTPException(status_code=422, detail="start_date must be <= end_date.")
    sym_filter = (
        {s.strip().upper() for s in payload.symbols if s.strip()}
        if payload.symbols
        else None
    )
    client = NSEBhavcopyClient(delay_sec=0.35)
    try:
        return await client.sync_options_history(
            start_date=start_dt,
            end_date=end_dt,
            symbols_filter=sym_filter,
            strikes_each_side=payload.strikes_each_side,
        )
    except Exception as exc:
        raise HTTPException(
            status_code=502,
            detail=f"Options history backfill failed: {redact_secrets(str(exc))[:200]}",
        ) from exc


@router.post("/screener/scan")
async def scan_screener(payload: ScreenerScanRequest) -> dict[str, Any]:
    """Run ranked multi-strategy Swing/Positional scan across requested symbols."""
    is_all_mode = payload.strategy_key == ALL_STRATEGIES_KEY
    if not is_all_mode and payload.strategy_key not in VALID_SCANNER_KEYS:
        valid = [ALL_STRATEGIES_KEY, *sorted(VALID_SCANNER_KEYS)]
        raise HTTPException(
            status_code=422,
            detail=f"Unknown strategy_key {payload.strategy_key!r}. Valid: {valid}",
        )
    t_scan0 = time.perf_counter()
    clean_syms = [s.strip().upper() for s in payload.symbols if s.strip()]
    if is_all_mode:
        split_suspects, lot_map, nifty_daily_df = await asyncio.gather(
            asyncio.to_thread(get_split_suspect_symbols),
            asyncio.to_thread(
                get_fno_lot_map,
                symbols=clean_syms if clean_syms else None,
            )
            if payload.segment == "FNO"
            else asyncio.sleep(0, result={}),
            asyncio.to_thread(load_nifty_daily_regime_df, payload.exchange),
        )
        nifty_regime_arrays = precompute_regime_arrays(nifty_daily_df)
        nifty_regime_status = get_latest_nifty_regime_status(nifty_daily_df)
        active_keys = (
            ALL_STRATEGIES_PRIMARY_KEYS + ALL_STRATEGIES_SECONDARY_KEYS
            if payload.include_secondary_scanners
            else ALL_STRATEGIES_PRIMARY_KEYS
        )
        directions_list: list[str] = list(payload.directions)
        max_workers = get_shared_pool_max_workers()
        if len(clean_syms) <= 12 or max_workers <= 1:
            workers_used = 1
            all_rows_multi = await asyncio.to_thread(
                _scan_chunk_all_strategies_worker,
                payload.exchange,
                payload.segment,
                clean_syms,
                active_keys,
                directions_list,
                split_suspects,
                nifty_regime_arrays,
            )
        else:
            workers_used = max_workers
            chunks = [clean_syms[i::workers_used] for i in range(workers_used)]
            chunks = [c for c in chunks if c]
            loop = asyncio.get_running_loop()
            chunk_results = await asyncio.gather(
                *[
                    run_in_shared_pool(
                        loop,
                        _scan_chunk_all_strategies_worker,
                        payload.exchange,
                        payload.segment,
                        chunk,
                        active_keys,
                        directions_list,
                        split_suspects,
                        nifty_regime_arrays,
                    )
                    for chunk in chunks
                ]
            )
            all_rows_multi = [r for batch in chunk_results for r in batch]
        _attach_lot_metadata(all_rows_multi, segment=payload.segment, lot_map=lot_map)
        _attach_confluence_metadata(all_rows_multi)

        all_rows_multi.sort(
            key=lambda r: (
                _SUITABILITY_RANK.get(str(r.get("suitability_verdict") or ""), 9),
                AUDIT_TIER_RANK.get(str(r.get("audit_tier") or ""), 9),
                -int(r.get("div_priority") or 0),
                -float(r["rr_ratio"]) if isinstance(r.get("rr_ratio"), int | float) else 0.0,
                str(r.get("symbol") or ""),
                str(r.get("strategy_key") or ""),
            )
        )
        return {
            "count": len(all_rows_multi),
            "strategy_key": ALL_STRATEGIES_KEY,
            "mode": ALL_STRATEGIES_KEY,
            "active_strategies": list(active_keys),
            "persisted_count": 0,
            "nifty_regime": nifty_regime_status,
            "scan_duration_ms": round((time.perf_counter() - t_scan0) * 1000.0, 1),
            "symbols_scanned": len(clean_syms),
            "workers_used": workers_used,
            "signals": all_rows_multi,
        }
    custom_params: SahilParams | None = None
    if payload.strategy_key in ("master_mtf_custom", *GFS_STRATEGY_KEYS):
        base_c = (
            GFS_DEFAULT_PARAMS
            if payload.strategy_key in GFS_STRATEGY_KEYS
            else MASTER_CUSTOM_DEFAULT_PARAMS
        )
        custom_params = SahilParams(
            adx_min=base_c.adx_min,
            adx_max=base_c.adx_max,
            di_dom_min=base_c.di_dom_min,
            di_opp_max=base_c.di_opp_max,
            momentum_oscillator=base_c.momentum_oscillator,
            rsi_period=base_c.rsi_period,
            rsi_oversold=base_c.rsi_oversold,
            rsi_overbought=base_c.rsi_overbought,
            reclaim_enabled=base_c.reclaim_enabled,
            reclaim_lookback=base_c.reclaim_lookback,
            reclaim_min_rsi=base_c.reclaim_min_rsi,
            reclaim_max_rsi=base_c.reclaim_max_rsi,
            atr_period=base_c.atr_period,
            require_r5_candle=base_c.require_r5_candle,
            lot1_rr=payload.lot1_rr if payload.lot1_rr is not None else base_c.lot1_rr,
            sl_mode=payload.sl_mode if payload.sl_mode is not None else base_c.sl_mode,
            swing_lookback=(
                payload.swing_lookback
                if payload.swing_lookback is not None
                else base_c.swing_lookback
            ),
            sl_buffer_atr=(
                payload.sl_buffer_atr
                if payload.sl_buffer_atr is not None
                else base_c.sl_buffer_atr
            ),
            min_sl_pct=(
                payload.min_sl_pct
                if payload.min_sl_pct is not None
                else base_c.min_sl_pct
            ),
            max_sl_pct=(
                payload.max_sl_pct
                if payload.max_sl_pct is not None
                else base_c.max_sl_pct
            ),
            candle_tier_filter=(
                payload.candle_tier_filter
                if payload.candle_tier_filter is not None
                else base_c.candle_tier_filter
            ),
            candle_confirm_mode=(
                payload.candle_confirm_mode
                if payload.candle_confirm_mode is not None
                else base_c.candle_confirm_mode
            ),
            runner_trail_mode=(
                payload.runner_trail_mode
                if payload.runner_trail_mode is not None
                else base_c.runner_trail_mode
            ),
            skip_last_15m_entries=(
                payload.skip_last_15m_entries
                if payload.skip_last_15m_entries is not None
                else base_c.skip_last_15m_entries
            ),
            skip_midday_chop=(
                payload.skip_midday_chop
                if payload.skip_midday_chop is not None
                else base_c.skip_midday_chop
            ),
            morning_only_entries=(
                payload.morning_only_entries
                if payload.morning_only_entries is not None
                else base_c.morning_only_entries
            ),
            use_ranked_patterns=True,
            regime_gate_enabled=(
                payload.regime_gate_mode != "off"
                if payload.regime_gate_mode is not None
                else (
                    payload.regime_gate_enabled
                    if payload.regime_gate_enabled is not None
                    else base_c.regime_gate_enabled
                )
            ),
            regime_gate_mode=(
                payload.regime_gate_mode
                if payload.regime_gate_mode is not None
                else (
                    ("ema_50_200" if payload.regime_gate_enabled else "off")
                    if payload.regime_gate_enabled is not None
                    else base_c.regime_gate_mode
                )
            ),
            block_opposing_divergence=(
                payload.block_opposing_divergence
                if payload.block_opposing_divergence is not None
                else base_c.block_opposing_divergence
            ),
        )
    split_suspects, lot_map, nifty_daily_df = await asyncio.gather(
        asyncio.to_thread(get_split_suspect_symbols),
        asyncio.to_thread(
            get_fno_lot_map,
            symbols=clean_syms if clean_syms else None,
        )
        if payload.segment == "FNO"
        else asyncio.sleep(0, result={}),
        asyncio.to_thread(load_nifty_daily_regime_df, payload.exchange),
    )
    nifty_regime_arrays = precompute_regime_arrays(nifty_daily_df)
    nifty_regime_status = get_latest_nifty_regime_status(nifty_daily_df)
    single_dirs: list[str] = list(payload.directions)
    max_workers = get_shared_pool_max_workers()
    if len(clean_syms) <= 12 or max_workers <= 1:
        workers_used = 1
        all_rows = await asyncio.to_thread(
            _scan_chunk_single_strategy_worker,
            payload.exchange,
            payload.segment,
            clean_syms,
            payload.strategy_key,
            payload.style_profile,
            single_dirs,
            split_suspects,
            custom_params,
            nifty_regime_arrays,
        )
    else:
        workers_used = max_workers
        chunks = [clean_syms[i::workers_used] for i in range(workers_used)]
        chunks = [c for c in chunks if c]
        loop = asyncio.get_running_loop()
        chunk_results = await asyncio.gather(
            *[
                run_in_shared_pool(
                    loop,
                    _scan_chunk_single_strategy_worker,
                    payload.exchange,
                    payload.segment,
                    chunk,
                    payload.strategy_key,
                    payload.style_profile,
                    single_dirs,
                    split_suspects,
                    custom_params,
                    nifty_regime_arrays,
                )
                for chunk in chunks
            ]
        )
        all_rows = [r for batch in chunk_results for r in batch]
    _attach_lot_metadata(all_rows, segment=payload.segment, lot_map=lot_map)

    ranked = rank_scanner_rows(all_rows)
    persisted_count = 0
    if payload.persist and ranked:
        to_save = [
            r for r in ranked if r.get("status") not in ("REJECTED", "EXCLUDED")
        ][:100]
        if to_save:
            now_utc = datetime.now(UTC)
            async with write_session() as session:
                for r in to_save:
                    bar_ts = (
                        datetime.fromisoformat(str(r["bar_close_time_utc"]))
                        if r.get("bar_close_time_utc")
                        else now_utc
                    )
                    session.add(
                        ScreenerSignal(
                            detected_at_utc=now_utc,
                            bar_close_time_utc=bar_ts,
                            symbol=str(r["symbol"]),
                            segment=str(r["segment"]),
                            strategy_key=str(r["strategy_key"]),
                            style_profile=str(r["style_profile"]),
                            direction=str(r["direction"]),
                            bar_state=str(r["bar_state"]),
                            tf_score=int(r.get("tf_score") or 0),
                            adx_14=r.get("adx_14"),
                            plus_di=r.get("plus_di"),
                            minus_di=r.get("minus_di"),
                            rsi_5=r.get("rsi_5"),
                            atr_value=r.get("atr_value"),
                            obv_status=str(r.get("obv_status") or ""),
                            price_action_tag=str(r.get("price_action_tag") or ""),
                            status=str(r["status"]),
                            entry_price=r.get("entry_price"),
                            stop_loss=r.get("stop_loss"),
                            lot1_target=r.get("lot1_target"),
                        )
                    )
                    persisted_count += 1

    return {
        "count": len(ranked),
        "strategy_key": payload.strategy_key,
        "persisted_count": persisted_count,
        "nifty_regime": nifty_regime_status,
        "scan_duration_ms": round((time.perf_counter() - t_scan0) * 1000.0, 1),
        "symbols_scanned": len(clean_syms),
        "workers_used": workers_used,
        "signals": ranked,
    }


async def _run_post_sync_reconcile(
    runtime: Any, exchange: str
) -> tuple[dict[str, Any] | None, str | None]:
    """Run post-sync paper book reconciliation via runtime (or fallback for stubs)."""
    reconcile_fn = getattr(runtime, "reconcile_paper_book", None)
    if callable(reconcile_fn):
        rec = await reconcile_fn(exchange=exchange, trigger="post_sync")
        err = rec["summary"]["error"]
        return (None, err) if err is not None else (rec["simulation"], None)
    try:
        sim_res = await PaperTradingSimulator().simulate_from_parquet_candles(
            exchange=exchange
        )
        return sim_res, None
    except Exception as exc:
        err_msg = redact_secrets(str(exc))[:200]
        logger.warning("Post-sync paper simulation failed: %s", err_msg)
        return None, err_msg


@router.get("/screener/sync-status")
async def get_screener_sync_status(request: Request) -> dict[str, Any]:
    """Return latest completed CM/FO/FO_OPTIONS checkpoint dates and last reconcile summary."""
    meta = await asyncio.to_thread(get_bhavcopy_sync_status)
    runtime = request.app.state.runtime
    return {
        **meta,
        "last_reconcile": getattr(runtime, "last_reconcile", None),
    }


@router.post("/screener/sync-bhavcopy")
async def sync_recent_bhavcopy(
    payload: BhavcopySyncRequest, request: Request
) -> dict[str, Any]:
    """Incremental daily EOD update (default NSE UDiFF Bhavcopy; optional Groww 1D)."""
    end_dt = date.today()
    start_dt = end_dt - timedelta(days=payload.days_back)
    symbols_filter = (
        {s.strip().upper() for s in payload.symbols if s.strip()}
        if payload.symbols
        else None
    )
    if payload.source == "GROWW":
        runtime: AppRuntimeState = request.app.state.runtime
        if runtime.credentials.has_groww_credentials() and not runtime.broker_connected:
            raise HTTPException(
                status_code=400,
                detail=(
                    "Groww credentials exist but session is disconnected. "
                    "Connect Groww first, or select NSE as the EOD backfill source."
                ),
            )
        target_syms = sorted(symbols_filter) if symbols_filter else [
            "RELIANCE",
            "TCS",
            "HDFCBANK",
            "INFY",
            "ICICIBANK",
        ]
        target_segs: tuple[Literal["CASH", "FNO"], ...] = (
            ("CASH", "FNO")
            if payload.segment == "BOTH"
            else (("CASH",) if payload.segment == "CM" else ("FNO",))
        )
        svc = HistoricalBackfillService(runtime.adapter)
        end_utc = datetime.now(UTC)
        start_utc = end_utc - timedelta(days=payload.days_back)
        rows_cm = 0
        rows_fo = 0
        failed = 0
        for seg_name in target_segs:
            for sym in target_syms:
                groww_sym = await runtime.resolve_groww_symbol(
                    exchange="NSE", segment=seg_name, trading_symbol=sym
                )
                try:
                    saved = await svc.backfill_symbol(
                        exchange="NSE",
                        segment=seg_name,
                        groww_symbol=groww_sym,
                        trading_symbol=sym,
                        interval="1D",
                        start_time_utc=start_utc,
                        end_time_utc=end_utc,
                    )
                    if seg_name == "CASH":
                        rows_cm += saved
                    else:
                        rows_fo += saved
                except Exception as exc:
                    failed += 1
                    logger.warning(
                        "Groww EOD backfill failed for %s/%s: %s",
                        seg_name,
                        sym,
                        redact_secrets(str(exc)),
                    )
        paper_sim, paper_sim_error = await _run_post_sync_reconcile(runtime, "NSE")
        return {
            "status": "ok",
            "source": "GROWW",
            "start_date": start_dt.isoformat(),
            "end_date": end_dt.isoformat(),
            "dates_attempted": payload.days_back + 1,
            "dates_skipped_checkpoint": 0,
            "dates_holiday_or_404": 0,
            "dates_failed": failed,
            "rows_written_cm": rows_cm,
            "rows_written_fo": rows_fo,
            "paper_simulation": paper_sim,
            "paper_simulation_error": paper_sim_error,
        }

    segments: tuple[Literal["CM", "FO"], ...] = (
        ("CM", "FO") if payload.segment == "BOTH" else (payload.segment,)
    )
    checkpoint_store = BhavcopyCheckpointStore()
    if payload.auto_catchup and symbols_filter is None:
        cp_meta = await asyncio.to_thread(get_bhavcopy_sync_status, checkpoint_store)
        lag_candidates: list[date] = []
        check_keys: list[str] = []
        if "CM" in segments:
            check_keys.append("latest_checkpoint_cm")
        if "FO" in segments:
            check_keys.extend(["latest_checkpoint_fo", "latest_checkpoint_options"])
        for k in check_keys:
            raw_d = cp_meta.get(k)
            if raw_d:
                try:
                    lag_candidates.append(date.fromisoformat(raw_d))
                except ValueError:
                    continue
        if lag_candidates:
            earliest_lag = min(lag_candidates)
            catchup_floor = end_dt - timedelta(days=30)
            if earliest_lag < start_dt:
                start_dt = max(catchup_floor, earliest_lag - timedelta(days=1))

    client = NSEBhavcopyClient(checkpoint_store=checkpoint_store, delay_sec=0.4)
    report = await client.sync_date_range(
        start_date=start_dt,
        end_date=end_dt,
        segments=segments,
        symbols_filter=symbols_filter,
        rebuild_htf=payload.rebuild_htf,
    )
    paper_sim, paper_sim_error = await _run_post_sync_reconcile(
        request.app.state.runtime, "NSE"
    )
    return {
        "status": "ok",
        "source": "NSE",
        "start_date": start_dt.isoformat(),
        "end_date": end_dt.isoformat(),
        "dates_attempted": report.dates_attempted,
        "dates_skipped_checkpoint": report.dates_skipped_checkpoint,
        "dates_holiday_or_404": report.dates_holiday_or_404,
        "dates_failed": report.dates_failed,
        "rows_written_cm": report.rows_written_cm,
        "rows_written_fo": report.rows_written_fo,
        "rows_written_options": report.rows_written_options,
        "unpublished_dates": report.unpublished_dates,
        "latest_checkpoint_cm": report.latest_checkpoint_cm,
        "latest_checkpoint_fo": report.latest_checkpoint_fo,
        "latest_checkpoint_options": report.latest_checkpoint_options,
        "options_snapshot_date": report.options_snapshot_date,
        "paper_simulation": paper_sim,
        "paper_simulation_error": paper_sim_error,
    }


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

    paper_sim, paper_sim_error = await _run_post_sync_reconcile(
        runtime, payload.exchange
    )
    return {
        "status": "ok",
        "broker_mode": runtime.broker_mode,
        "total_bars_saved": total_bars,
        "results": results,
        "paper_simulation": paper_sim,
        "paper_simulation_error": paper_sim_error,
    }


def _load_chart_payload_sync(
    *,
    exchange: str,
    segment: str,
    interval: str,
    symbol: str,
    runtime: AppRuntimeState,
    limit: int,
    ema_fast: int = 20,
    ema_slow: int = 50,
    sma_period: int = 20,
    bb_period: int = 20,
    bb_std: float = 1.0,
    rsi_period: int = 5,
    rsi_ma_period: int = 14,
    div_rsi_source: Literal["active", "rsi14"] = "active",
    adx_period: int = 14,
    atr_period: int = 5,
    as_of: str | None = None,
) -> dict[str, Any]:
    replay_active = as_of is not None and str(as_of).strip() != ""
    tail_n = None if (interval == "1M" or replay_active) else max(int(limit) + 260, 520)
    df = read_candles(exchange, segment, interval, symbol, tail_rows=tail_n)
    if df.empty and not (replay_active and interval in ("1D", "1W", "1M")):
        return {
            "symbol": symbol,
            "interval": interval,
            "candles": [],
            "obv_state": "EMPTY",
            **({"as_of": as_of, "replay_active": True} if replay_active else {}),
        }

    df = df.sort_values("bar_open_time").reset_index(drop=True) if not df.empty else df

    has_partial_replay_htf = False
    if replay_active:
        assert as_of is not None
        daily_for_htf: pd.DataFrame | None = None
        if interval in ("1W", "1M"):
            d_raw = read_candles(exchange, segment, "1D", symbol, tail_rows=None)
            daily_for_htf = d_raw if not d_raw.empty else None
        intraday_for_partial: pd.DataFrame | None = None
        if interval in ("1D", "1W", "1M") and is_mid_session_as_of(as_of):
            cutoff_date, cutoff_utc, _ = parse_as_of_utc(as_of)
            for intra_iv in ("15m", "1H"):
                i_raw = read_candles(exchange, segment, intra_iv, symbol, tail_rows=None)
                if i_raw.empty:
                    continue
                i_dates = (
                    pd.to_datetime(i_raw["bar_open_time"], utc=True)
                    .dt.tz_convert(_IST)
                    .dt.date
                )
                i_close_col = (
                    "bar_close_time" if "bar_close_time" in i_raw.columns else "bar_open_time"
                )
                i_close_utc = pd.to_datetime(i_raw[i_close_col], utc=True)
                if ((i_dates == cutoff_date) & (i_close_utc <= cutoff_utc)).any():
                    intraday_for_partial = i_raw
                    break
        df, _, _, has_partial_replay_htf = slice_candles_as_of(
            df,
            interval=interval,
            as_of_raw=as_of,
            daily_df=daily_for_htf,
            intraday_df=intraday_for_partial,
        )
        if df.empty:
            return {
                "symbol": symbol,
                "exchange": exchange,
                "segment": segment,
                "interval": interval,
                "candles": [],
                "obv_state": "EMPTY",
                "as_of": as_of,
                "replay_active": True,
            }

    # Append live forming provisional bar only in live mode when strictly newer than Parquet
    has_forming = False
    if not replay_active:
        forming = runtime.aggregator.get_forming_bar(
            exchange=exchange,
            segment=segment,
            interval=interval,
            trading_symbol=symbol,
        )
        if forming is not None:
            forming_open_utc = pd.to_datetime([forming.bar_open_time], utc=True)[0]
            last_parquet_open_utc = (
                pd.to_datetime([df["bar_open_time"].iloc[-1]], utc=True)[0]
                if not df.empty
                else None
            )
            if last_parquet_open_utc is None or forming_open_utc > last_parquet_open_utc:
                has_forming = True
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

    ema20 = ema(df["close"], max(2, ema_fast))
    ema50 = ema(df["close"], max(2, ema_slow))
    ema200 = ema(df["close"], 200) if len(df) >= 20 else pd.Series(float("nan"), index=df.index)
    sma20 = sma(df["close"], max(2, sma_period))
    bb = modified_bollinger(df["close"], max(2, bb_period), max(0.2, bb_std))
    safe_rsi_p = max(2, min(rsi_period, 50))
    safe_rsi_ma_p = max(2, min(rsi_ma_period, 50))
    rsi_s = rsi(df["close"], safe_rsi_p)
    rsi_ma_s = sma(rsi_s, safe_rsi_ma_p)
    rsi14_s = rsi(df["close"], 14) if safe_rsi_p != 14 else rsi_s
    div_rsi_used = safe_rsi_p if div_rsi_source == "active" else 14
    div_rsi_series = rsi_s if div_rsi_source == "active" else rsi14_s
    div_scan = detect_rsi_divergences(
        df, rsi_period=div_rsi_used, precomputed_rsi=div_rsi_series
    )
    obv_s = obv(df, closed_only=True)
    adx_p = max(5, adx_period)
    adx_df = (
        adx_dmi(df, adx_p)
        if len(df) >= adx_p * 2
        else pd.DataFrame(
            {
                "adx": [float("nan")] * len(df),
                "plus_di": [float("nan")] * len(df),
                "minus_di": [float("nan")] * len(df),
            }
        )
    )
    atr_p = max(2, atr_period)
    atr_s = atr(df, atr_p) if len(df) >= atr_p else pd.Series(float("nan"), index=df.index)
    stoch_s = stochastic_k(df, 5) if len(df) >= 5 else pd.Series(float("nan"), index=df.index)

    # P2-1: Slice back to final requested limit (+ live/partial forming bar) after warm-up
    keep_rows = int(limit) + (1 if (has_forming or has_partial_replay_htf) else 0)
    if len(df) > keep_rows:
        cut = len(df) - keep_rows
        df = df.iloc[cut:].reset_index(drop=True)
        ema20 = ema20.iloc[cut:]
        ema50 = ema50.iloc[cut:]
        ema200 = ema200.iloc[cut:]
        sma20 = sma20.iloc[cut:]
        bb = bb.iloc[cut:]
        rsi_s = rsi_s.iloc[cut:]
        rsi_ma_s = rsi_ma_s.iloc[cut:]
        rsi14_s = rsi14_s.iloc[cut:]
        obv_s = obv_s.iloc[cut:]
        adx_df = adx_df.iloc[cut:]
        atr_s = atr_s.iloc[cut:]
        stoch_s = stoch_s.iloc[cut:]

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
    ema200_vals = _opt_floats(ema200)
    sma20_vals = _opt_floats(sma20)
    bb_up_vals = _opt_floats(bb["upper"])
    bb_low_vals = _opt_floats(bb["lower"])
    rsi5_vals = _opt_floats(rsi_s)
    rsi_ma_vals = _opt_floats(rsi_ma_s)
    rsi14_vals = _opt_floats(rsi14_s)
    obv_vals = _opt_floats(obv_s)
    adx14_vals = _opt_floats(adx_df["adx"])
    plus_di_vals = _opt_floats(adx_df["plus_di"])
    minus_di_vals = _opt_floats(adx_df["minus_di"])
    atr_vals = _opt_floats(atr_s)
    stoch5_vals = _opt_floats(stoch_s)

    ref_col = (
        df["bar_close_time"].where(df["bar_close_time"].notna(), df["bar_open_time"])
        if "bar_close_time" in df.columns
        else df["bar_open_time"]
    )
    ref_utc = pd.to_datetime(ref_col, utc=True)
    close_isos: list[str] = []
    trig_dates: list[str] = []
    trig_times: list[str] = []
    for ts in ref_utc.tolist():
        dt_u = datetime.fromtimestamp(int(ts.timestamp()), tz=UTC)
        dt_i = dt_u.astimezone(_IST)
        close_isos.append(
            f"{dt_u.year:04d}-{dt_u.month:02d}-{dt_u.day:02d}"
            f"T{dt_u.hour:02d}:{dt_u.minute:02d}:{dt_u.second:02d}+00:00"
        )
        trig_dates.append(f"{dt_i.year:04d}-{dt_i.month:02d}-{dt_i.day:02d}")
        trig_times.append(f"{dt_i.hour:02d}:{dt_i.minute:02d} IST")

    candles: list[dict[str, Any]] = [
        {
            "time": times_sec[i],
            "bar_close_time_utc": close_isos[i],
            "trigger_date_ist": trig_dates[i],
            "trigger_time_ist": trig_times[i],
            "open": opens[i],
            "high": highs[i],
            "low": lows[i],
            "close": closes[i],
            "volume": volumes[i],
            "is_closed": closed_flags[i],
            "ema20": ema20_vals[i],
            "ema50": ema50_vals[i],
            "ema200": ema200_vals[i],
            "sma20": sma20_vals[i],
            "bb_upper": bb_up_vals[i],
            "bb_lower": bb_low_vals[i],
            "rsi5": rsi5_vals[i],
            "rsi_ma": rsi_ma_vals[i],
            "rsi14": rsi14_vals[i],
            "obv": obv_vals[i],
            "adx14": adx14_vals[i],
            "plus_di": plus_di_vals[i],
            "minus_di": minus_di_vals[i],
            "atr_val": atr_vals[i],
            "stoch5": stoch5_vals[i],
        }
        for i in range(len(df))
    ]

    closed_indices = [i for i, flg in enumerate(closed_flags) if flg]
    ref_latest_idx = closed_indices[-1] if closed_indices else (len(df) - 1 if len(df) > 0 else -1)
    latest_meta = (
        build_trigger_date_meta(close_isos[ref_latest_idx], interval=interval)
        if ref_latest_idx >= 0
        else build_trigger_date_meta(None, interval=interval)
    )

    first_visible_time = times_sec[0] if times_sec else 0
    rsi_divergences = []
    for ev in div_scan.events:
        if ev.end_time >= first_visible_time:
            item = ev.to_dict()
            item["tag"] = ev.badge_tag
            item["rsi_period_used"] = div_rsi_used
            rsi_divergences.append(item)
    candle_markers = scan_candle_patterns_for_chart(df, max_markers=40)

    obv_state = "PENDING_CLOSE" if (has_forming or has_partial_replay_htf) else "CLOSED"
    payload: dict[str, Any] = {
        "symbol": symbol,
        "exchange": exchange,
        "segment": segment,
        "interval": interval,
        "obv_state": obv_state,
        "latest_bar_state": (
            "PROVISIONAL" if (has_forming or has_partial_replay_htf) else "CONFIRMED"
        ),
        "latest_trigger_date_ist": latest_meta["trigger_date_ist"],
        "latest_trigger_time_ist": latest_meta["trigger_time_ist"],
        "next_session_date_ist": latest_meta["next_session_date_ist"],
        "entry_window_label": latest_meta["entry_window_label"],
        "params": {
            "ema_fast": ema_fast,
            "ema_slow": ema_slow,
            "sma_period": sma_period,
            "bb_period": bb_period,
            "bb_std": bb_std,
            "rsi_period": safe_rsi_p,
            "rsi_ma_period": safe_rsi_ma_p,
            "div_rsi_source": div_rsi_source,
            "adx_period": adx_period,
            "atr_period": atr_period,
        },
        "candles": candles,
        "candle_markers": candle_markers,
        "rsi_divergences": rsi_divergences,
    }
    if replay_active:
        payload["as_of"] = as_of
        payload["replay_active"] = True
    return payload


@router.get("/charts/{exchange}/{segment}/{interval}/{symbol}")
async def get_chart_series(
    exchange: Literal["NSE", "BSE"],
    segment: Literal["CASH", "FNO"],
    interval: Literal["1m", "3m", "5m", "15m", "30m", "1H", "1D", "1W", "1M"],
    symbol: str,
    request: Request,
    limit: int = 300,
    ema_fast: int = 20,
    ema_slow: int = 50,
    sma_period: int = 20,
    bb_period: int = 20,
    bb_std: float = 1.0,
    rsi_period: int = 5,
    rsi_ma_period: int = 14,
    div_rsi_source: Literal["active", "rsi14"] = "active",
    adx_period: int = 14,
    atr_period: int = 5,
    as_of: str | None = None,
) -> dict[str, Any]:
    """Query DuckDB/Parquet candles + indicators for Lightweight Charts v5."""
    if not symbol or ".." in symbol or "/" in symbol or "\\" in symbol:
        raise HTTPException(status_code=422, detail="Invalid symbol.")
    safe_as_of: str | None = None
    if as_of is not None and as_of.strip() != "":
        try:
            parse_as_of_utc(as_of)
            safe_as_of = as_of.strip()
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=f"Invalid as_of parameter: {exc}") from exc
    safe_limit = max(10, min(limit, 5000))
    runtime: AppRuntimeState = request.app.state.runtime
    if runtime.quote_poller is not None and safe_as_of is None:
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
        ema_fast=max(2, min(ema_fast, 200)),
        ema_slow=max(2, min(ema_slow, 300)),
        sma_period=max(2, min(sma_period, 200)),
        bb_period=max(2, min(bb_period, 100)),
        bb_std=max(0.2, min(bb_std, 4.0)),
        rsi_period=max(2, min(rsi_period, 50)),
        rsi_ma_period=max(2, min(rsi_ma_period, 50)),
        div_rsi_source=div_rsi_source,
        adx_period=max(5, min(adx_period, 50)),
        atr_period=max(2, min(atr_period, 50)),
        as_of=safe_as_of,
    )
