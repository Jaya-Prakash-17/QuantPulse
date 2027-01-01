"""Zero-lookahead unit & API tests for MTF Bar Replay (`as_of`) on charts."""

from __future__ import annotations

from datetime import UTC, date, datetime
from unittest.mock import MagicMock, patch

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from backend.app.main import create_app
from backend.app.routers.screener import _load_chart_payload_sync
from backend.app.storage.csv_importer import resample_1d_to_htf
from backend.app.storage.replay_slicer import parse_as_of_utc, slice_candles_as_of


def _make_daily_df(days: list[tuple[str, float, float, float, float, int]]) -> pd.DataFrame:
    rows = []
    for d_iso, o, h, lo, c, v in days:
        d_obj = date.fromisoformat(d_iso)
        # 09:15 IST = 03:45 UTC, 15:30 IST = 10:00 UTC
        op = pd.Timestamp(datetime(d_obj.year, d_obj.month, d_obj.day, 3, 45, tzinfo=UTC))
        cl = pd.Timestamp(datetime(d_obj.year, d_obj.month, d_obj.day, 10, 0, tzinfo=UTC))
        rows.append(
            {
                "bar_open_time": op,
                "bar_close_time": cl,
                "open": float(o),
                "high": float(h),
                "low": float(lo),
                "close": float(c),
                "volume": int(v),
                "oi": pd.NA,
                "is_closed": True,
                "source": "NSE_BHAVCOPY",
            }
        )
    return pd.DataFrame(rows)


def _make_hourly_df() -> pd.DataFrame:
    rows = []
    for day_i in (10, 11, 12, 13):
        for hr_utc, close_px in ((3, 100.0 + day_i), (6, 101.0 + day_i), (9, 102.0 + day_i)):
            op = pd.Timestamp(datetime(2024, 6, day_i, hr_utc, 45, tzinfo=UTC))
            cl = pd.Timestamp(datetime(2024, 6, day_i, hr_utc + 1, 0, tzinfo=UTC))
            rows.append(
                {
                    "bar_open_time": op,
                    "bar_close_time": cl,
                    "open": close_px - 0.5,
                    "high": close_px + 1.0,
                    "low": close_px - 1.0,
                    "close": close_px,
                    "volume": 1000,
                    "oi": pd.NA,
                    "is_closed": True,
                    "source": "NSE_HIST",
                }
            )
    return pd.DataFrame(rows)


def test_parse_as_of_date_and_datetime() -> None:
    d_only, ts_utc, is_date = parse_as_of_utc("2024-06-12")
    assert d_only == date(2024, 6, 12)
    assert is_date is True
    assert ts_utc == pd.Timestamp("2024-06-12T18:29:59+00:00")

    d_dt, ts_dt, is_date2 = parse_as_of_utc("2024-06-12T15:30:00")
    assert d_dt == date(2024, 6, 12)
    assert is_date2 is False
    assert ts_dt == pd.Timestamp("2024-06-12T10:00:00+00:00")

    with pytest.raises(ValueError):
        parse_as_of_utc("not-a-date")


def test_midweek_1w_replay_zero_future_leakage() -> None:
    # Full two weeks: Mon 2024-06-03..Fri 07, Mon 2024-06-10..Fri 14 (huge Thu/Fri spike!)
    all_days = [
        ("2024-06-03", 100, 105, 99, 104, 100),
        ("2024-06-04", 104, 106, 102, 105, 110),
        ("2024-06-05", 105, 107, 103, 106, 120),
        ("2024-06-06", 106, 108, 104, 107, 130),
        ("2024-06-07", 107, 109, 105, 108, 140),
        # Active week: Mon-Wed normal, Thu-Fri HUGE future spike that MUST NOT leak!
        ("2024-06-10", 110, 112, 109, 111, 200),
        ("2024-06-11", 111, 114, 110, 113, 250),
        ("2024-06-12", 113, 116, 112, 115, 300),  # Wednesday cutoff
        ("2024-06-13", 115, 999, 50, 950, 9999),  # Future Thu
        ("2024-06-14", 950, 1000, 900, 990, 9999),  # Future Fri
    ]
    d_full = _make_daily_df(all_days)
    d_trunc = _make_daily_df(all_days[:8])  # strictly <= Wed 2024-06-12
    w_full = resample_1d_to_htf(d_full, "1W")
    w_trunc = resample_1d_to_htf(d_trunc, "1W")

    sliced_with_future, _, _, has_partial_f = slice_candles_as_of(
        w_full, interval="1W", as_of_raw="2024-06-12", daily_df=d_full
    )
    sliced_no_future, _, _, has_partial_t = slice_candles_as_of(
        w_trunc, interval="1W", as_of_raw="2024-06-12", daily_df=d_trunc
    )
    assert has_partial_f is True
    assert has_partial_t is True
    assert len(sliced_with_future) == 2
    assert len(sliced_no_future) == 2

    last = sliced_with_future.iloc[-1]
    assert last["open"] == 110.0
    assert last["high"] == 116.0  # NEVER 999 or 1000!
    assert last["low"] == 109.0   # NEVER 50!
    assert last["close"] == 115.0  # NEVER 950 or 990!
    assert int(last["volume"]) == 750
    assert bool(last["is_closed"]) is False

    # Identical OHLCV whether future Thu/Fri rows exist in Parquet or not
    for col in ("open", "high", "low", "close", "volume"):
        assert sliced_with_future[col].tolist() == sliced_no_future[col].tolist()


def test_midmonth_1m_replay_payload_and_indicators_identical_without_future() -> None:
    days = []
    # 2024-05 (prior completed month)
    for d in (2, 3, 6, 7, 8, 9, 10, 13, 14, 15, 20, 24, 28, 30, 31):
        px = 200.0 + d
        days.append((f"2024-05-{d:02d}", px, px + 3, px - 2, px + 1, 500))
    # 2024-06 up to 12th
    for d in (3, 4, 5, 6, 7, 10, 11, 12):
        px = 240.0 + d
        days.append((f"2024-06-{d:02d}", px, px + 2, px - 1, px + 1, 1000))
    # Future tail of June 2024 with massive distortion
    days_future = [
        *days,
        ("2024-06-20", 260.0, 2500.0, 10.0, 2400.0, 999999),
        ("2024-06-28", 2400.0, 2600.0, 2000.0, 2550.0, 999999),
    ]
    d_full = _make_daily_df(days_future)
    d_trunc = _make_daily_df(days)
    m_full = resample_1d_to_htf(d_full, "1M")
    m_trunc = resample_1d_to_htf(d_trunc, "1M")

    runtime = MagicMock()
    runtime.aggregator.get_forming_bar.return_value = MagicMock(
        bar_open_time=pd.Timestamp("2027-01-01T03:45:00+00:00"),
        bar_close_time=pd.Timestamp("2027-01-01T10:00:00+00:00"),
        open=9999.0,
        high=9999.0,
        low=9999.0,
        close=9999.0,
        volume=None,
        oi=None,
    )

    def _fake_read_full(
        ex: str, seg: str, iv: str, sym: str, tail_rows: int | None = None
    ) -> pd.DataFrame:
        return m_full if iv == "1M" else d_full

    def _fake_read_trunc(
        ex: str, seg: str, iv: str, sym: str, tail_rows: int | None = None
    ) -> pd.DataFrame:
        return m_trunc if iv == "1M" else d_trunc

    with patch("backend.app.routers.screener.read_candles", side_effect=_fake_read_full):
        p_full = _load_chart_payload_sync(
            exchange="NSE",
            segment="CASH",
            interval="1M",
            symbol="TEST",
            runtime=runtime,
            limit=50,
            as_of="2024-06-12",
        )
    with patch("backend.app.routers.screener.read_candles", side_effect=_fake_read_trunc):
        p_trunc = _load_chart_payload_sync(
            exchange="NSE",
            segment="CASH",
            interval="1M",
            symbol="TEST",
            runtime=runtime,
            limit=50,
            as_of="2024-06-12",
        )

    assert p_full["replay_active"] is True
    assert p_full["latest_bar_state"] == "PROVISIONAL"
    assert len(p_full["candles"]) == 2
    assert p_full["candles"][-1]["open"] == 243.0
    assert p_full["candles"][-1]["high"] == 254.0
    assert p_full["candles"][-1]["low"] == 242.0
    assert p_full["candles"][-1]["close"] == 253.0
    assert p_full["candles"][-1]["volume"] == 8000
    assert p_full["candles"] == p_trunc["candles"]
    assert p_full["rsi_divergences"] == p_trunc["rsi_divergences"]
    assert p_full["candle_markers"] == p_trunc["candle_markers"]
    # Live forming bar MUST NOT be injected during replay
    runtime.aggregator.get_forming_bar.assert_not_called()


def test_1h_replay_truncates_strictly_by_close_time() -> None:
    df_1h = _make_hourly_df()
    # Cutoff 2024-06-11 13:00 IST = 07:30 UTC -> keeps 10th (3) + 11th 04:45 & 07:00 UTC (2) = 5
    sliced, _, _, _ = slice_candles_as_of(df_1h, interval="1H", as_of_raw="2024-06-11T13:00:00")
    assert len(sliced) == 5
    max_close = pd.to_datetime(sliced["bar_close_time"], utc=True).max()
    assert max_close <= pd.Timestamp("2024-06-11T07:30:00+00:00")


def test_intraday_as_of_never_leaks_afternoon_eod_on_1d_1w_1m() -> None:
    # Mon-Tue normal; Wed 2024-06-12 EOD has huge afternoon distortion (999/50/950)
    daily_days = [
        ("2024-05-31", 100.0, 104.0, 99.0, 103.0, 1000),
        ("2024-06-10", 105.0, 108.0, 104.0, 107.0, 1200),
        ("2024-06-11", 107.0, 110.0, 106.0, 109.0, 1300),
        ("2024-06-12", 109.0, 999.0, 50.0, 950.0, 99999),  # EOD includes afternoon spike!
    ]
    d_full = _make_daily_df(daily_days)
    w_full = resample_1d_to_htf(d_full, "1W")
    m_full = resample_1d_to_htf(d_full, "1M")

    # Intraday 1H bars for 2024-06-12: morning bar closes 10:15 IST (04:45 UTC),
    # afternoon bar closes 14:15 IST (08:45 UTC) with the huge spike
    intra_rows = [
        {
            "bar_open_time": pd.Timestamp("2024-06-12T03:45:00+00:00"),  # 09:15 IST
            "bar_close_time": pd.Timestamp("2024-06-12T04:45:00+00:00"),  # 10:15 IST
            "open": 109.0,
            "high": 111.5,
            "low": 108.5,
            "close": 111.0,
            "volume": 400,
            "oi": pd.NA,
            "is_closed": True,
            "source": "NSE_HIST",
        },
        {
            "bar_open_time": pd.Timestamp("2024-06-12T07:45:00+00:00"),  # 13:15 IST
            "bar_close_time": pd.Timestamp("2024-06-12T08:45:00+00:00"),  # 14:15 IST
            "open": 111.0,
            "high": 999.0,
            "low": 50.0,
            "close": 950.0,
            "volume": 99599,
            "oi": pd.NA,
            "is_closed": True,
            "source": "NSE_HIST",
        },
    ]
    intra_df = pd.DataFrame(intra_rows)
    cutoff_mid = "2024-06-12T10:30:00+05:30"

    # 1D mid-session uses morning intraday bar only — zero afternoon leakage
    s_1d, _, _, partial_1d = slice_candles_as_of(
        d_full, interval="1D", as_of_raw=cutoff_mid, intraday_df=intra_df
    )
    assert partial_1d is True
    assert len(s_1d) == 4
    assert s_1d.iloc[-1]["high"] == 111.5
    assert s_1d.iloc[-1]["low"] == 108.5
    assert s_1d.iloc[-1]["close"] == 111.0
    assert int(s_1d.iloc[-1]["volume"]) == 400
    assert bool(s_1d.iloc[-1]["is_closed"]) is False

    # 1D mid-session with NO intraday bars drops 2024-06-12 completely (never leaks EOD)
    s_1d_no_intra, _, _, partial_1d_none = slice_candles_as_of(
        d_full, interval="1D", as_of_raw=cutoff_mid, intraday_df=None
    )
    assert partial_1d_none is False
    assert len(s_1d_no_intra) == 3
    assert s_1d_no_intra.iloc[-1]["close"] == 109.0

    # 1W mid-session combines Mon-Tue 1D + Wed morning 1H only
    s_1w, _, _, partial_1w = slice_candles_as_of(
        w_full, interval="1W", as_of_raw=cutoff_mid, daily_df=d_full, intraday_df=intra_df
    )
    assert partial_1w is True
    assert len(s_1w) == 2
    assert s_1w.iloc[-1]["open"] == 105.0
    assert s_1w.iloc[-1]["high"] == 111.5
    assert s_1w.iloc[-1]["low"] == 104.0
    assert s_1w.iloc[-1]["close"] == 111.0
    assert int(s_1w.iloc[-1]["volume"]) == 2900

    # 1M mid-session combines Mon-Tue 1D + Wed morning 1H only
    s_1m, _, _, partial_1m = slice_candles_as_of(
        m_full, interval="1M", as_of_raw=cutoff_mid, daily_df=d_full, intraday_df=intra_df
    )
    assert partial_1m is True
    assert len(s_1m) == 2
    assert s_1m.iloc[-1]["high"] == 111.5
    assert s_1m.iloc[-1]["low"] == 104.0
    assert s_1m.iloc[-1]["close"] == 111.0

    # End-to-end router helper check on 1D & 1W mid-session
    runtime = MagicMock()

    def _fake_read(
        ex: str, seg: str, iv: str, sym: str, tail_rows: int | None = None
    ) -> pd.DataFrame:
        if iv == "1W":
            return w_full
        if iv == "1D":
            return d_full
        if iv == "1H":
            return intra_df
        return pd.DataFrame()

    with patch("backend.app.routers.screener.read_candles", side_effect=_fake_read):
        p_1d = _load_chart_payload_sync(
            exchange="NSE",
            segment="CASH",
            interval="1D",
            symbol="TEST",
            runtime=runtime,
            limit=50,
            as_of=cutoff_mid,
        )
        p_1w = _load_chart_payload_sync(
            exchange="NSE",
            segment="CASH",
            interval="1W",
            symbol="TEST",
            runtime=runtime,
            limit=50,
            as_of=cutoff_mid,
        )
    assert p_1d["latest_bar_state"] == "PROVISIONAL"
    assert p_1d["candles"][-1]["close"] == 111.0
    assert p_1d["candles"][-1]["high"] == 111.5
    assert p_1w["latest_bar_state"] == "PROVISIONAL"
    assert p_1w["candles"][-1]["close"] == 111.0
    assert p_1w["candles"][-1]["high"] == 111.5


def test_chart_endpoint_rejects_invalid_as_of_with_422() -> None:
    app = create_app(
        enable_lockfile=False,
        auto_connect_broker=False,
        reconcile_paper_on_startup=False,
    )
    client = TestClient(app)
    resp = client.get(
        "/api/v1/charts/NSE/FNO/1D/RELIANCE?as_of=not-a-valid-date",
        headers={"Host": "127.0.0.1:8000"},
    )
    assert resp.status_code == 422
