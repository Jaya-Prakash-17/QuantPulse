"""Zero-lookahead historical Bar Replay slicer for MTF chart payloads.

Single Responsibility (`AGENT-013`):
Pure, deterministic truncation & partial-period ``1W`` / ``1M`` aggregation from
``1D`` candles so mid-week / mid-month ``as_of`` replays NEVER leak future OHLC.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import pandas as pd

IST = ZoneInfo("Asia/Kolkata")


def parse_as_of_utc(raw: str) -> tuple[date, pd.Timestamp, bool]:
    """Parse ISO date or datetime into ``(ist_date, cutoff_utc, is_date_only)``.

    - Date-only strings map to end-of-day IST (``23:59:59+05:30``) so all bars on that
      IST trading session are included and subsequent sessions are strictly excluded.
    - Naive timestamps are interpreted as IST (``Asia/Kolkata``) and converted to UTC.
    """
    text = str(raw).strip()
    if not text:
        raise ValueError("as_of parameter cannot be empty.")

    # Pure YYYY-MM-DD date string
    if len(text) == 10 and text[4] == "-" and text[7] == "-":
        d_val = date.fromisoformat(text)
        dt_ist = datetime.combine(d_val, time(23, 59, 59), tzinfo=IST)
        return d_val, pd.Timestamp(dt_ist.astimezone(UTC)), True

    normalized = text[:-1] + "+00:00" if text.endswith("Z") else text
    dt_parsed = datetime.fromisoformat(normalized)
    if dt_parsed.tzinfo is None:
        dt_ist = dt_parsed.replace(tzinfo=IST)
    else:
        dt_ist = dt_parsed.astimezone(IST)
    return dt_ist.date(), pd.Timestamp(dt_ist.astimezone(UTC)), False


def _aggregate_partial_htf_row(sub_1d: pd.DataFrame) -> pd.DataFrame:
    """Aggregate partial-period closed ``1D`` rows into a single in-progress HTF bar."""
    ordered = sub_1d.sort_values("bar_open_time")
    vol_vals = (
        pd.to_numeric(ordered["volume"], errors="coerce")
        if "volume" in ordered.columns
        else pd.Series(dtype=float)
    )
    vol_out: int | pd.NA = (
        int(vol_vals.sum()) if (not vol_vals.empty and vol_vals.notna().any()) else pd.NA
    )
    oi_out: int | pd.NA = pd.NA
    if "oi" in ordered.columns:
        oi_last = pd.to_numeric(ordered["oi"].iloc[-1:], errors="coerce").iloc[0]
        if pd.notna(oi_last):
            oi_out = int(oi_last)

    row = {
        "bar_open_time": pd.Timestamp(ordered["bar_open_time"].min()).tz_convert("UTC")
        if pd.Timestamp(ordered["bar_open_time"].min()).tzinfo
        else pd.Timestamp(ordered["bar_open_time"].min(), tz="UTC"),
        "bar_close_time": pd.Timestamp(ordered["bar_close_time"].max()).tz_convert("UTC")
        if pd.Timestamp(ordered["bar_close_time"].max()).tzinfo
        else pd.Timestamp(ordered["bar_close_time"].max(), tz="UTC"),
        "open": float(ordered["open"].iloc[0]),
        "high": float(ordered["high"].max()),
        "low": float(ordered["low"].min()),
        "close": float(ordered["close"].iloc[-1]),
        "volume": vol_out,
        "oi": oi_out,
        "is_closed": False,
        "source": "REPLAY_PARTIAL_AGG",
    }
    return pd.DataFrame([row])


def slice_candles_as_of(
    df: pd.DataFrame,
    *,
    interval: str,
    as_of_raw: str,
    daily_df: pd.DataFrame | None = None,
) -> tuple[pd.DataFrame, date, pd.Timestamp, bool]:
    """Return ``(sliced_df, cutoff_ist_date, cutoff_utc, has_partial_htf)`` with zero look-ahead."""
    cutoff_date, cutoff_utc, _ = parse_as_of_utc(as_of_raw)
    if df.empty and (daily_df is None or daily_df.empty):
        return df.copy(), cutoff_date, cutoff_utc, False

    if interval in ("1W", "1M"):
        if interval == "1W":
            period_start = cutoff_date - timedelta(days=cutoff_date.weekday())
        else:
            period_start = cutoff_date.replace(day=1)

        completed = pd.DataFrame(columns=df.columns)
        if not df.empty:
            open_ist_dates = (
                pd.to_datetime(df["bar_open_time"], utc=True).dt.tz_convert(IST).dt.date
            )
            # Strict rule: keep ONLY periods that started strictly before the active period.
            # Active period is always reconstructed strictly from 1D rows <= cutoff_date so
            # mid-week / mid-month replays NEVER leak future OHLC even if HTF parquet is full.
            completed = df.loc[open_ist_dates < period_start].copy()

        partial_df = pd.DataFrame()
        if daily_df is not None and not daily_df.empty:
            d_open_dates = (
                pd.to_datetime(daily_df["bar_open_time"], utc=True).dt.tz_convert(IST).dt.date
            )
            mask = (d_open_dates >= period_start) & (d_open_dates <= cutoff_date)
            sub_1d = daily_df.loc[mask]
            if not sub_1d.empty:
                partial_df = _aggregate_partial_htf_row(sub_1d)

        if not partial_df.empty:
            for col in completed.columns:
                if col not in partial_df.columns:
                    partial_df[col] = pd.NA
            aligned_partial = (
                partial_df[completed.columns] if not completed.empty else partial_df
            )
            out = (
                pd.concat([completed, aligned_partial], ignore_index=True)
                if not completed.empty
                else partial_df.reset_index(drop=True)
            )
            return (
                out.sort_values("bar_open_time").reset_index(drop=True),
                cutoff_date,
                cutoff_utc,
                True,
            )

        return (
            completed.sort_values("bar_open_time").reset_index(drop=True),
            cutoff_date,
            cutoff_utc,
            False,
        )

    if interval == "1D":
        if df.empty:
            return df.copy(), cutoff_date, cutoff_utc, False
        open_ist_dates = (
            pd.to_datetime(df["bar_open_time"], utc=True).dt.tz_convert(IST).dt.date
        )
        sliced = df.loc[open_ist_dates <= cutoff_date].copy()
        return (
            sliced.sort_values("bar_open_time").reset_index(drop=True),
            cutoff_date,
            cutoff_utc,
            False,
        )

    # Intraday (1m, 3m, 5m, 15m, 30m, 1H): strictly bar_close_time <= cutoff_utc
    if df.empty:
        return df.copy(), cutoff_date, cutoff_utc, False
    close_col = "bar_close_time" if "bar_close_time" in df.columns else "bar_open_time"
    close_utc = pd.to_datetime(df[close_col], utc=True)
    sliced = df.loc[close_utc <= cutoff_utc].copy()
    return (
        sliced.sort_values("bar_open_time").reset_index(drop=True),
        cutoff_date,
        cutoff_utc,
        False,
    )
