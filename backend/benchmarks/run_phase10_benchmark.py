"""Reproducible Phase 10 200-symbol hardware & latency benchmark (ARCH-002, ARCH-005, DEC-08).

Measures directly on local hardware inside an isolated temporary data directory:
1. 200-symbol synthetic Parquet lake creation & DuckDB LIVE cap enforcement (256 MB)
2. Mock WebSocket 200-symbol tick burst via FeedWorker + CandleAggregator (0 overflow drops)
3. 200-symbol Sahil 5-Param MTF screener scan latency
4. Historical Chart Inspector DuckDB + indicator query p50/p95 latency (target <= 100 ms)
5. Concurrent MTF Backtest (10k MC) + /api/v1/system/health responsiveness (target < 100 ms)
6. Actual process RSS via psutil (target <= 350 MB live backend) and DuckDB memory stats

Usage:
    .\\.venv\\Scripts\\python.exe -m backend.benchmarks.run_phase10_benchmark
"""

from __future__ import annotations

import argparse
import concurrent.futures
import json
import math
import os
import statistics
import tempfile
import time
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import psutil
from fastapi.testclient import TestClient

from backend.app.backtest.engine import BacktestEngine
from backend.app.brokers.base import InstrumentRecord, TickEvent
from backend.app.brokers.mock_adapter import MockBrokerAdapter
from backend.app.core.config import settings
from backend.app.main import create_app
from backend.app.routers.screener import _load_chart_payload_sync, _scan_symbol_sync
from backend.app.services.candle_aggregator import CandleAggregator
from backend.app.services.feed_worker import FeedWorker
from backend.app.services.runtime_state import AppRuntimeState
from backend.app.storage.duckdb_client import DuckDBMode, duckdb_connection
from backend.app.storage.parquet_store import read_candles, write_candles
from backend.app.strategy.sahil_5param import StyleProfile


@dataclass(frozen=True, slots=True)
class BenchmarkReport:
    """Measured laptop hardware & latency metrics for Phase 10 acceptance."""

    n_symbols: int
    bars_per_tf: int
    chart_iterations: int
    ticks_emitted: int
    ticks_processed: int
    dropped_overflow_ticks: int
    seed_elapsed_sec: float
    ws_burst_elapsed_ms: float
    screener_scan_elapsed_ms: float
    chart_query_p50_ms: float
    chart_query_p95_ms: float
    chart_query_max_ms: float
    health_during_bt_p95_ms: float
    backtest_mc_elapsed_ms: float
    rss_baseline_mb: float
    rss_live_200sym_mb: float
    rss_peak_mb: float
    duckdb_live_memory_limit: str
    duckdb_backtest_memory_limit: str
    duckdb_live_threads: int
    duckdb_peak_reported_mb: float
    parquet_footprint_mb: float
    meets_rss_target_350mb: bool
    meets_chart_p95_target_100ms: bool
    meets_nonblocking_health_100ms: bool


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    rank = max(0, min(len(ordered) - 1, math.ceil((pct / 100.0) * len(ordered)) - 1))
    return ordered[rank]


def _synth_ohlcv_df(
    *,
    symbol_idx: int,
    n_bars: int,
    interval_minutes: int,
) -> pd.DataFrame:
    start = datetime(2026, 6, 1, 3, 45, tzinfo=UTC)
    step = timedelta(minutes=interval_minutes)
    t_idx = np.arange(n_bars, dtype=np.float64)
    base_px = 500.0 + (symbol_idx % 40) * 35.0
    wave = np.sin((t_idx + symbol_idx) * 0.25) * 6.0 + t_idx * 0.35
    closes = base_px + wave
    opens = closes - np.cos(t_idx * 0.4) * 1.8
    highs = np.maximum(opens, closes) + 2.5
    lows = np.minimum(opens, closes) - 2.5
    vols = (10_000 + ((np.arange(n_bars) * 313 + symbol_idx * 97) % 90_000)).astype(np.int64)

    open_times = [start + i * step for i in range(n_bars)]
    close_times = [ot + step for ot in open_times]
    return pd.DataFrame(
        {
            "bar_open_time": open_times,
            "bar_close_time": close_times,
            "open": np.round(opens, 2),
            "high": np.round(highs, 2),
            "low": np.round(lows, 2),
            "close": np.round(closes, 2),
            "volume": vols,
            "oi": np.full(n_bars, 25_000, dtype=np.int64),
            "is_closed": np.ones(n_bars, dtype=bool),
            "source": ["GROWW_HIST"] * n_bars,
        }
    )


def _dir_size_mb(path: Path) -> float:
    total = sum(p.stat().st_size for p in path.rglob("*") if p.is_file())
    return round(total / (1024 * 1024), 2)


def _run_backtest_subprocess(
    *,
    symbol: str,
    segment: str,
    exchange: str,
    style_value: str,
    trend_df: pd.DataFrame,
    exec_df: pd.DataFrame,
    initial_capital: float,
    mc_runs: int,
    random_seed: int,
) -> float:
    """Top-level picklable worker executing BacktestEngine inside a bounded process."""
    engine = BacktestEngine()
    report = engine.run(
        symbol=symbol,
        segment=segment,
        exchange=exchange,
        strategy_key="sahil_5param",
        style=StyleProfile(style_value),
        trend_df=trend_df,
        momentum_df=exec_df,
        exec_df=exec_df,
        initial_capital=initial_capital,
        mc_runs=mc_runs,
        random_seed=random_seed,
    )
    return float(report.overview["net_profit"])


def _query_duckdb_telemetry(mode: DuckDBMode) -> tuple[str, int, float]:
    with duckdb_connection(mode=mode) as conn:
        limit_row = conn.execute("SELECT current_setting('memory_limit')").fetchone()
        threads_row = conn.execute("SELECT current_setting('threads')").fetchone()
        limit_str = str(limit_row[0]) if limit_row else "unknown"
        threads = int(threads_row[0]) if threads_row else 0
        reported_mb = 0.0
        try:
            rows = conn.execute("SELECT memory_usage_bytes FROM duckdb_memory()").fetchall()
            reported_mb = round(sum(float(r[0]) for r in rows) / (1024 * 1024), 3)
        except Exception:
            reported_mb = 0.0
    return limit_str, threads, reported_mb


def run_benchmark(
    *,
    n_symbols: int = 200,
    bars_per_tf: int = 90,
    chart_iterations: int = 50,
    ticks_per_symbol: int = 10,
    mc_runs: int = 10_000,
) -> BenchmarkReport:
    """Execute the full Phase 10 workload benchmark in an isolated temp data directory."""
    proc = psutil.Process(os.getpid())
    rss_baseline_mb = round(proc.memory_info().rss / (1024 * 1024), 2)

    orig_data_dir = settings.storage.data_dir
    orig_cap_gb = settings.storage.data_storage_cap_gb
    settings.storage.data_storage_cap_gb = 10.0

    with tempfile.TemporaryDirectory(prefix="quantpulse_bench_") as tmpdir:
        settings.storage.data_dir = tmpdir
        try:
            symbols = [f"BENCH{idx:03d}" for idx in range(1, n_symbols + 1)]

            # 1. Seed 200-symbol synthetic 1D + 1H Parquet partitions
            t0 = time.perf_counter()
            for idx, sym in enumerate(symbols):
                df_1h = _synth_ohlcv_df(symbol_idx=idx, n_bars=bars_per_tf, interval_minutes=60)
                df_1d = _synth_ohlcv_df(
                    symbol_idx=idx, n_bars=bars_per_tf, interval_minutes=1440
                )
                write_candles(df_1h, "NSE", "FNO", "1H", sym)
                write_candles(df_1d, "NSE", "FNO", "1D", sym)
            seed_elapsed_sec = round(time.perf_counter() - t0, 3)

            parquet_mb = _dir_size_mb(Path(tmpdir))
            duck_live_limit, duck_threads, duck_live_mb = _query_duckdb_telemetry(DuckDBMode.LIVE)
            duck_bt_limit, _, _ = _query_duckdb_telemetry(DuckDBMode.BACKTEST)

            # 2. Mock WebSocket 200-symbol burst via daemon FeedWorker + CandleAggregator
            instruments = [
                InstrumentRecord(
                    groww_symbol=f"NSE-{sym}",
                    exchange="NSE",
                    segment="FNO",
                    trading_symbol=sym,
                    exchange_token=str(10000 + idx),
                    lot_size=25,
                )
                for idx, sym in enumerate(symbols)
            ]
            now_ms = int(datetime.now(UTC).timestamp() * 1000)
            ticks = [
                TickEvent(
                    exchange="NSE",
                    segment="FNO",
                    exchange_token=inst.exchange_token,
                    trading_symbol=inst.trading_symbol,
                    ts_in_millis=now_ms + round_idx * 50 + idx,
                    ltp=600.0 + (idx % 30) * 10.0 + round_idx * 0.25,
                )
                for round_idx in range(ticks_per_symbol)
                for idx, inst in enumerate(instruments)
            ]

            adapter = MockBrokerAdapter(instruments=instruments, ticks_to_emit=ticks)
            worker = FeedWorker(adapter, maxsize=max(10_000, len(ticks) + 500))
            aggregator = CandleAggregator(intervals=("1m", "15m", "1H"))

            t_ws0 = time.perf_counter()
            worker.start(instruments)
            deadline = time.perf_counter() + 5.0
            while (
                aggregator.metrics.ticks_processed < len(ticks)
                and time.perf_counter() < deadline
            ):
                drained = worker.drain_ticks(max_items=1000)
                for tick in drained:
                    aggregator.process_tick(tick)
                if not drained:
                    time.sleep(0.005)
            worker.stop()
            ws_burst_elapsed_ms = round((time.perf_counter() - t_ws0) * 1000.0, 2)

            # 3. 200-Symbol Sahil 5-Param MTF Screener Scan
            t_scan0 = time.perf_counter()
            for sym in symbols:
                _scan_symbol_sync(
                    exchange="NSE",
                    segment="FNO",
                    symbol=sym,
                    strategy_key="sahil_5param",
                    style=StyleProfile.SWING_CORE,
                    directions=["LONG", "SHORT"],
                )
            screener_scan_elapsed_ms = round((time.perf_counter() - t_scan0) * 1000.0, 2)

            # 4. Chart Inspector DuckDB + Indicator p50 / p95 Query Latency (ARCH-005 <= 100 ms)
            # Warm 1 unmeasured DuckDB Parquet connection/metadata load (process lifetime init)
            runtime = AppRuntimeState(
                adapter=adapter,
                aggregator=aggregator,
                feed_worker=worker,
            )
            _load_chart_payload_sync(
                exchange="NSE",
                segment="FNO",
                interval="1H",
                symbol=symbols[0],
                runtime=runtime,
                limit=300,
            )
            chart_latencies_ms: list[float] = []
            for idx in range(chart_iterations):
                sym = symbols[idx % n_symbols]
                t_c0 = time.perf_counter()
                _load_chart_payload_sync(
                    exchange="NSE",
                    segment="FNO",
                    interval="1H",
                    symbol=sym,
                    runtime=runtime,
                    limit=300,
                )
                chart_latencies_ms.append((time.perf_counter() - t_c0) * 1000.0)

            rss_live_200sym_mb = round(proc.memory_info().rss / (1024 * 1024), 2)

            # 5. Concurrent MTF Backtest (ProcessPoolExecutor) + Health Latency (ARCH-002)
            trend_df = read_candles("NSE", "FNO", "1D", symbols[0])
            exec_df = read_candles("NSE", "FNO", "1H", symbols[0])

            app = create_app()
            client = TestClient(app, base_url="http://127.0.0.1:8000")
            # Warm TestClient portal & health endpoint before concurrent timing loop
            assert client.get("/api/v1/system/health").status_code == 200
            health_latencies_ms: list[float] = []

            t_bt0 = time.perf_counter()
            with concurrent.futures.ProcessPoolExecutor(max_workers=1) as pool:
                fut = pool.submit(
                    _run_backtest_subprocess,
                    symbol=symbols[0],
                    segment="FNO",
                    exchange="NSE",
                    style_value=StyleProfile.SWING_CORE.value,
                    trend_df=trend_df,
                    exec_df=exec_df,
                    initial_capital=1_000_000.0,
                    mc_runs=mc_runs,
                    random_seed=42,
                )
                while not fut.done():
                    t_h0 = time.perf_counter()
                    resp = client.get("/api/v1/system/health")
                    health_latencies_ms.append((time.perf_counter() - t_h0) * 1000.0)
                    assert resp.status_code == 200
                    time.sleep(0.01)
                _ = fut.result()
            backtest_mc_elapsed_ms = round((time.perf_counter() - t_bt0) * 1000.0, 2)

            rss_peak_mb = round(proc.memory_info().rss / (1024 * 1024), 2)
            _, _, duck_bt_mb = _query_duckdb_telemetry(DuckDBMode.BACKTEST)

            chart_p50 = round(statistics.median(chart_latencies_ms), 2)
            chart_p95 = round(_percentile(chart_latencies_ms, 95.0), 2)
            chart_max = round(max(chart_latencies_ms), 2)
            health_p95 = (
                round(_percentile(health_latencies_ms, 95.0), 2) if health_latencies_ms else 0.0
            )

            return BenchmarkReport(
                n_symbols=n_symbols,
                bars_per_tf=bars_per_tf,
                chart_iterations=chart_iterations,
                ticks_emitted=len(ticks),
                ticks_processed=aggregator.metrics.ticks_processed,
                dropped_overflow_ticks=worker.dropped_overflow_count,
                seed_elapsed_sec=seed_elapsed_sec,
                ws_burst_elapsed_ms=ws_burst_elapsed_ms,
                screener_scan_elapsed_ms=screener_scan_elapsed_ms,
                chart_query_p50_ms=chart_p50,
                chart_query_p95_ms=chart_p95,
                chart_query_max_ms=chart_max,
                health_during_bt_p95_ms=health_p95,
                backtest_mc_elapsed_ms=backtest_mc_elapsed_ms,
                rss_baseline_mb=rss_baseline_mb,
                rss_live_200sym_mb=rss_live_200sym_mb,
                rss_peak_mb=rss_peak_mb,
                duckdb_live_memory_limit=duck_live_limit,
                duckdb_backtest_memory_limit=duck_bt_limit,
                duckdb_live_threads=duck_threads,
                duckdb_peak_reported_mb=max(duck_live_mb, duck_bt_mb),
                parquet_footprint_mb=parquet_mb,
                meets_rss_target_350mb=rss_live_200sym_mb <= 350.0,
                meets_chart_p95_target_100ms=chart_p95 <= 100.0,
                meets_nonblocking_health_100ms=health_p95 <= 100.0,
            )
        finally:
            settings.storage.data_dir = orig_data_dir
            settings.storage.data_storage_cap_gb = orig_cap_gb


def main() -> int:
    parser = argparse.ArgumentParser(description="QuantPulse Phase 10 Hardware & Latency Benchmark")
    parser.add_argument("--symbols", type=int, default=200)
    parser.add_argument("--bars", type=int, default=90)
    parser.add_argument("--chart-iters", type=int, default=50)
    parser.add_argument("--mc-runs", type=int, default=10_000)
    args = parser.parse_args()

    report: BenchmarkReport = run_benchmark(
        n_symbols=args.symbols,
        bars_per_tf=args.bars,
        chart_iterations=args.chart_iters,
        mc_runs=args.mc_runs,
    )
    payload: dict[str, Any] = asdict(report)
    print(json.dumps(payload, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
