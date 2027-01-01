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


def is_mid_session_as_of(raw: str) -> bool:
    """Return True when ``as_of`` specifies an intraday IST timestamp before 15:30 IST."""
    _, cutoff_utc, is_date_only = parse_as_of_utc(raw)
    if is_date_only:
        return False
    return bool(cutoff_utc.tz_convert(IST).time() < time(15, 30))


def _aggregate_partial_htf_row(sub_df: pd.DataFrame) -> pd.DataFrame:
    """Aggregate partial-period closed rows into a single in-progress bar."""
    ordered = sub_df.sort_values("bar_open_time")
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

    min_open = pd.Timestamp(ordered["bar_open_time"].min())
    max_close = pd.Timestamp(ordered["bar_close_time"].max())
    row = {
        "bar_open_time": (
            min_open.tz_convert("UTC") if min_open.tzinfo else min_open.tz_localize("UTC")
        ),
        "bar_close_time": (
            max_close.tz_convert("UTC") if max_close.tzinfo else max_close.tz_localize("UTC")
        ),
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


def _build_intraday_partial_day_row(
    intraday_df: pd.DataFrame | None,
    *,
    cutoff_date: date,
    cutoff_utc: pd.Timestamp,
) -> pd.DataFrame:
    """Aggregate causal intraday bars on ``cutoff_date`` with ``bar_close_time <= cutoff_utc``."""
    if intraday_df is None or intraday_df.empty:
        return pd.DataFrame()
    open_ist_dates = (
        pd.to_datetime(intraday_df["bar_open_time"], utc=True).dt.tz_convert(IST).dt.date
    )
    close_col = "bar_close_time" if "bar_close_time" in intraday_df.columns else "bar_open_time"
    close_utc = pd.to_datetime(intraday_df[close_col], utc=True)
    sub_intra = intraday_df.loc[(open_ist_dates == cutoff_date) & (close_utc <= cutoff_utc)]
    if sub_intra.empty:
        return pd.DataFrame()
    return _aggregate_partial_htf_row(sub_intra)


def _concat_aligned(base_df: pd.DataFrame, partial_df: pd.DataFrame) -> pd.DataFrame:
    """Concatenate a single partial aggregate row onto ``base_df`` preserving column schema."""
    if partial_df.empty:
        return base_df.sort_values("bar_open_time").reset_index(drop=True)
    if base_df.empty:
        return partial_df.sort_values("bar_open_time").reset_index(drop=True)
    aligned = partial_df.copy()
    for col in base_df.columns:
        if col not in aligned.columns:
            aligned[col] = pd.NA
    aligned = aligned[base_df.columns]
    return (
        pd.concat([base_df, aligned], ignore_index=True)
        .sort_values("bar_open_time")
        .reset_index(drop=True)
    )


def slice_candles_as_of(
    df: pd.DataFrame,
    *,
    interval: str,
    as_of_raw: str,
    daily_df: pd.DataFrame | None = None,
    intraday_df: pd.DataFrame | None = None,
) -> tuple[pd.DataFrame, date, pd.Timestamp, bool]:
    """Return ``(sliced_df, cutoff_ist_date, cutoff_utc, has_partial_htf)`` with zero look-ahead.

    When ``as_of_raw`` carries an intraday IST time before ``15:30``:
    - ``1D`` drops the developing EOD bar for ``cutoff_date`` and optionally appends a causal
      partial bar aggregated solely from ``intraday_df`` rows with ``bar_close_time <= cutoff_utc``.
    - ``1W`` / ``1M`` reconstruct the active period strictly from prior ``daily_df`` bars
      (``< cutoff_date``) plus that causal partial ``cutoff_date`` intraday aggregate — never
      leaking afternoon ``15:30`` EOD close/high/low.
    """
    cutoff_date, cutoff_utc, is_date_only = parse_as_of_utc(as_of_raw)
    mid_session = (not is_date_only) and (cutoff_utc.tz_convert(IST).time() < time(15, 30))

    if (
        df.empty
        and (daily_df is None or daily_df.empty)
        and (intraday_df is None or intraday_df.empty)
    ):
        return df.copy(), cutoff_date, cutoff_utc, False

    partial_day_df = (
        _build_intraday_partial_day_row(
            intraday_df,
            cutoff_date=cutoff_date,
            cutoff_utc=cutoff_utc,
        )
        if mid_session and interval in ("1D", "1W", "1M")
        else pd.DataFrame()
    )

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
            # Active period is always reconstructed strictly from closed prior 1D rows (plus
            # causal intraday partial bar on mid-session cutoffs) so HTF never leaks future OHLC.
            completed = df.loc[open_ist_dates < period_start].copy()

        sub_1d = pd.DataFrame()
        if daily_df is not None and not daily_df.empty:
            d_open_dates = (
                pd.to_datetime(daily_df["bar_open_time"], utc=True).dt.tz_convert(IST).dt.date
            )
            if mid_session:
                mask = (d_open_dates >= period_start) & (d_open_dates < cutoff_date)
            else:
                mask = (d_open_dates >= period_start) & (d_open_dates <= cutoff_date)
            sub_1d = daily_df.loc[mask].copy()

        if not partial_day_df.empty:
            sub_1d = _concat_aligned(sub_1d, partial_day_df)

        partial_df = _aggregate_partial_htf_row(sub_1d) if not sub_1d.empty else pd.DataFrame()
        out = _concat_aligned(completed, partial_df)
        return out, cutoff_date, cutoff_utc, not partial_df.empty

    if interval == "1D":
        if df.empty and partial_day_df.empty:
            return df.copy(), cutoff_date, cutoff_utc, False
        if not df.empty:
            open_ist_dates = (
                pd.to_datetime(df["bar_open_time"], utc=True).dt.tz_convert(IST).dt.date
            )
            mask = open_ist_dates < cutoff_date if mid_session else open_ist_dates <= cutoff_date
            prior_1d = df.loc[mask].copy()
        else:
            prior_1d = pd.DataFrame()
        out = _concat_aligned(prior_1d, partial_day_df)
        return out, cutoff_date, cutoff_utc, not partial_day_df.empty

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
