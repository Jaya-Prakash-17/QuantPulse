"""IST market-clock & trade-trigger formation date utilities (`AGENT-012`, §2.2).

Single Responsibility (`AGENT-013`):
Converts internal UTC timestamps strictly to ``Asia/Kolkata`` (`IST`) at API/display
boundaries and computes the next weekday market-open planning window so traders can
prepare orders ahead of the next trading session.
"""

from __future__ import annotations

import calendar
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")
_NSE_EOD_THRESHOLD = time(15, 15)
_EOD_INTERVALS = frozenset({"1D", "1W", "1M"})


def _ensure_utc(value: Any) -> datetime | None:
    if value is None:
        return None
    dt: datetime
    if hasattr(value, "to_pydatetime"):
        try:
            raw_dt = value.to_pydatetime()
        except ValueError:
            return None
        if not isinstance(raw_dt, datetime):
            return None
        dt = raw_dt
    elif isinstance(value, datetime):
        dt = value
    else:
        raw = str(value).strip()
        if not raw or raw in {"NaT", "nan", "None"}:
            return None
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def next_nse_weekday(d: date) -> date:
    """Return next Monday-Friday calendar date strictly after ``d``."""
    nxt = d + timedelta(days=1)
    while nxt.weekday() >= 5:
        nxt += timedelta(days=1)
    return nxt


def compute_nse_bar_close_time(
    open_dt_utc: datetime,
    interval: str,
    duration_mins: int,
) -> datetime:
    """Compute NSE session-clamped bar close time in UTC (AUDIT3-01)."""
    aware_utc = (
        open_dt_utc.replace(tzinfo=UTC)
        if open_dt_utc.tzinfo is None
        else open_dt_utc.astimezone(UTC)
    )
    open_ist = aware_utc.astimezone(IST)
    session_close_ist = open_ist.replace(hour=15, minute=30, second=0, microsecond=0)

    if interval == "1D":
        return session_close_ist.astimezone(UTC)
    if interval == "1W":
        days_to_fri = max(0, 4 - open_ist.weekday())
        fri_date = open_ist.date() + timedelta(days=days_to_fri)
        return datetime.combine(fri_date, time(15, 30), tzinfo=IST).astimezone(UTC)
    if interval == "1M":
        last_day = calendar.monthrange(open_ist.year, open_ist.month)[1]
        last_weekday = date(open_ist.year, open_ist.month, last_day)
        while last_weekday.weekday() >= 5:
            last_weekday -= timedelta(days=1)
        return datetime.combine(last_weekday, time(15, 30), tzinfo=IST).astimezone(UTC)

    naive_close_ist = open_ist + timedelta(minutes=duration_mins)
    if open_ist.time() < time(15, 30):
        close_ist = min(naive_close_ist, session_close_ist)
    else:
        close_ist = naive_close_ist
    return close_ist.astimezone(UTC)


def build_trigger_date_meta(
    bar_close_time: datetime | str | Any,
    *,
    interval: str | None = None,
) -> dict[str, str | None]:
    """Compute canonical IST Trade Trigger Date & Next-Session Entry plan fields."""
    dt_utc = _ensure_utc(bar_close_time)
    if dt_utc is None:
        return {
            "trigger_date_ist": None,
            "trigger_time_ist": None,
            "next_session_date_ist": None,
            "entry_window_label": None,
        }

    dt_ist = dt_utc.astimezone(IST)
    trig_date = dt_ist.date()
    trig_time = f"{dt_ist.strftime('%H:%M')} IST"

    # EOD bars (1D/1W/1M) or late-session closes (>=15:15 IST) plan entry for next NSE open
    is_eod_close = (interval in _EOD_INTERVALS) or (dt_ist.time() >= _NSE_EOD_THRESHOLD)
    if is_eod_close:
        next_d = next_nse_weekday(trig_date)
        entry_label = f"Next Open: {next_d.strftime('%d %b %Y')} (09:15 IST)"
    else:
        next_d = next_nse_weekday(trig_date)
        entry_label = (
            f"From Next Bar / {next_d.strftime('%d %b')} Open (09:15 IST)"
        )

    return {
        "trigger_date_ist": trig_date.isoformat(),
        "trigger_time_ist": trig_time,
        "next_session_date_ist": next_d.isoformat(),
        "entry_window_label": entry_label,
    }
