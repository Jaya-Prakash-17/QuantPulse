"""Regression tests for Audit #3 fixes (AUDIT3-01 through AUDIT3-05)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pandas as pd
import pytest

from backend.app.backtest.monte_carlo import run_monte_carlo
from backend.app.brokers.groww_adapter import GrowwBrokerAdapter
from backend.app.core.rate_limiter import RateLimiterRegistry
from backend.app.storage.csv_importer import resample_15m_to_htf


class _FakeGrowwApi:
    def __init__(self, *, quote_payload: dict[str, Any] | None = None) -> None:
        self.quote_payload = quote_payload or {}
        self.hist_calls: list[dict[str, Any]] = []

    def get_quote(self, **kwargs: Any) -> dict[str, Any]:
        return self.quote_payload

    def get_historical_candles(self, **kwargs: Any) -> dict[str, Any]:
        self.hist_calls.append(kwargs)
        return {"candles": []}


def _make_adapter(fake_api: _FakeGrowwApi) -> GrowwBrokerAdapter:
    adapter = GrowwBrokerAdapter(
        rate_limiter=RateLimiterRegistry(
            auth_per_day=10,
            live_per_sec=100,
            live_per_min=1000,
            non_trading_per_sec=100,
            non_trading_per_min=1000,
        ),
        api_factory=lambda _tok: fake_api,
    )
    adapter._api = fake_api
    return adapter


def test_groww_1h_1515_bar_clamps_close_to_1530_ist() -> None:
    raw = {
        "candles": [
            ["2026-04-06T09:45:00Z", 100.0, 102.0, 99.5, 101.0, 12345, 500],
        ]
    }
    bars = GrowwBrokerAdapter._parse_candles_payload(raw, 60, interval="1H")
    assert len(bars) == 1
    assert bars[0].bar_open_time == datetime(2026, 4, 6, 9, 45, tzinfo=UTC)
    assert bars[0].bar_close_time == datetime(2026, 4, 6, 10, 0, tzinfo=UTC)


def test_groww_1d_bar_closes_same_day_1530_ist() -> None:
    raw = {
        "candles": [
            ["2026-04-06T03:45:00Z", 100.0, 105.0, 99.0, 104.0, 99999, 1000],
        ]
    }
    bars = GrowwBrokerAdapter._parse_candles_payload(raw, 1440, interval="1D")
    assert len(bars) == 1
    assert bars[0].bar_open_time == datetime(2026, 4, 6, 3, 45, tzinfo=UTC)
    assert bars[0].bar_close_time == datetime(2026, 4, 6, 10, 0, tzinfo=UTC)


def test_groww_1w_and_1m_close_times_end_at_1530_ist() -> None:
    weekly_raw = {
        "candles": [
            ["2026-04-06T03:45:00Z", 100.0, 108.0, 98.0, 106.0, 500000, None],
        ]
    }
    weekly = GrowwBrokerAdapter._parse_candles_payload(weekly_raw, 10080, interval="1W")
    assert len(weekly) == 1
    assert weekly[0].bar_close_time == datetime(2026, 4, 10, 10, 0, tzinfo=UTC)

    # 2026-05-31 is a Sunday -> monthly bar closes Friday 2026-05-29 15:30 IST (10:00 UTC)
    monthly_raw = {
        "candles": [
            ["2026-05-01T03:45:00Z", 200.0, 220.0, 195.0, 215.0, 1200000, None],
        ]
    }
    monthly = GrowwBrokerAdapter._parse_candles_payload(monthly_raw, 43200, interval="1M")
    assert len(monthly) == 1
    assert monthly[0].bar_close_time == datetime(2026, 5, 29, 10, 0, tzinfo=UTC)


async def test_groww_get_quote_normalizes_epoch_seconds_to_ms() -> None:
    adapter_sec = _make_adapter(
        _FakeGrowwApi(quote_payload={"last_price": 1500.0, "last_trade_time": 1743484500})
    )
    q_sec = await adapter_sec.get_quote(
        exchange="NSE", segment="CASH", trading_symbol="RELIANCE"
    )
    assert q_sec.timestamp_ms == 1743484500000

    adapter_ms = _make_adapter(
        _FakeGrowwApi(
            quote_payload={"last_price": 1500.0, "last_trade_time": 1743484500000}
        )
    )
    q_ms = await adapter_ms.get_quote(
        exchange="NSE", segment="CASH", trading_symbol="RELIANCE"
    )
    assert q_ms.timestamp_ms == 1743484500000


async def test_groww_historical_naive_utc_not_shifted() -> None:
    fake_api = _FakeGrowwApi()
    adapter = _make_adapter(fake_api)

    await adapter.get_historical_candles(
        exchange="NSE",
        segment="CASH",
        groww_symbol="NSE-RELIANCE",
        interval="15m",
        start_time_utc=datetime(2026, 4, 6, 3, 45),  # naive UTC -> 09:15 IST
        end_time_utc=datetime(2026, 4, 6, 10, 0),  # naive UTC -> 15:30 IST
    )
    assert len(fake_api.hist_calls) == 1
    assert fake_api.hist_calls[0]["start_time"] == "2026-04-06 09:15:00"
    assert fake_api.hist_calls[0]["end_time"] == "2026-04-06 15:30:00"


def test_monte_carlo_compounded_obs_respects_dedicated_risk_one_r() -> None:
    res = run_monte_carlo(
        [1.0, 1.0],
        initial_capital=100_000.0,
        one_r_rupees=100.0,
        oas=100,
        sizing_mode="compounded_OBS",
        n_runs=1_000,
        random_seed=42,
    )
    assert res.terminal_p50 == pytest.approx(round(100_000.0 * (1.001**2), 2))
    assert res.terminal_p50 == pytest.approx(100_200.10)


def test_csv_resample_1h_drops_preopen_bars() -> None:
    rows = [
        # 09:00 IST pre-open -> must be dropped (no 08:15 IST bucket)
        (datetime(2026, 4, 6, 3, 30, tzinfo=UTC), 99.0, 100.0, 98.0, 99.5),
        # 09:15 IST regular open
        (datetime(2026, 4, 6, 3, 45, tzinfo=UTC), 100.0, 102.0, 99.5, 101.0),
        # 15:15 IST final session bar (give unclamped 10:15 UTC close to verify clamping)
        (datetime(2026, 4, 6, 9, 45, tzinfo=UTC), 101.0, 103.0, 100.5, 102.5),
    ]
    df_15m = pd.DataFrame(
        [
            {
                "bar_open_time": t_open,
                "bar_close_time": t_open + timedelta(minutes=30),
                "open": o,
                "high": h,
                "low": lo,
                "close": c,
                "volume": 1000,
                "oi": pd.NA,
                "is_closed": True,
                "source": "CSV_IMPORT",
            }
            for t_open, o, h, lo, c in rows
        ]
    )
    out = resample_15m_to_htf(df_15m, "1H")
    assert len(out) == 2
    open_times_ist = out["bar_open_time"].dt.tz_convert("Asia/Kolkata")
    assert all(ts.hour != 8 for ts in open_times_ist)
    assert out.iloc[0]["bar_open_time"] == datetime(2026, 4, 6, 3, 45, tzinfo=UTC)
    assert out.iloc[1]["bar_open_time"] == datetime(2026, 4, 6, 9, 45, tzinfo=UTC)
    assert out.iloc[1]["bar_close_time"] == datetime(2026, 4, 6, 10, 0, tzinfo=UTC)
