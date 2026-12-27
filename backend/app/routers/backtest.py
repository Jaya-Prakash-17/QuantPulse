"""FastAPI Backtest Lab router (POST /api/v1/backtest/run).

Runs CPU-bound MTF backtest + 10,000-run Monte Carlo off the asyncio event loop
(ARCH-002), persists reproducibility metadata to SQLite backtest_runs (BT-002),
and returns the TradingView-style 4-tab payload (BT-005).
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import functools
import gc
import inspect
import json
import re
import threading
import time
from dataclasses import asdict, is_dataclass
from datetime import date
from typing import Any, Literal
from uuid import uuid4

import pandas as pd
from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import select

from backend.app.backtest.cost_engine import CostOverrides, IndianCostEngine
from backend.app.backtest.engine import BacktestEngine, BacktestReport
from backend.app.backtest.exporter import export_batch_backtest, export_single_backtest
from backend.app.backtest.options_backtest import (
    OptionsBacktestConfig,
    aggregate_options_audits,
    assert_positional_1d_allowed,
    run_options_backtest,
)
from backend.app.core.worker_pool import (
    get_shared_pool,
    get_shared_pool_max_workers,
    run_in_shared_pool,
    shutdown_shared_pool,
)
from backend.app.models.database import AsyncSessionLocal, write_session
from backend.app.models.tables import BacktestRun
from backend.app.risk.matrix import RiskCapitalMode
from backend.app.storage.parquet_store import read_candles
from backend.app.strategy.gfs_strategy import GFS_DEFAULT_PARAMS, GFS_STRATEGY_KEYS
from backend.app.strategy.regime_gate import (
    RegimeArrays,
    load_nifty_daily_regime_df,
    precompute_regime_arrays,
)
from backend.app.strategy.sahil_5param import (
    MASTER_CUSTOM_DEFAULT_PARAMS,
    STYLE_MATRIX,
    SahilParams,
    StyleProfile,
    resolve_regime_gate_mode,
)
from backend.app.strategy.swing_scanners import VALID_SCANNER_KEYS
from backend.data.fno_lots import resolve_contract_lot_size
from backend.data.heal_engine import resolve_active_fno_universe

router = APIRouter(prefix="/api/v1/backtest", tags=["backtest"])

# V2.5.1: Backtest workers share the single bounded pool in backend.app.core.worker_pool.
_JOBS_LOCK = threading.Lock()
_BATCH_JOBS: dict[str, dict[str, Any]] = {}
_ACTIVE_BATCH_TASKS: set[asyncio.Task[None]] = set()
_MAX_RETAINED_JOBS = 10


def get_backtest_pool() -> concurrent.futures.Executor:
    """Return the shared bounded worker pool (alias kept for backwards compatibility)."""
    return get_shared_pool()


def shutdown_backtest_pool() -> None:
    """Shut down the shared worker pool (alias kept for backwards compatibility)."""
    shutdown_shared_pool()


def _prune_old_jobs_locked() -> None:
    done_ids = [
        jid
        for jid, info in _BATCH_JOBS.items()
        if info["status"] in ("completed", "cancelled", "failed")
    ]
    if len(done_ids) > _MAX_RETAINED_JOBS:
        done_ids.sort(key=lambda jid: float(_BATCH_JOBS[jid]["started_at"]))
        for jid in done_ids[: len(done_ids) - _MAX_RETAINED_JOBS]:
            _BATCH_JOBS.pop(jid, None)


class SahilParamsSchema(BaseModel):
    adx_min: float = Field(default=25.0, ge=5.0, le=60.0)
    adx_max: float = Field(default=75.0, ge=30.0, le=100.0)
    di_dom_min: float = Field(default=25.0, ge=0.0, le=60.0)
    di_opp_max: float = Field(default=20.0, ge=0.0, le=50.0)
    momentum_oscillator: Literal["RSI5", "STOCH5", "STOCH_RSI"] = "RSI5"
    rsi_period: int = Field(default=5, ge=2, le=30)
    rsi_oversold: float = Field(default=30.0, ge=5.0, le=50.0)
    rsi_overbought: float = Field(default=70.0, ge=50.0, le=95.0)
    reclaim_enabled: bool = True
    reclaim_lookback: int = Field(default=3, ge=1, le=10)
    reclaim_min_rsi: float = Field(default=30.0, ge=5.0, le=50.0)
    reclaim_max_rsi: float = Field(default=45.0, ge=20.0, le=65.0)
    atr_period: int = Field(default=5, ge=2, le=30)
    require_r5_candle: bool = False
    lot1_rr: float = Field(default=1.5, ge=0.5, le=5.0)
    # V2.2a / V2.2a.1 / V2.2a.2 MASTER MTF (Custom) parameters
    sl_mode: Literal["atr", "swing_low", "daily_swing_low"] = "atr"
    swing_lookback: int = Field(default=7, ge=3, le=20)
    sl_buffer_atr: float = Field(default=0.25, ge=0.0, le=2.0)
    min_sl_pct: float = Field(default=0.0, ge=0.0, le=5.0)
    max_sl_pct: float = Field(default=8.0, ge=1.0, le=25.0)
    candle_tier_filter: Literal["OFF", "TIER_1", "TIER_1_2", "ALL"] = "OFF"
    candle_confirm_mode: Literal["high_break_stop", "close_above_high"] = "high_break_stop"
    runner_trail_mode: Literal["atr_pivot", "daily_swing_low"] = "atr_pivot"
    skip_last_15m_entries: bool = False
    skip_midday_chop: bool = False
    morning_only_entries: bool = False
    use_ranked_patterns: bool = False
    regime_gate_enabled: bool = False
    regime_gate_mode: Literal["off", "ema_50_200", "ema_20_50_200"] = "off"
    block_opposing_divergence: bool = False


def _resolve_strategy_params(
    strategy_key: str, schema: SahilParamsSchema | None
) -> SahilParams | None:
    if schema is not None:
        raw = schema.model_dump()
        if strategy_key == "master_mtf_custom" or strategy_key in GFS_STRATEGY_KEYS:
            raw["use_ranked_patterns"] = True
        return SahilParams(**raw)
    if strategy_key == "master_mtf_custom":
        return MASTER_CUSTOM_DEFAULT_PARAMS
    if strategy_key in GFS_STRATEGY_KEYS:
        return GFS_DEFAULT_PARAMS
    return None


class CostOverrideSchema(BaseModel):
    stt_sell_pct: float | None = Field(default=None, ge=0.0, le=0.05)
    stt_buy_pct: float | None = Field(default=None, ge=0.0, le=0.05)
    brokerage_flat: float | None = Field(default=None, ge=0.0, le=500.0)
    slippage_mode: Literal["ticks", "rupees", "percent"] | None = None
    slippage_value: float | None = Field(default=None, ge=0.0, le=100.0)
    include_dp_charges: bool | None = None


class OptionsBacktestSchema(BaseModel):
    strike_tier: Literal["ITM_1", "ATM", "OTM_1"] = "ATM"
    min_entry_dte: int = Field(default=10, ge=1, le=90)
    forced_exit_dte: int = Field(default=2, ge=0, le=30)
    option_slippage_pct: float = Field(default=1.0, ge=0.0, le=10.0)
    min_entry_oi: int = Field(default=500, ge=0, le=10_000_000)
    min_entry_volume_contracts: int = Field(default=25, ge=0, le=10_000_000)
    max_entry_ivp: float | None = Field(default=None, ge=0.0, le=100.0)
    max_capital_per_trade_pct: float = Field(default=5.0, gt=0.0, le=95.0)
    option_tp1_pct: float | None = Field(default=100.0, ge=25.0, le=500.0)
    trail_runner_to_be_after_tp1: bool = True
    enable_lot1_partial_exit: bool = True
    trail_runner_option_to_be: bool = True
    option_sl_pct: float | None = Field(default=40.0, ge=15.0, le=80.0)
    max_hold_days: int | None = Field(default=15, ge=3, le=60)
    sizing_mode: Literal["RISK_1R", "CAPITAL_PCT"] = "RISK_1R"


def _resolve_options_config(schema: OptionsBacktestSchema | None) -> OptionsBacktestConfig:
    if schema is None:
        return OptionsBacktestConfig()
    return OptionsBacktestConfig(**schema.model_dump())


class BacktestRunRequest(BaseModel):
    symbol: str = Field(pattern=r"^[A-Za-z0-9._&-]{1,50}$")
    exchange: Literal["NSE", "BSE"] = "NSE"
    segment: Literal["CASH", "FNO"] = "CASH"
    strategy_key: str = Field(default="sahil_5param", pattern=r"^[a-z0-9_]{1,50}$")
    style_profile: StyleProfile = StyleProfile.SWING_CORE
    initial_capital: float = Field(default=1_000_000.0, gt=0.0)
    tick_size: float = Field(default=0.05, gt=0.0)
    lot_size: int | None = Field(default=None, ge=1)
    start_date: date | None = None
    end_date: date | None = None
    cash_fallback_on_oversized: bool = True
    directions: list[Literal["LONG", "SHORT"]] = Field(default=["LONG", "SHORT"])
    random_seed: int = Field(default=42, ge=0)
    mc_runs: int = Field(default=10_000, ge=1_000, le=25_000)
    mc_mode: Literal["bootstrap", "permutation"] = "bootstrap"
    cost_overrides: CostOverrideSchema | None = None
    sahil_params: SahilParamsSchema | None = None
    single_lot_exit_mode: Literal["TRAIL_AFTER_T1", "EXIT_AT_T1"] = "TRAIL_AFTER_T1"
    simulate_circuit_breaker: bool = True
    simulate_fno_rollover: bool = True
    rollover_basis_pct: float = Field(default=0.0055, ge=0.0, le=0.05)
    rollover_flat_inr_per_lot: float | None = Field(default=None, ge=0.0, le=50_000.0)
    skip_rollover_within_days: int = Field(default=3, ge=0, le=15)
    immediate_breakeven_on_lot1: bool = True
    risk_capital_mode: RiskCapitalMode = RiskCapitalMode.CONSERVATIVE
    instrument_mode: Literal["UNDERLYING", "OPTIONS_BUY"] = "UNDERLYING"
    options_config: OptionsBacktestSchema | None = None


class BatchBacktestRequest(BaseModel):
    symbols: list[str] | None = Field(default=None, max_length=250)
    exchange: Literal["NSE", "BSE"] = "NSE"
    segment: Literal["CASH", "FNO"] = "FNO"
    strategy_key: str = Field(default="sahil_5param", pattern=r"^[a-z0-9_]{1,50}$")
    style_profile: StyleProfile = StyleProfile.POSITIONAL
    initial_capital: float = Field(default=1_000_000.0, gt=0.0)
    start_date: date | None = None
    end_date: date | None = None
    directions: list[Literal["LONG", "SHORT"]] = Field(default=["LONG", "SHORT"])
    cash_fallback_on_oversized: bool = True
    sahil_params: SahilParamsSchema | None = None
    cost_overrides: CostOverrideSchema | None = None
    single_lot_exit_mode: Literal["TRAIL_AFTER_T1", "EXIT_AT_T1"] = "TRAIL_AFTER_T1"
    simulate_circuit_breaker: bool = True
    simulate_fno_rollover: bool = True
    rollover_basis_pct: float = Field(default=0.0055, ge=0.0, le=0.05)
    rollover_flat_inr_per_lot: float | None = Field(default=None, ge=0.0, le=50_000.0)
    skip_rollover_within_days: int = Field(default=3, ge=0, le=15)
    immediate_breakeven_on_lot1: bool = True
    risk_capital_mode: RiskCapitalMode = RiskCapitalMode.CONSERVATIVE
    instrument_mode: Literal["UNDERLYING", "OPTIONS_BUY"] = "UNDERLYING"
    options_config: OptionsBacktestSchema | None = None


def _load_mtf_frames(
    exchange: str,
    segment: str,
    symbol: str,
    style: StyleProfile,
    strategy_key: str = "sahil_5param",
) -> tuple[
    pd.DataFrame,
    pd.DataFrame,
    pd.DataFrame,
    bool,
    pd.DataFrame | None,
    pd.DataFrame | None,
    pd.DataFrame | None,
]:
    # V2.2b: GFS strategies ALWAYS execute on 1D with 1W + 1M (skip 1H completely for speed)
    if strategy_key in GFS_STRATEGY_KEYS:
        daily_df = read_candles(exchange, segment, "1D", symbol)
        if daily_df.empty:
            raise FileNotFoundError(
                f"No historical 1D candles found in Parquet lake for "
                f"{exchange}/{segment}/{symbol}."
            )
        weekly_df = read_candles(exchange, segment, "1W", symbol)
        monthly_df = read_candles(exchange, segment, "1M", symbol)
        return (
            daily_df,
            daily_df,
            daily_df,
            False,
            daily_df,
            weekly_df if not weekly_df.empty else None,
            monthly_df if not monthly_df.empty else None,
        )

    tf = STYLE_MATRIX[style]
    exec_df = read_candles(exchange, segment, tf.exec_tf, symbol)
    eod_fallback = False
    if exec_df.empty and tf.exec_tf != "1D":
        daily_fallback = read_candles(exchange, segment, "1D", symbol)
        if not daily_fallback.empty:
            exec_df = daily_fallback
            eod_fallback = True
    if exec_df.empty:
        raise FileNotFoundError(
            f"No historical {tf.exec_tf} or 1D candles found in Parquet lake for "
            f"{exchange}/{segment}/{symbol}."
        )
    daily_df = (
        exec_df
        if tf.exec_tf == "1D" or eod_fallback
        else read_candles(exchange, segment, "1D", symbol)
    )
    need_weekly = (
        strategy_key == "ema_score_leader"
        or style in (StyleProfile.POSITIONAL, StyleProfile.TREND_INVEST)
        or eod_fallback
        or tf.trend_tf == "1W"
        or tf.momentum_tf == "1W"
    )
    need_monthly = (
        strategy_key == "ema_score_leader"
        or style == StyleProfile.TREND_INVEST
        or tf.trend_tf == "1M"
        or tf.momentum_tf == "1M"
    )
    weekly_df = read_candles(exchange, segment, "1W", symbol) if need_weekly else pd.DataFrame()
    monthly_df = read_candles(exchange, segment, "1M", symbol) if need_monthly else pd.DataFrame()

    if eod_fallback:
        # P1-1: Degrade cleanly to 1W / 1D / 1D (POSITIONAL_EOD_FALLBACK), never silent 1D/1D/1D
        mom_df = exec_df
        trend_df = weekly_df if not weekly_df.empty else exec_df
    else:
        if tf.momentum_tf == tf.exec_tf:
            mom_df = exec_df
        elif tf.momentum_tf == "1D":
            mom_df = daily_df
        elif tf.momentum_tf == "1W":
            mom_df = weekly_df
        else:
            mom_df = read_candles(exchange, segment, tf.momentum_tf, symbol)

        if tf.trend_tf == tf.momentum_tf:
            trend_df = mom_df
        elif tf.trend_tf == "1D":
            trend_df = daily_df
        elif tf.trend_tf == "1W":
            trend_df = weekly_df
        elif tf.trend_tf == "1M":
            trend_df = monthly_df
        else:
            trend_df = read_candles(exchange, segment, tf.trend_tf, symbol)
    if mom_df.empty:
        mom_df = exec_df
    if trend_df.empty:
        trend_df = mom_df
    return (
        trend_df,
        mom_df,
        exec_df,
        eod_fallback,
        daily_df if not daily_df.empty else None,
        weekly_df if not weekly_df.empty else None,
        monthly_df if not monthly_df.empty else None,
    )


def _serialize_report(report: BacktestReport) -> dict[str, Any]:
    out: dict[str, Any] = {
        "overview": report.overview,
        "performance_summary": {
            k: asdict(v) for k, v in report.performance_summary.items()
        },
        "list_of_trades": [asdict(t) for t in report.list_of_trades],
        "open_position_mtm": (
            asdict(report.open_position_mtm) if report.open_position_mtm is not None else None
        ),
        "properties": report.properties,
        "monte_carlo": asdict(report.monte_carlo),
        "warnings": report.warnings,
        "data_hash": report.data_hash,
        "engine_version": report.engine_version,
        "cost_schedule_version": report.cost_schedule_version,
        "random_seed": report.random_seed,
    }
    if "options_audit" in report.properties:
        out["options_audit"] = report.properties["options_audit"]
    return out


def _run_backtest_subprocess(
    *,
    symbol: str,
    segment: str,
    exchange: str,
    strategy_key: str,
    style: StyleProfile,
    trend_df: pd.DataFrame,
    mom_df: pd.DataFrame,
    exec_df: pd.DataFrame,
    initial_capital: float,
    tick_size: float,
    lot_size: int,
    directions: tuple[str, ...],
    random_seed: int,
    mc_runs: int,
    mc_mode: str,
    overrides: CostOverrides | None,
    start_date: date | None,
    end_date: date | None,
    cash_fallback_on_oversized: bool,
    eod_fallback_used: bool,
    sahil_params: SahilParams | None = None,
    daily_df: pd.DataFrame | None = None,
    weekly_df: pd.DataFrame | None = None,
    monthly_df: pd.DataFrame | None = None,
    single_lot_exit_mode: Literal["TRAIL_AFTER_T1", "EXIT_AT_T1"] = "TRAIL_AFTER_T1",
    simulate_circuit_breaker: bool = True,
    simulate_fno_rollover: bool = True,
    rollover_basis_pct: float = 0.0055,
    rollover_flat_inr_per_lot: float | None = None,
    skip_rollover_within_days: int = 3,
    immediate_breakeven_on_lot1: bool = True,
    risk_capital_mode: RiskCapitalMode = RiskCapitalMode.CONSERVATIVE,
    nifty_daily_df: pd.DataFrame | None = None,
    instrument_mode: Literal["UNDERLYING", "OPTIONS_BUY"] = "UNDERLYING",
    options_config: OptionsBacktestConfig | None = None,
) -> BacktestReport:
    """Execute BacktestEngine + Monte Carlo inside an isolated worker process (ARCH-002)."""
    engine = BacktestEngine()
    rep = engine.run(
        symbol=symbol,
        segment=segment,
        exchange=exchange,
        strategy_key=strategy_key,
        style=style,
        trend_df=trend_df,
        momentum_df=mom_df,
        exec_df=exec_df,
        initial_capital=initial_capital,
        tick_size=tick_size,
        lot_size=lot_size,
        directions=directions,
        random_seed=random_seed,
        mc_runs=mc_runs,
        mc_mode=mc_mode,
        cost_overrides=overrides,
        run_mc=(instrument_mode != "OPTIONS_BUY"),
        start_date=start_date,
        end_date=end_date,
        cash_fallback_on_oversized=cash_fallback_on_oversized,
        eod_fallback_used=eod_fallback_used,
        sahil_params=sahil_params,
        daily_df=daily_df,
        weekly_df=weekly_df,
        monthly_df=monthly_df,
        single_lot_exit_mode=single_lot_exit_mode,
        simulate_circuit_breaker=simulate_circuit_breaker,
        simulate_fno_rollover=simulate_fno_rollover,
        rollover_basis_pct=rollover_basis_pct,
        rollover_flat_inr_per_lot=rollover_flat_inr_per_lot,
        skip_rollover_within_days=skip_rollover_within_days,
        immediate_breakeven_on_lot1=immediate_breakeven_on_lot1,
        risk_capital_mode=risk_capital_mode,
        nifty_daily_df=nifty_daily_df,
    )
    if instrument_mode == "OPTIONS_BUY":
        return run_options_backtest(
            rep,
            config=options_config,
            style_profile=style,
            strategy_key=strategy_key,
            exchange=exchange,
            default_lot_size=lot_size,
            initial_capital=initial_capital,
            risk_capital_mode=risk_capital_mode,
            run_mc=True,
            mc_runs=mc_runs,
            mc_mode=mc_mode,
            random_seed=random_seed,
            daily_df=daily_df,
        )
    return rep


@router.post("/run")
async def run_backtest_endpoint(payload: BacktestRunRequest) -> dict[str, Any]:
    """Run look-ahead-free MTF backtest + Monte Carlo and persist run metadata."""
    clean_symbol = payload.symbol.strip().upper()
    if payload.strategy_key not in VALID_SCANNER_KEYS:
        raise HTTPException(
            status_code=422,
            detail=(
                f"Unknown strategy_key {payload.strategy_key!r}. "
                f"Valid: {sorted(VALID_SCANNER_KEYS)}"
            ),
        )
    if payload.instrument_mode == "OPTIONS_BUY":
        try:
            assert_positional_1d_allowed(payload.style_profile, payload.strategy_key)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
    try:
        (
            trend_df,
            mom_df,
            exec_df,
            eod_fallback,
            daily_df,
            weekly_df,
            monthly_df,
        ) = await asyncio.to_thread(
            _load_mtf_frames,
            payload.exchange,
            payload.segment,
            clean_symbol,
            payload.style_profile,
            payload.strategy_key,
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    overrides = (
        CostOverrides(
            stt_sell_pct=payload.cost_overrides.stt_sell_pct,
            stt_buy_pct=payload.cost_overrides.stt_buy_pct,
            brokerage_flat=payload.cost_overrides.brokerage_flat,
            slippage_mode=payload.cost_overrides.slippage_mode,
            slippage_value=payload.cost_overrides.slippage_value,
            include_dp_charges=payload.cost_overrides.include_dp_charges,
        )
        if payload.cost_overrides is not None
        else None
    )

    resolved_lot, lot_src, lot_meta = await asyncio.to_thread(
        resolve_contract_lot_size,
        symbol=clean_symbol,
        segment=payload.segment,
        explicit_lot_size=payload.lot_size,
    )
    s_params = _resolve_strategy_params(payload.strategy_key, payload.sahil_params)
    nifty_daily_df = (
        await asyncio.to_thread(load_nifty_daily_regime_df, payload.exchange)
        if s_params is not None and resolve_regime_gate_mode(s_params) != "off"
        else None
    )

    loop = asyncio.get_running_loop()
    try:
        fn = functools.partial(
            _run_backtest_subprocess,
            symbol=clean_symbol,
            segment=payload.segment,
            exchange=payload.exchange,
            strategy_key=payload.strategy_key,
            style=payload.style_profile,
            trend_df=trend_df,
            mom_df=mom_df,
            exec_df=exec_df,
            initial_capital=payload.initial_capital,
            tick_size=payload.tick_size,
            lot_size=resolved_lot,
            directions=tuple(payload.directions),
            random_seed=payload.random_seed,
            mc_runs=payload.mc_runs,
            mc_mode=payload.mc_mode,
            overrides=overrides,
            start_date=payload.start_date,
            end_date=payload.end_date,
            cash_fallback_on_oversized=payload.cash_fallback_on_oversized,
            eod_fallback_used=eod_fallback,
            sahil_params=s_params,
            daily_df=daily_df,
            weekly_df=weekly_df,
            monthly_df=monthly_df,
            single_lot_exit_mode=payload.single_lot_exit_mode,
            simulate_circuit_breaker=payload.simulate_circuit_breaker,
            simulate_fno_rollover=payload.simulate_fno_rollover,
            rollover_basis_pct=payload.rollover_basis_pct,
            rollover_flat_inr_per_lot=payload.rollover_flat_inr_per_lot,
            skip_rollover_within_days=payload.skip_rollover_within_days,
            immediate_breakeven_on_lot1=payload.immediate_breakeven_on_lot1,
            risk_capital_mode=payload.risk_capital_mode,
            nifty_daily_df=nifty_daily_df,
            instrument_mode=payload.instrument_mode,
            options_config=_resolve_options_config(payload.options_config)
            if payload.instrument_mode == "OPTIONS_BUY"
            else None,
        )
        report = await run_in_shared_pool(loop, fn)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    serialized = _serialize_report(report)
    serialized["properties"]["lot_size_source"] = lot_src
    serialized["properties"]["next_lot_size"] = lot_meta["next_lot_size"] if lot_meta else None
    if payload.segment == "FNO" and lot_src == "DEFAULT_FALLBACK" and resolved_lot <= 1:
        warn_msg = (
            "WARNING: MISSING_FNO_LOT_SIZE (lot_source=DEFAULT_FALLBACK, lot_size=1). "
            "Run Sync NSE F&O Lots before trusting F&O contract P&L."
        )
        serialized["warnings"].append(warn_msg)
        diag = serialized["overview"].get("diagnostic")
        if isinstance(diag, dict):
            prev_note = str(diag.get("summary_note") or "")
            diag["summary_note"] = f"{warn_msg} | {prev_note}" if prev_note else warn_msg

    async with write_session() as session:
        session.add(
            BacktestRun(
                strategy_key=payload.strategy_key,
                style_profile=payload.style_profile.value,
                universe_name=payload.symbol,
                start_date=str(report.properties["start_date"]),
                end_date=str(report.properties["end_date"]),
                data_hash=report.data_hash,
                engine_version=report.engine_version,
                cost_schedule_version=report.cost_schedule_version,
                random_seed=report.random_seed,
                properties_json=json.dumps(report.properties),
                summary_metrics_json=json.dumps(serialized["performance_summary"]),
                monte_carlo_json=json.dumps(serialized["monte_carlo"]),
            )
        )

    return serialized


def _trade_to_dict(trade: Any) -> dict[str, Any]:
    if is_dataclass(trade) and not isinstance(trade, type):
        return asdict(trade)
    if isinstance(trade, dict):
        return dict(trade)
    return dict(vars(trade))


def _empty_diag_totals() -> dict[str, int]:
    return {
        "signals_fired": 0,
        "pending_expired": 0,
        "blocked_by_capital_sizing": 0,
        "cash_fallback_used": 0,
        "gap_chase_rejected": 0,
        "open_mtm_count": 0,
        "regime_gate_blocked": 0,
        "opposing_divergence_blocked": 0,
        "sl_too_tight": 0,
        "midday_chop_skipped": 0,
        "afternoon_skipped": 0,
    }


def _merge_batch_partials(
    *,
    partials: list[dict[str, Any]],
    strategy_key: str,
    style: StyleProfile,
    exchange: str,
    start_date: date | None,
    instrument_mode: Literal["UNDERLYING", "OPTIONS_BUY"] = "UNDERLYING",
) -> dict[str, Any]:
    rows: list[dict[str, Any]] = []
    all_trades: list[dict[str, Any]] = []
    open_mtm_trades: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []
    opt_audits: list[dict[str, Any]] = []
    diag_totals = _empty_diag_totals()
    cost_schedule_applied: str | None = None

    for part in partials:
        rows.extend(part["rows"])
        all_trades.extend(part["all_trades"])
        open_mtm_trades.extend(part["open_mtm_trades"])
        errors.extend(part["errors"])
        if part.get("options_audits"):
            opt_audits.extend(part["options_audits"])
        for dk, dv in part["diagnostics"].items():
            diag_totals[dk] = diag_totals.get(dk, 0) + int(dv)
        rep_sched = part.get("cost_schedule_applied")
        if rep_sched and (
            cost_schedule_applied is None
            or (
                str(rep_sched).endswith("_STRESS_TEST")
                and not str(cost_schedule_applied).endswith("_STRESS_TEST")
            )
        ):
            cost_schedule_applied = str(rep_sched)

    rows.sort(
        key=lambda r: (
            -float(r["expectancy_r"]),
            -float(r["net_profit_pct"]),
            -int(r["total_trades"]),
        )
    )
    if cost_schedule_applied is None:
        sched_ver = str(
            IndianCostEngine().resolve_schedule(
                trade_date=start_date or date.today(), exchange=exchange
            )["effective_from"]
        )
        cost_schedule_applied = (
            f"{sched_ver}_STRESS_TEST"
            if start_date is not None and start_date.isoformat() < sched_ver
            else sched_ver
        )

    def _trade_sort_key(tr: dict[str, Any]) -> tuple[str, str, int]:
        return (
            str(tr.get("entry_time_utc") or ""),
            str(tr.get("symbol") or ""),
            int(tr.get("trade_id") or 0),
        )

    all_trades.sort(key=_trade_sort_key)
    open_mtm_trades.sort(key=_trade_sort_key)
    merged_out: dict[str, Any] = {
        "strategy_key": strategy_key,
        "style_profile": style.value,
        "instrument_mode": instrument_mode,
        "symbols_tested": len(rows),
        "symbols_failed": len(errors),
        "total_trades": sum(int(r["total_trades"]) for r in rows),
        "cost_schedule_applied": cost_schedule_applied,
        "diagnostics": diag_totals,
        "results": rows,
        "all_trades": all_trades,
        "open_mtm_trades": open_mtm_trades,
        "errors": errors[:20],
    }
    if instrument_mode == "OPTIONS_BUY":
        merged_out["options_audit"] = aggregate_options_audits(opt_audits)
    return merged_out


def _run_batch_chunk_sync(
    *,
    symbols: list[str],
    exchange: str,
    segment: str,
    strategy_key: str,
    style: StyleProfile,
    initial_capital: float,
    start_date: date | None,
    end_date: date | None,
    directions: tuple[str, ...],
    cash_fallback_on_oversized: bool,
    sahil_params: SahilParams | None,
    overrides: CostOverrides | None = None,
    single_lot_exit_mode: Literal["TRAIL_AFTER_T1", "EXIT_AT_T1"] = "TRAIL_AFTER_T1",
    simulate_circuit_breaker: bool = True,
    simulate_fno_rollover: bool = True,
    rollover_basis_pct: float = 0.0055,
    rollover_flat_inr_per_lot: float | None = None,
    skip_rollover_within_days: int = 3,
    immediate_breakeven_on_lot1: bool = True,
    risk_capital_mode: RiskCapitalMode = RiskCapitalMode.CONSERVATIVE,
    nifty_regime_arrays: RegimeArrays | None = None,
    instrument_mode: Literal["UNDERLYING", "OPTIONS_BUY"] = "UNDERLYING",
    options_config: OptionsBacktestConfig | None = None,
) -> dict[str, Any]:
    """Top-level picklable worker executing a chunk of symbols in a batch backtest."""
    engine = BacktestEngine()
    rows: list[dict[str, Any]] = []
    all_trades: list[dict[str, Any]] = []
    open_mtm_trades: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []
    options_audits: list[dict[str, Any]] = []
    cost_schedule_applied: str | None = None
    diag_totals = _empty_diag_totals()

    eff_regime_arrays = nifty_regime_arrays
    if (
        eff_regime_arrays is None
        and sahil_params is not None
        and resolve_regime_gate_mode(sahil_params) != "off"
    ):
        eff_regime_arrays = precompute_regime_arrays(load_nifty_daily_regime_df(exchange))
    supports_strategy_kw = (
        "strategy_key" in inspect.signature(_load_mtf_frames).parameters
    )

    def _load_frames(seg_arg: str, sym_arg: str) -> Any:
        if supports_strategy_kw:
            return _load_mtf_frames(
                exchange, seg_arg, sym_arg, style, strategy_key=strategy_key
            )
        return _load_mtf_frames(exchange, seg_arg, sym_arg, style)

    for raw_sym in symbols:
        sym = raw_sym.strip().upper()
        if not sym:
            continue
        t_df = m_df = e_df = d_df = w_df = mo_df = None
        try:
            lot, lot_source, _ = resolve_contract_lot_size(symbol=sym, segment=segment)
            eff_seg = segment
            lot_missing_cash_fallback = False
            if segment == "FNO" and lot_source == "DEFAULT_FALLBACK" and lot <= 1:
                if not cash_fallback_on_oversized:
                    errors.append(
                        {
                            "symbol": sym,
                            "error": (
                                "MISSING_FNO_LOT_SIZE: Run Sync NSE F&O Lots "
                                "before F&O backtest."
                            ),
                        }
                    )
                    continue
                eff_seg = "CASH"
                lot = 1
                lot_missing_cash_fallback = True
            try:
                t_df, m_df, e_df, eod_fb, d_df, w_df, mo_df = _load_frames(eff_seg, sym)
            except FileNotFoundError:
                if lot_missing_cash_fallback:
                    t_df, m_df, e_df, eod_fb, d_df, w_df, mo_df = _load_frames(
                        segment, sym
                    )
                else:
                    raise
            rep = engine.run(
                symbol=sym,
                segment=eff_seg,
                exchange=exchange,
                strategy_key=strategy_key,
                style=style,
                trend_df=t_df,
                momentum_df=m_df,
                exec_df=e_df,
                initial_capital=initial_capital,
                lot_size=lot,
                directions=directions,
                cost_overrides=overrides,
                run_mc=False,
                start_date=start_date,
                end_date=end_date,
                cash_fallback_on_oversized=cash_fallback_on_oversized,
                eod_fallback_used=eod_fb,
                sahil_params=sahil_params,
                daily_df=d_df,
                weekly_df=w_df,
                monthly_df=mo_df,
                single_lot_exit_mode=single_lot_exit_mode,
                simulate_circuit_breaker=simulate_circuit_breaker,
                simulate_fno_rollover=simulate_fno_rollover,
                rollover_basis_pct=rollover_basis_pct,
                rollover_flat_inr_per_lot=rollover_flat_inr_per_lot,
                skip_rollover_within_days=skip_rollover_within_days,
                immediate_breakeven_on_lot1=immediate_breakeven_on_lot1,
                risk_capital_mode=risk_capital_mode,
                nifty_regime_arrays=eff_regime_arrays,
            )
            if instrument_mode == "OPTIONS_BUY":
                rep = run_options_backtest(
                    rep,
                    config=options_config,
                    style_profile=style,
                    strategy_key=strategy_key,
                    exchange=exchange,
                    default_lot_size=lot,
                    initial_capital=initial_capital,
                    risk_capital_mode=risk_capital_mode,
                    run_mc=False,
                    daily_df=d_df,
                )
                if isinstance(rep.properties.get("options_audit"), dict):
                    options_audits.append(rep.properties["options_audit"])
            ov = rep.overview
            rep_sched = str(rep.properties.get("cost_schedule_applied") or "")
            if rep_sched and (
                cost_schedule_applied is None
                or (
                    rep_sched.endswith("_STRESS_TEST")
                    and not cost_schedule_applied.endswith("_STRESS_TEST")
                )
            ):
                cost_schedule_applied = rep_sched
            diag = ov.get("diagnostic") or {}
            sig_fired = int(diag.get("signals_fired", 0))
            has_open_mtm = rep.open_position_mtm is not None
            diag_totals["signals_fired"] += sig_fired
            diag_totals["pending_expired"] += int(diag.get("pending_expired_count", 0))
            diag_totals["blocked_by_capital_sizing"] += int(
                diag.get("blocked_by_capital_sizing", 0)
            )
            diag_totals["cash_fallback_used"] += int(diag.get("cash_fallback_used_count", 0))
            diag_totals["gap_chase_rejected"] += int(diag.get("gap_chase_rejected_count", 0))
            diag_totals["regime_gate_blocked"] += int(diag.get("regime_gate_blocked", 0))
            diag_totals["opposing_divergence_blocked"] += int(
                diag.get("opposing_divergence_blocked", 0)
            )
            diag_totals["sl_too_tight"] += int(diag.get("sl_too_tight", 0))
            diag_totals["midday_chop_skipped"] += int(diag.get("midday_chop_skipped", 0))
            diag_totals["afternoon_skipped"] += int(diag.get("afternoon_skipped", 0))
            if has_open_mtm:
                diag_totals["open_mtm_count"] += 1

            all_m = rep.performance_summary.get("all")
            exp_r = (
                sum(t.realized_r for t in rep.list_of_trades) / len(rep.list_of_trades)
                if rep.list_of_trades
                else 0.0
            )
            data_mode_val = str(ov.get("data_mode", "MTF"))
            if lot_missing_cash_fallback:
                data_mode_val = f"{data_mode_val}_LOT_SIZE_MISSING_CASH_FALLBACK"
            data_start_val = str(rep.properties.get("start_date") or "")
            data_end_val = str(rep.properties.get("end_date") or "")
            if (not data_start_val or not data_end_val) and not e_df.empty:
                open_ts = pd.to_datetime(e_df["bar_open_time"], utc=True)
                data_start_val = data_start_val or str(open_ts.min().date())
                data_end_val = data_end_val or str(open_ts.max().date())
            rows.append(
                {
                    "symbol": sym,
                    "total_trades": int(ov["total_trades"]),
                    "signals_fired": sig_fired,
                    "has_open_mtm": has_open_mtm,
                    "win_rate_pct": float(ov["win_rate_pct"]),
                    "profit_factor": ov["profit_factor"],
                    "net_profit": float(ov["net_profit"]),
                    "net_profit_pct": float(ov["net_profit_pct"]),
                    "gross_pnl": round(sum(t.gross_pnl for t in rep.list_of_trades), 2),
                    "total_charges": round(
                        sum(t.total_charges for t in rep.list_of_trades), 2
                    ),
                    "rollover_count": sum(t.rollover_count for t in rep.list_of_trades),
                    "max_drawdown_pct": float(ov["max_drawdown_pct"]),
                    "expectancy_r": round(exp_r, 3),
                    "skewness": all_m.skewness if all_m else None,
                    "data_mode": data_mode_val,
                    "data_start": data_start_val,
                    "data_end": data_end_val,
                }
            )
            for tr in rep.list_of_trades:
                all_trades.append(_trade_to_dict(tr))
            if rep.open_position_mtm is not None:
                open_mtm_trades.append(_trade_to_dict(rep.open_position_mtm))
        except Exception as exc:
            errors.append({"symbol": sym, "error": str(exc)[:180]})
        finally:
            del t_df, m_df, e_df, d_df, w_df, mo_df

    if len(symbols) > 15:
        gc.collect()
    return {
        "rows": rows,
        "all_trades": all_trades,
        "open_mtm_trades": open_mtm_trades,
        "errors": errors,
        "options_audits": options_audits,
        "diagnostics": diag_totals,
        "cost_schedule_applied": cost_schedule_applied,
        "completed_count": len(symbols),
    }


def _chunk_symbols(symbols: list[str], chunk_size: int = 8) -> list[list[str]]:
    clean = [s.strip().upper() for s in symbols if s.strip()]
    if not clean:
        return []
    step = max(1, chunk_size)
    return [clean[i : i + step] for i in range(0, len(clean), step)]


def _run_batch_backtest_sync(
    *,
    symbols: list[str],
    exchange: str,
    segment: str,
    strategy_key: str,
    style: StyleProfile,
    initial_capital: float,
    start_date: date | None,
    end_date: date | None,
    directions: tuple[str, ...],
    cash_fallback_on_oversized: bool,
    sahil_params: SahilParams | None,
    overrides: CostOverrides | None = None,
    single_lot_exit_mode: Literal["TRAIL_AFTER_T1", "EXIT_AT_T1"] = "TRAIL_AFTER_T1",
    simulate_circuit_breaker: bool = True,
    simulate_fno_rollover: bool = True,
    rollover_basis_pct: float = 0.0055,
    rollover_flat_inr_per_lot: float | None = None,
    skip_rollover_within_days: int = 3,
    immediate_breakeven_on_lot1: bool = True,
    risk_capital_mode: RiskCapitalMode = RiskCapitalMode.CONSERVATIVE,
    instrument_mode: Literal["UNDERLYING", "OPTIONS_BUY"] = "UNDERLYING",
    options_config: OptionsBacktestConfig | None = None,
) -> dict[str, Any]:
    nifty_regime_arrays = (
        precompute_regime_arrays(load_nifty_daily_regime_df(exchange))
        if sahil_params is not None and resolve_regime_gate_mode(sahil_params) != "off"
        else None
    )
    partial = _run_batch_chunk_sync(
        symbols=symbols,
        exchange=exchange,
        segment=segment,
        strategy_key=strategy_key,
        style=style,
        initial_capital=initial_capital,
        start_date=start_date,
        end_date=end_date,
        directions=directions,
        cash_fallback_on_oversized=cash_fallback_on_oversized,
        sahil_params=sahil_params,
        overrides=overrides,
        single_lot_exit_mode=single_lot_exit_mode,
        simulate_circuit_breaker=simulate_circuit_breaker,
        simulate_fno_rollover=simulate_fno_rollover,
        rollover_basis_pct=rollover_basis_pct,
        rollover_flat_inr_per_lot=rollover_flat_inr_per_lot,
        skip_rollover_within_days=skip_rollover_within_days,
        immediate_breakeven_on_lot1=immediate_breakeven_on_lot1,
        risk_capital_mode=risk_capital_mode,
        nifty_regime_arrays=nifty_regime_arrays,
        instrument_mode=instrument_mode,
        options_config=options_config,
    )
    return _merge_batch_partials(
        partials=[partial],
        strategy_key=strategy_key,
        style=style,
        exchange=exchange,
        start_date=start_date,
        instrument_mode=instrument_mode,
    )


def _extract_overrides(schema: CostOverrideSchema | None) -> CostOverrides | None:
    if schema is None:
        return None
    return CostOverrides(
        stt_sell_pct=schema.stt_sell_pct,
        stt_buy_pct=schema.stt_buy_pct,
        brokerage_flat=schema.brokerage_flat,
        slippage_mode=schema.slippage_mode,
        slippage_value=schema.slippage_value,
        include_dp_charges=schema.include_dp_charges,
    )


async def _execute_batch_parallel(
    *,
    payload: BatchBacktestRequest,
    targets: list[str],
    s_params: SahilParams | None,
    overrides: CostOverrides | None,
    job_id: str | None = None,
) -> dict[str, Any]:
    nifty_regime_arrays = (
        await asyncio.to_thread(
            lambda: precompute_regime_arrays(load_nifty_daily_regime_df(payload.exchange))
        )
        if s_params is not None and resolve_regime_gate_mode(s_params) != "off"
        else None
    )
    chunks = _chunk_symbols(targets, chunk_size=8 if len(targets) >= 24 else max(1, len(targets)))
    loop = asyncio.get_running_loop()
    futures: list[asyncio.Future[dict[str, Any]]] = [
        asyncio.create_task(
            run_in_shared_pool(
                loop,
                functools.partial(
                    _run_batch_chunk_sync,
                    symbols=chunk,
                    exchange=payload.exchange,
                    segment=payload.segment,
                    strategy_key=payload.strategy_key,
                    style=payload.style_profile,
                    initial_capital=payload.initial_capital,
                    start_date=payload.start_date,
                    end_date=payload.end_date,
                    directions=tuple(payload.directions),
                    cash_fallback_on_oversized=payload.cash_fallback_on_oversized,
                    sahil_params=s_params,
                    overrides=overrides,
                    single_lot_exit_mode=payload.single_lot_exit_mode,
                    simulate_circuit_breaker=payload.simulate_circuit_breaker,
                    simulate_fno_rollover=payload.simulate_fno_rollover,
                    rollover_basis_pct=payload.rollover_basis_pct,
                    rollover_flat_inr_per_lot=payload.rollover_flat_inr_per_lot,
                    skip_rollover_within_days=payload.skip_rollover_within_days,
                    immediate_breakeven_on_lot1=payload.immediate_breakeven_on_lot1,
                    risk_capital_mode=payload.risk_capital_mode,
                    nifty_regime_arrays=nifty_regime_arrays,
                    instrument_mode=payload.instrument_mode,
                    options_config=_resolve_options_config(payload.options_config)
                    if payload.instrument_mode == "OPTIONS_BUY"
                    else None,
                ),
            )
        )
        for chunk in chunks
    ]
    partials: list[dict[str, Any]] = []
    for fut in asyncio.as_completed(futures):
        if job_id is not None:
            with _JOBS_LOCK:
                job = _BATCH_JOBS.get(job_id)
                if job is not None and job["cancel_requested"]:
                    for rem in futures:
                        rem.cancel()
                    job["status"] = "cancelled"
                    job["eta_sec"] = 0.0
                    _prune_old_jobs_locked()
                    return {}
        part = await fut
        partials.append(part)
        if job_id is not None:
            with _JOBS_LOCK:
                job = _BATCH_JOBS.get(job_id)
                if job is not None:
                    job["completed"] += int(part["completed_count"])
                    job["signals_found"] += int(part["diagnostics"]["signals_fired"])
                    job["trades_found"] += sum(int(r["total_trades"]) for r in part["rows"])
                    elapsed = max(0.001, time.monotonic() - float(job["started_at"]))
                    job["elapsed_sec"] = round(elapsed, 1)
                    done_n = int(job["completed"])
                    total_n = int(job["total"])
                    rate = done_n / elapsed if done_n > 0 else 0.0
                    job["eta_sec"] = round((total_n - done_n) / rate, 1) if rate > 0 else None

    return _merge_batch_partials(
        partials=partials,
        strategy_key=payload.strategy_key,
        style=payload.style_profile,
        exchange=payload.exchange,
        start_date=payload.start_date,
        instrument_mode=payload.instrument_mode,
    )


@router.post("/batch")
async def run_batch_backtest_endpoint(payload: BatchBacktestRequest) -> dict[str, Any]:
    """Run F&O portfolio batch backtest ranked by expectancy_r across active tickers."""
    if payload.strategy_key not in VALID_SCANNER_KEYS:
        raise HTTPException(
            status_code=422,
            detail=f"Unknown strategy_key {payload.strategy_key!r}.",
        )
    if payload.instrument_mode == "OPTIONS_BUY":
        try:
            assert_positional_1d_allowed(payload.style_profile, payload.strategy_key)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
    targets = (
        sorted({s.strip().upper() for s in payload.symbols if s.strip()})
        if payload.symbols
        else await asyncio.to_thread(resolve_active_fno_universe)
    )
    s_params = _resolve_strategy_params(payload.strategy_key, payload.sahil_params)
    overrides = _extract_overrides(payload.cost_overrides)
    return await _execute_batch_parallel(
        payload=payload,
        targets=targets,
        s_params=s_params,
        overrides=overrides,
    )


@router.post("/batch/start")
async def start_batch_backtest_job(payload: BatchBacktestRequest) -> dict[str, Any]:
    """Start async chunked batch backtest with live progress polling & cancellation."""
    if payload.strategy_key not in VALID_SCANNER_KEYS:
        raise HTTPException(
            status_code=422,
            detail=f"Unknown strategy_key {payload.strategy_key!r}.",
        )
    if payload.instrument_mode == "OPTIONS_BUY":
        try:
            assert_positional_1d_allowed(payload.style_profile, payload.strategy_key)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
    targets = (
        sorted({s.strip().upper() for s in payload.symbols if s.strip()})
        if payload.symbols
        else await asyncio.to_thread(resolve_active_fno_universe)
    )
    s_params = _resolve_strategy_params(payload.strategy_key, payload.sahil_params)
    overrides = _extract_overrides(payload.cost_overrides)
    job_id = uuid4().hex[:12]
    with _JOBS_LOCK:
        _BATCH_JOBS[job_id] = {
            "job_id": job_id,
            "status": "running",
            "completed": 0,
            "total": len(targets),
            "elapsed_sec": 0.0,
            "eta_sec": None,
            "signals_found": 0,
            "trades_found": 0,
            "cancel_requested": False,
            "error": None,
            "started_at": time.monotonic(),
            "result": None,
        }

    async def _runner() -> None:
        try:
            merged = await _execute_batch_parallel(
                payload=payload,
                targets=targets,
                s_params=s_params,
                overrides=overrides,
                job_id=job_id,
            )
            with _JOBS_LOCK:
                job = _BATCH_JOBS.get(job_id)
                if job is not None and job["status"] == "running":
                    job["status"] = "completed"
                    job["elapsed_sec"] = round(
                        time.monotonic() - float(job["started_at"]), 1
                    )
                    job["eta_sec"] = 0.0
                    job["result"] = merged
                    _prune_old_jobs_locked()
        except Exception as exc:
            with _JOBS_LOCK:
                job = _BATCH_JOBS.get(job_id)
                if job is not None:
                    job["status"] = "failed"
                    job["error"] = str(exc)[:240]
                    _prune_old_jobs_locked()

    task = asyncio.create_task(_runner())
    _ACTIVE_BATCH_TASKS.add(task)
    task.add_done_callback(_ACTIVE_BATCH_TASKS.discard)
    return {
        "job_id": job_id,
        "status": "running",
        "total": len(targets),
        "workers": get_shared_pool_max_workers(),
    }


@router.get("/batch/status/{job_id}")
async def get_batch_backtest_status(job_id: str) -> dict[str, Any]:
    """Return live progress snapshot for a running/finished batch backtest job."""
    with _JOBS_LOCK:
        job = _BATCH_JOBS.get(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail=f"Batch job {job_id!r} not found.")
        elapsed = (
            round(time.monotonic() - float(job["started_at"]), 1)
            if job["status"] == "running"
            else job["elapsed_sec"]
        )
        return {
            "job_id": job["job_id"],
            "status": job["status"],
            "completed": job["completed"],
            "total": job["total"],
            "elapsed_sec": elapsed,
            "eta_sec": job["eta_sec"],
            "signals_found": job["signals_found"],
            "trades_found": job["trades_found"],
            "error": job["error"],
            "result": job["result"] if job["status"] == "completed" else None,
        }


@router.post("/batch/cancel/{job_id}")
async def cancel_batch_backtest_job(job_id: str) -> dict[str, Any]:
    """Request cooperative cancellation of an in-flight batch backtest job."""
    with _JOBS_LOCK:
        job = _BATCH_JOBS.get(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail=f"Batch job {job_id!r} not found.")
        job["cancel_requested"] = True
        if job["status"] == "running":
            job["status"] = "cancelled"
        return {"job_id": job_id, "status": job["status"]}


class SingleBacktestExportRequest(BaseModel):
    format: Literal["xlsx", "csv"] = "xlsx"
    report: dict[str, Any] | None = None
    run_id: int | None = Field(default=None, ge=1)


class BatchBacktestExportRequest(BaseModel):
    format: Literal["xlsx", "csv"] = "xlsx"
    batch_report: dict[str, Any]


@router.post("/export")
async def export_single_backtest_endpoint(
    payload: SingleBacktestExportRequest,
) -> FileResponse:
    """Export single-symbol backtest report to Excel (.xlsx) or CSV (.csv)."""
    report_dict = payload.report
    if report_dict is None and payload.run_id is not None:
        async with AsyncSessionLocal() as session:
            row = (
                await session.execute(
                    select(BacktestRun).where(BacktestRun.id == payload.run_id)
                )
            ).scalar_one_or_none()
        if row is None:
            raise HTTPException(
                status_code=404, detail=f"BacktestRun {payload.run_id} not found."
            )
        raw_summary = (
            json.loads(row.summary_metrics_json) if row.summary_metrics_json else {}
        )
        perf_summary = (
            raw_summary
            if isinstance(raw_summary, dict) and "all" in raw_summary
            else {"all": raw_summary if isinstance(raw_summary, dict) else {}}
        )
        raw_all = perf_summary.get("all")
        all_m: dict[str, Any] = raw_all if isinstance(raw_all, dict) else {}
        props = json.loads(row.properties_json) if row.properties_json else {}
        report_dict = {
            "overview": {
                "symbol": row.universe_name,
                "segment": props.get("segment", ""),
                "style_profile": row.style_profile,
                "total_trades": all_m.get("total_trades", 0),
                "win_rate_pct": all_m.get("win_rate_pct", 0.0),
                "profit_factor": all_m.get("profit_factor"),
                "gross_profit_total": all_m.get("gross_profit_total"),
                "total_charges": all_m.get("total_charges"),
                "net_profit": all_m.get("net_profit"),
                "max_drawdown_pct": all_m.get("max_drawdown_pct"),
            },
            "performance_summary": perf_summary,
            "list_of_trades": [],
            "monte_carlo": json.loads(row.monte_carlo_json)
            if row.monte_carlo_json
            else {},
            "properties": props
            or {
                "start_date": row.start_date,
                "end_date": row.end_date,
            },
            "data_hash": row.data_hash,
            "engine_version": row.engine_version,
            "cost_schedule_version": row.cost_schedule_version,
        }
    if not report_dict:
        raise HTTPException(status_code=422, detail="Either report or run_id is required.")

    out_path = await asyncio.to_thread(
        export_single_backtest, report_dict, fmt=payload.format
    )
    download_name = re.sub(r"_[0-9a-f]{6}(\.[^.]+)$", r"\1", out_path.name)
    media = (
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        if payload.format == "xlsx"
        else "text/csv; charset=utf-8"
    )
    return FileResponse(path=str(out_path), filename=download_name, media_type=media)


@router.post("/batch/export")
async def export_batch_backtest_endpoint(
    payload: BatchBacktestExportRequest,
) -> FileResponse:
    """Export F&O batch backtest leaderboard to Excel (.xlsx) or CSV (.csv)."""
    out_path = await asyncio.to_thread(
        export_batch_backtest, payload.batch_report, fmt=payload.format
    )
    download_name = re.sub(r"_[0-9a-f]{6}(\.[^.]+)$", r"\1", out_path.name)
    media = (
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        if payload.format == "xlsx"
        else "text/csv; charset=utf-8"
    )
    return FileResponse(path=str(out_path), filename=download_name, media_type=media)


@router.get("/runs")
async def list_backtest_runs(limit: int = 50) -> list[dict[str, Any]]:
    """Return recent persisted backtest runs with frozen reproducibility metadata."""
    safe_limit = max(1, min(limit, 200))
    async with AsyncSessionLocal() as session:
        stmt = select(BacktestRun).order_by(BacktestRun.id.desc()).limit(safe_limit)
        rows = list((await session.execute(stmt)).scalars().all())
    return [
        {
            "id": r.id,
            "created_at_utc": r.created_at_utc.isoformat(),
            "strategy_key": r.strategy_key,
            "style_profile": r.style_profile,
            "universe_name": r.universe_name,
            "start_date": r.start_date,
            "end_date": r.end_date,
            "data_hash": r.data_hash,
            "engine_version": r.engine_version,
            "cost_schedule_version": r.cost_schedule_version,
            "random_seed": r.random_seed,
            "summary_metrics": json.loads(r.summary_metrics_json)
            if r.summary_metrics_json
            else None,
            "monte_carlo": json.loads(r.monte_carlo_json) if r.monte_carlo_json else None,
        }
        for r in rows
    ]
