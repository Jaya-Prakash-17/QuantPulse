"""Smoke-test BacktestEngine across 100% of NSE F&O symbols in the local Parquet lake."""

from __future__ import annotations

import time
from datetime import date

from backend.app.backtest.engine import BacktestEngine
from backend.app.routers.backtest import _load_mtf_frames
from backend.app.storage.parquet_store import parquet_path
from backend.app.strategy.sahil_5param import StyleProfile
from backend.data.fno_lots import get_fno_lot_map, resolve_contract_lot_size


def main() -> int:
    t0 = time.perf_counter()
    sample_dir = parquet_path("NSE", "FNO", "1D", "_PLACEHOLDER_").parent
    if not sample_dir.is_dir():
        print(f"ERROR: F&O Parquet dir missing: {sample_dir}")
        return 1

    symbols = sorted(p.stem for p in sample_dir.glob("*.parquet"))
    active_lots = get_fno_lot_map()
    engine = BacktestEngine()

    critical = {"MCX", "KALYANKJIL", "RELIANCE", "BAJFINANCE", "TCS"}
    failures: list[tuple[str, str]] = []
    zero_trades: list[str] = []
    eod_fallbacks = 0
    cash_fallbacks = 0
    total_trades = 0

    for sym in symbols:
        try:
            t_df, m_df, e_df, eod_fb = _load_mtf_frames(
                "NSE", "FNO", sym, StyleProfile.SWING_CORE
            )
            lot, _, _ = resolve_contract_lot_size(symbol=sym, segment="FNO")
            report = engine.run(
                symbol=sym,
                segment="FNO",
                exchange="NSE",
                strategy_key="sahil_5param",
                style=StyleProfile.SWING_CORE,
                trend_df=t_df,
                momentum_df=m_df,
                exec_df=e_df,
                initial_capital=1_000_000.0,
                lot_size=lot,
                mc_runs=1_000,
                start_date=date(2020, 1, 1),
                cash_fallback_on_oversized=True,
                eod_fallback_used=eod_fb,
            )
            trades = int(report.overview["total_trades"])
            total_trades += trades
            if eod_fb:
                eod_fallbacks += 1
            if report.overview.get("sizing_mode") == "CASH_EQUIVALENT_FALLBACK":
                cash_fallbacks += 1
            if trades == 0:
                zero_trades.append(sym)
            if sym in critical:
                diag = report.overview.get("diagnostic", {})
                print(
                    f"[CRITICAL] {sym}: lot={lot}, trades={trades}, "
                    f"net_pnl={report.overview['net_profit']:.2f}, "
                    f"mode={report.overview.get('sizing_mode')}, "
                    f"clamped={diag.get('clamped_start_date')}"
                )
        except Exception as exc:
            failures.append((sym, f"{type(exc).__name__}: {exc}"))

    elapsed = time.perf_counter() - t0
    active_count = sum(1 for s in symbols if s in active_lots)
    print(
        f"\nSUMMARY: scanned={len(symbols)} F&O Parquet symbols ({active_count} active lots), "
        f"failures={len(failures)}, zero_trade_symbols={len(zero_trades)}, "
        f"eod_fallback_count={eod_fallbacks}, cash_equiv_fallback_count={cash_fallbacks}, "
        f"total_trades={total_trades}, elapsed={elapsed:.2f}s"
    )
    if zero_trades:
        print(f"Zero-trade symbols (clean diagnostics): {zero_trades[:20]}")
    if failures:
        for sym, msg in failures[:15]:
            print(f"FAIL {sym}: {msg}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
