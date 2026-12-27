"""Local benchmark & zero-drift parity check for V2.5 Daily Screener optimizations.

Runs against the local NSE F&O Parquet lake (read-only) and prints:
- Cold ALL_STRATEGIES parallel scan time, symbols/sec, workers, peak RSS MB
- Warm repeat ALL_STRATEGIES scan time & symbols/sec
- Zero-drift parity check comparing full-history uncached vs optimized tail-window cached
"""

from __future__ import annotations

import asyncio
import math
import time
from typing import Any

import psutil
from backend.app.routers import screener as scr_mod
from backend.app.storage.parquet_store import SCREENER_TAIL_ROWS, clear_parquet_cache
from backend.app.strategy.regime_gate import (
    load_nifty_daily_regime_df,
    precompute_regime_arrays,
)
from backend.app.strategy.registry import ALL_STRATEGIES_PRIMARY_KEYS
from backend.data.heal_engine import resolve_active_fno_universe


def _tree_rss_mb() -> float:
    proc = psutil.Process()
    total = proc.memory_info().rss
    for child in proc.children(recursive=True):
        try:
            total += child.memory_info().rss
        except psutil.NoSuchProcess:
            continue
    return total / (1024.0 * 1024.0)


def _float_close(a: Any, b: Any, tol: float = 1e-4) -> bool:
    if a is None and b is None:
        return True
    if a is None or b is None:
        return False
    return math.isclose(float(a), float(b), abs_tol=tol, rel_tol=0.0)


async def _run_benchmark() -> None:
    symbols = resolve_active_fno_universe()
    print(f"Active F&O universe: {len(symbols)} symbols | workers={scr_mod._SCREENER_MAX_WORKERS}")
    payload = scr_mod.ScreenerScanRequest(
        symbols=symbols,
        exchange="NSE",
        segment="FNO",
        strategy_key="ALL_STRATEGIES",
        directions=["LONG", "SHORT"],
        persist=False,
    )

    # 1. Cold scan
    clear_parquet_cache()
    t0 = time.perf_counter()
    res_cold = await scr_mod.scan_screener(payload)
    cold_s = time.perf_counter() - t0
    rss_cold = _tree_rss_mb()
    print(
        f"COLD ALL_STRATEGIES: {cold_s:.2f}s ({len(symbols) / cold_s:.1f} sym/s) | "
        f"rows={res_cold['count']} | workers={res_cold['workers_used']} | "
        f"tree_rss={rss_cold:.1f} MB"
    )

    # 2. Warm repeat scan (same live process & pools)
    t1 = time.perf_counter()
    res_warm = await scr_mod.scan_screener(payload)
    warm_s = time.perf_counter() - t1
    rss_warm = _tree_rss_mb()
    print(
        f"WARM ALL_STRATEGIES: {warm_s:.2f}s ({len(symbols) / warm_s:.1f} sym/s) | "
        f"rows={res_warm['count']} | workers={res_warm['workers_used']} | "
        f"tree_rss={rss_warm:.1f} MB"
    )

    # 3. Parity check on 20 representative symbols (full history uncached vs tail cached)
    nifty_arr = precompute_regime_arrays(load_nifty_daily_regime_df("NSE"))
    sample = symbols[:20]
    mismatches = 0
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
    num_fields = ("entry_price", "stop_loss", "tp1_price", "tp2_price", "rr_ratio")
    for sym in sample:
        b_rows = scr_mod._scan_symbol_all_strategies_sync(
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
        o_rows = scr_mod._scan_symbol_all_strategies_sync(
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
        if len(b_rows) != len(o_rows):
            print(f"PARITY MISMATCH len {sym}: {len(b_rows)} vs {len(o_rows)}")
            mismatches += 1
            continue
        for b, o in zip(b_rows, o_rows, strict=True):
            for f in exact_fields:
                if o.get(f) != b.get(f):
                    print(
                        f"PARITY MISMATCH {sym}/{b['strategy_key']}/{f}: {o.get(f)} != {b.get(f)}"
                    )
                    mismatches += 1
            for f in num_fields:
                if not _float_close(o.get(f), b.get(f), tol=1e-4):
                    print(f"PARITY DRIFT {sym}/{b['strategy_key']}/{f}: {o.get(f)} != {b.get(f)}")
                    mismatches += 1

    print(f"PARITY CHECK ({len(sample)} symbols): mismatches={mismatches}")
    scr_mod.shutdown_screener_pool()


if __name__ == "__main__":
    asyncio.run(_run_benchmark())
