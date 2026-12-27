"""V2.5 Screener performance & zero-drift parity verification tests."""

from __future__ import annotations

import math
from collections import Counter
from typing import Any

import pytest

from backend.app.routers import screener as scr_mod
from backend.app.storage.parquet_store import (
    SCREENER_TAIL_ROWS,
    clear_parquet_cache,
    parquet_path,
)
from backend.app.strategy import swing_scanners as sw_mod
from backend.app.strategy.regime_gate import (
    load_nifty_daily_regime_df,
    precompute_regime_arrays,
)
from backend.app.strategy.registry import ALL_STRATEGIES_PRIMARY_KEYS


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
