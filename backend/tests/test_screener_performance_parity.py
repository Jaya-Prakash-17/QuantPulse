"""V2.5 Screener performance & zero-drift parity verification tests."""

from __future__ import annotations

import asyncio
import concurrent.futures.process
import math
from collections import Counter
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pytest

from backend.app.core import worker_pool
from backend.app.journal import paper_simulator as ps_sim_mod
from backend.app.routers import screener as scr_mod
from backend.app.storage import parquet_store as ps_mod
from backend.app.storage.parquet_store import (
    SCREENER_TAIL_ROWS,
    clear_parquet_cache,
    parquet_path,
    write_candles,
)
from backend.app.strategy import setup_advisor as adv_mod
from backend.app.strategy import swing_scanners as sw_mod
from backend.app.strategy.gfs_strategy import GFS_STRATEGY_KEYS
from backend.app.strategy.regime_gate import (
    load_nifty_daily_regime_df,
    precompute_regime_arrays,
)
from backend.app.strategy.registry import ALL_STRATEGIES_PRIMARY_KEYS
from backend.app.strategy.sahil_5param import StyleProfile


def _pick_local_symbols(limit: int = 8) -> list[str]:
    sample_dir = parquet_path("NSE", "FNO", "1D", "_PLACEHOLDER_").parent
    if not sample_dir.is_dir():
        return []
    preferred = [
        "RELIANCE",
        "TCS",
        "INFY",
        "HDFCBANK",
        "ICICIBANK",
        "SBIN",
        "LT",
        "BHARTIARTL",
        "AXISBANK",
        "SUNPHARMA",
    ]
    found = [s for s in preferred if (sample_dir / f"{s}.parquet").is_file()]
    if len(found) < limit:
        for p in sorted(sample_dir.glob("*.parquet")):
            if p.stem not in found:
                found.append(p.stem)
            if len(found) >= limit:
                break
    return found[:limit]


def _float_close(a: Any, b: Any, tol: float = 1e-4) -> bool:
    if a is None and b is None:
        return True
    if a is None or b is None:
        return False
    return math.isclose(float(a), float(b), abs_tol=tol, rel_tol=0.0)


def test_screener_all_strategies_lazy_1h_and_early_split_suspect_skip(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: Counter[tuple[str, str]] = Counter()
    real_read = scr_mod.read_candles

    def _spy_read(
        exchange: str,
        segment: str,
        interval: str,
        symbol: str,
        *,
        tail_rows: int | None = None,
    ) -> Any:
        calls[(symbol, interval)] += 1
        return real_read(exchange, segment, interval, symbol, tail_rows=tail_rows)

    monkeypatch.setattr(scr_mod, "read_candles", _spy_read)
    syms = _pick_local_symbols(2)
    target = syms[0] if syms else "RELIANCE"
    quarantined = "SPLITSUSPECT"

    # Early quarantine check: 0 read_candles calls
    out_q = scr_mod._scan_symbol_all_strategies_sync(
        exchange="NSE",
        segment="FNO",
        symbol=quarantined,
        strategy_keys=ALL_STRATEGIES_PRIMARY_KEYS,
        directions=["LONG", "SHORT"],
        split_suspect_symbols={quarantined},
        nifty_regime_arrays=precompute_regime_arrays(load_nifty_daily_regime_df("NSE")),
    )
    assert out_q == []
    assert sum(v for (sym, _iv), v in calls.items() if sym == quarantined) == 0

    # Lazy 1H skip: positional ALL_STRATEGIES must never load 1H
    scr_mod._scan_symbol_all_strategies_sync(
        exchange="NSE",
        segment="FNO",
        symbol=target,
        strategy_keys=ALL_STRATEGIES_PRIMARY_KEYS,
        directions=["LONG", "SHORT"],
        split_suspect_symbols=set(),
        nifty_regime_arrays=precompute_regime_arrays(load_nifty_daily_regime_df("NSE")),
    )
    assert calls[(target, "1H")] == 0


def test_screener_precomputed_divergence_reuses_cached_calls(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    syms = _pick_local_symbols(1)
    if not syms:
        pytest.skip("Local Parquet lake not populated")
    sym = syms[0]
    div_calls: Counter[int] = Counter()
    real_div = sw_mod.detect_rsi_divergences

    def _spy_div(df: Any, **kw: Any) -> Any:
        div_calls[len(df)] += 1
        return real_div(df, **kw)

    monkeypatch.setattr(sw_mod, "detect_rsi_divergences", _spy_div)
    nifty_arr = precompute_regime_arrays(load_nifty_daily_regime_df("NSE"))
    scr_mod._scan_symbol_all_strategies_sync(
        exchange="NSE",
        segment="FNO",
        symbol=sym,
        strategy_keys=ALL_STRATEGIES_PRIMARY_KEYS,
        directions=["LONG", "SHORT"],
        split_suspect_symbols=set(),
        nifty_regime_arrays=nifty_arr,
        use_precomputed_cache=True,
    )
    # Only 1W and 1D divergence computations per symbol (<= 3 distinct calls, never 16x)
    assert sum(div_calls.values()) <= 3, f"Expected <=3 divergence calls, got {div_calls}"


def test_screener_tail_window_matches_full_history_zero_drift() -> None:
    syms = _pick_local_symbols(8)
    if not syms:
        pytest.skip("Local Parquet lake not populated")

    clear_parquet_cache()
    nifty_arr = precompute_regime_arrays(load_nifty_daily_regime_df("NSE"))
    exact_fields = (
        "symbol",
        "strategy_key",
        "direction",
        "status",
        "rsi_div_tag",
        "pattern_badge",
        "suitability_verdict",
        "audit_tier",
    )
    numeric_fields = ("entry_price", "stop_loss", "tp1_price", "tp2_price", "rr_ratio")

    for sym in syms:
        baseline = scr_mod._scan_symbol_all_strategies_sync(
            exchange="NSE",
            segment="FNO",
            symbol=sym,
            strategy_keys=ALL_STRATEGIES_PRIMARY_KEYS,
            directions=["LONG", "SHORT"],
            split_suspect_symbols=set(),
            nifty_regime_arrays=nifty_arr,
            tail_rows_map={},
            use_precomputed_cache=False,
        )
        optimized = scr_mod._scan_symbol_all_strategies_sync(
            exchange="NSE",
            segment="FNO",
            symbol=sym,
            strategy_keys=ALL_STRATEGIES_PRIMARY_KEYS,
            directions=["LONG", "SHORT"],
            split_suspect_symbols=set(),
            nifty_regime_arrays=nifty_arr,
            tail_rows_map=SCREENER_TAIL_ROWS,
            use_precomputed_cache=True,
        )
        assert len(optimized) == len(baseline), f"Row count drift on {sym}"
        for b, o in zip(baseline, optimized, strict=True):
            for fld in exact_fields:
                assert o.get(fld) == b.get(fld), (
                    f"Field drift {sym}/{b['strategy_key']}/{fld}: {o.get(fld)} != {b.get(fld)}"
                )
            for fld in numeric_fields:
                assert _float_close(o.get(fld), b.get(fld), tol=1e-4), (
                    f"Numeric drift {sym}/{b['strategy_key']}/{fld}: {o.get(fld)} != {b.get(fld)}"
                )


def _build_synthetic_ohlcv(bars: int, *, seed: int, freq: str, start_price: float) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    dates = pd.date_range("2020-01-01 03:45:00+00:00", periods=bars, freq=freq)
    delta = pd.Timedelta(hours=1) if freq == "1h" else pd.Timedelta(hours=6, minutes=15)
    close = start_price + np.cumsum(rng.normal(0.25, 4.5, size=bars))
    close = np.maximum(close, 50.0)
    open_ = np.roll(close, 1)
    open_[0] = start_price
    spread = np.abs(rng.normal(3.5, 1.5, size=bars)) + 0.5
    high = np.maximum(open_, close) + spread * 0.6
    low = np.maximum(1.0, np.minimum(open_, close) - spread * 0.6)
    volume = rng.integers(50_000, 500_000, size=bars, dtype=np.int64)
    return pd.DataFrame(
        {
            "bar_open_time": dates,
            "bar_close_time": dates + delta,
            "open": open_,
            "high": high,
            "low": low,
            "close": close,
            "volume": pd.array(volume, dtype="Int64"),
            "oi": pd.array(np.full(bars, 100_000, dtype=np.int64), dtype="Int64"),
            "is_closed": np.full(bars, True, dtype=bool),
            "source": ["NSE_BHAVCOPY_EOD"] * bars,
        }
    )


def test_synthetic_1500_bar_tail_chunk_parity_and_gfs_short_skip(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Deterministic parity test that runs even with an empty local Parquet lake."""
    monkeypatch.setattr(ps_mod, "_data_dir", lambda: tmp_path / "data")
    clear_parquet_cache()

    daily_df = _build_synthetic_ohlcv(1500, seed=101, freq="B", start_price=1200.0)
    weekly_df = _build_synthetic_ohlcv(310, seed=102, freq="W-FRI", start_price=1200.0)
    monthly_df = _build_synthetic_ohlcv(72, seed=103, freq="ME", start_price=1200.0)
    hourly_df = _build_synthetic_ohlcv(1500, seed=104, freq="1h", start_price=1200.0)
    nifty_df = _build_synthetic_ohlcv(1500, seed=202, freq="B", start_price=15_000.0)

    sym = "SYNTHTEST"
    write_candles(daily_df, "NSE", "FNO", "1D", sym)
    write_candles(weekly_df, "NSE", "FNO", "1W", sym)
    write_candles(monthly_df, "NSE", "FNO", "1M", sym)
    write_candles(hourly_df, "NSE", "FNO", "1H", sym)
    write_candles(nifty_df, "NSE", "CASH", "1D", "NIFTY")

    nifty_arr = precompute_regime_arrays(nifty_df)
    baseline = scr_mod._scan_symbol_all_strategies_sync(
        exchange="NSE",
        segment="FNO",
        symbol=sym,
        strategy_keys=ALL_STRATEGIES_PRIMARY_KEYS,
        directions=["LONG", "SHORT"],
        split_suspect_symbols=set(),
        nifty_regime_arrays=nifty_arr,
        tail_rows_map={},
        use_precomputed_cache=False,
    )
    optimized = scr_mod._scan_symbol_all_strategies_sync(
        exchange="NSE",
        segment="FNO",
        symbol=sym,
        strategy_keys=ALL_STRATEGIES_PRIMARY_KEYS,
        directions=["LONG", "SHORT"],
        split_suspect_symbols=set(),
        nifty_regime_arrays=nifty_arr,
        tail_rows_map=SCREENER_TAIL_ROWS,
        use_precomputed_cache=True,
    )
    worker_rows = scr_mod._scan_chunk_all_strategies_worker(
        "NSE",
        "FNO",
        [sym],
        ALL_STRATEGIES_PRIMARY_KEYS,
        ["LONG", "SHORT"],
        set(),
        nifty_arr,
    )

    assert len(baseline) == len(optimized) == len(worker_rows)
    for row in optimized:
        assert not (row["strategy_key"] in GFS_STRATEGY_KEYS and row["direction"] == "SHORT")

    exact_fields = (
        "symbol",
        "strategy_key",
        "direction",
        "status",
        "rsi_div_tag",
        "pattern_badge",
        "suitability_verdict",
        "audit_tier",
    )
    numeric_fields = ("entry_price", "stop_loss", "tp1_price", "tp2_price", "rr_ratio")
    for b, o, w in zip(baseline, optimized, worker_rows, strict=True):
        for fld in exact_fields:
            assert o.get(fld) == b.get(fld) == w.get(fld)
        for fld in numeric_fields:
            assert _float_close(o.get(fld), b.get(fld), tol=1e-4)
            assert _float_close(w.get(fld), b.get(fld), tol=1e-4)

    # Single-strategy explicit GFS SHORT remains supported
    single_short = scr_mod._scan_chunk_single_strategy_worker(
        "NSE",
        "FNO",
        [sym],
        "gfs_standard",
        StyleProfile.POSITIONAL,
        ["SHORT"],
        set(),
        None,
        nifty_arr,
    )
    assert isinstance(single_short, list)
    for row in single_short:
        assert row["direction"] == "SHORT"

    # Setup Advisor uses tail_rows and passes shared precomputed_divs
    tail_seen: dict[str, int | None] = {}
    real_adv_read = adv_mod.read_candles

    def _spy_adv_read(
        exchange: str,
        segment: str,
        interval: str,
        symbol: str,
        *,
        tail_rows: int | None = None,
    ) -> pd.DataFrame:
        tail_seen[interval] = tail_rows
        return real_adv_read(exchange, segment, interval, symbol, tail_rows=tail_rows)

    monkeypatch.setattr(adv_mod, "read_candles", _spy_adv_read)
    adv_out = adv_mod.evaluate_setup_advisor(
        symbol=sym,
        exchange="NSE",
        segment="FNO",
        strategy_key="master_mtf_custom",
        style_profile=StyleProfile.POSITIONAL,
        direction="BOTH",
        nifty_regime_arrays=nifty_arr,
    )
    assert adv_out["symbol"] == sym
    assert tail_seen.get("1D") == SCREENER_TAIL_ROWS["1D"]
    assert tail_seen.get("1W") == SCREENER_TAIL_ROWS["1W"]
    clear_parquet_cache()


def test_shared_worker_pool_recovers_from_broken_process_pool(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _sample(x: int) -> int:
        return x * 3 + 1

    # Case 1: Single BrokenProcessPool resets pool and succeeds on retry
    resets = 0
    calls = 0

    class _FakePool:
        pass

    pools = [_FakePool(), _FakePool()]

    monkeypatch.setattr(worker_pool, "get_shared_pool", lambda: pools[min(calls, 1)])

    def _fake_reset(*, expected_pool: Any = None) -> None:
        nonlocal resets
        resets += 1

    monkeypatch.setattr(worker_pool, "reset_shared_pool", _fake_reset)

    async def _run_single_break() -> int:
        loop = asyncio.get_running_loop()
        orig_exec = loop.run_in_executor

        async def _flaky_exec(executor: Any, func: Any, *args: Any) -> Any:
            nonlocal calls
            calls += 1
            if calls == 1:
                raise concurrent.futures.process.BrokenProcessPool("simulated crash")
            return func(*args)

        monkeypatch.setattr(loop, "run_in_executor", _flaky_exec)
        try:
            return await worker_pool.run_in_shared_pool(loop, _sample, 10)
        finally:
            monkeypatch.setattr(loop, "run_in_executor", orig_exec)

    assert asyncio.run(_run_single_break()) == 31
    assert resets == 1
    assert calls == 2

    # Case 2: Repeated BrokenProcessPool falls back cleanly to asyncio.to_thread
    resets = 0
    calls = 0

    async def _run_double_break() -> int:
        loop = asyncio.get_running_loop()
        orig_exec = loop.run_in_executor

        async def _always_broken(executor: Any, func: Any, *args: Any) -> Any:
            nonlocal calls
            if executor is None:
                return await orig_exec(None, func, *args)
            calls += 1
            raise concurrent.futures.process.BrokenProcessPool("simulated persistent crash")

        monkeypatch.setattr(loop, "run_in_executor", _always_broken)
        try:
            return await worker_pool.run_in_shared_pool(loop, _sample, 12)
        finally:
            monkeypatch.setattr(loop, "run_in_executor", orig_exec)

    assert asyncio.run(_run_double_break()) == 37
    assert resets == 2
    assert calls == 2


def test_paper_simulator_lru_caches_bounded() -> None:
    orig_daily = dict(ps_sim_mod._DAILY_ATR5_CACHE)
    orig_sig = dict(ps_sim_mod._EXEC_PARQUET_SIG_CACHE)
    try:
        ps_sim_mod._DAILY_ATR5_CACHE.clear()
        ps_sim_mod._EXEC_PARQUET_SIG_CACHE.clear()
        cap = ps_sim_mod._SIMULATOR_CACHE_MAX_SIZE
        for i in range(cap + 25):
            ps_sim_mod._lru_cache_set(
                ps_sim_mod._DAILY_ATR5_CACHE, ("d", "NSE", "FNO", f"S{i}"), ("2026-12-27", float(i))
            )
            ps_sim_mod._lru_cache_set(
                ps_sim_mod._EXEC_PARQUET_SIG_CACHE,
                ("d", i, "NSE", "FNO", "1D", f"S{i}"),
                (i, i),
            )
        assert len(ps_sim_mod._DAILY_ATR5_CACHE) == cap
        assert len(ps_sim_mod._EXEC_PARQUET_SIG_CACHE) == cap
        assert ("d", "NSE", "FNO", "S0") not in ps_sim_mod._DAILY_ATR5_CACHE
        assert ("d", "NSE", "FNO", f"S{cap + 24}") in ps_sim_mod._DAILY_ATR5_CACHE
    finally:
        ps_sim_mod._DAILY_ATR5_CACHE.clear()
        ps_sim_mod._DAILY_ATR5_CACHE.update(orig_daily)
        ps_sim_mod._EXEC_PARQUET_SIG_CACHE.clear()
        ps_sim_mod._EXEC_PARQUET_SIG_CACHE.update(orig_sig)


def test_shared_worker_pool_env_clamping(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("QUANTPULSE_WORKERS", "99")
    assert worker_pool.resolve_shared_pool_max_workers() == 8
    monkeypatch.setenv("QUANTPULSE_WORKERS", "1")
    assert worker_pool.resolve_shared_pool_max_workers() == 1
    monkeypatch.setenv("QUANTPULSE_WORKERS", "invalid")
    assert 1 <= worker_pool.resolve_shared_pool_max_workers() <= 4
