"""Excel (.xlsx) & CSV (.csv) exporters for Single & Batch Backtest reports.

Single Responsibility (`AGENT-013`):
Generates formula-injection-safe spreadsheets (`sanitize_spreadsheet_cell`) and
UTF-8-BOM CSV files with formatted IST Entry/Exit dates and holding duration.
"""

from __future__ import annotations

import contextlib
import csv
import os
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal
from uuid import uuid4
from zoneinfo import ZoneInfo

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter

from backend.app.core.config import REPO_ROOT, settings
from backend.app.journal.excel_exporter import sanitize_spreadsheet_cell

IST = ZoneInfo("Asia/Kolkata")
_HEADER_FILL = PatternFill(start_color="111827", end_color="111827", fill_type="solid")
_HEADER_FONT = Font(bold=True, color="E5E7EB")
_INR_FORMAT = "₹#,##0.00"
_SAFE_SLUG_RE = re.compile(r"[^A-Za-z0-9_-]+")


def _safe_slug(raw: str) -> str:
    cleaned = _SAFE_SLUG_RE.sub("_", raw.strip()).strip("_")
    return cleaned or "report"


def _exports_dir() -> Path:
    out_dir = REPO_ROOT / settings.storage.data_dir / "exports"
    out_dir.mkdir(parents=True, exist_ok=True)
    return out_dir


def format_ist_datetime(iso_utc: str | None) -> str:
    """Format ISO-8601 UTC timestamp as human-readable IST string."""
    if not iso_utc:
        return ""
    try:
        dt = datetime.fromisoformat(str(iso_utc).replace("Z", "+00:00"))
    except ValueError:
        return str(iso_utc)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(IST).strftime("%d %b %Y, %H:%M IST")


def format_duration_human(entry_iso: str | None, exit_iso: str | None) -> str:
    """Compute concise human-readable holding duration (e.g. '44d 6h' or '14h 30m')."""
    if not entry_iso or not exit_iso:
        return ""
    try:
        e_dt = datetime.fromisoformat(str(entry_iso).replace("Z", "+00:00"))
        x_dt = datetime.fromisoformat(str(exit_iso).replace("Z", "+00:00"))
    except ValueError:
        return ""
    if e_dt.tzinfo is None:
        e_dt = e_dt.replace(tzinfo=UTC)
    if x_dt.tzinfo is None:
        x_dt = x_dt.replace(tzinfo=UTC)
    total_sec = max(0, int((x_dt - e_dt).total_seconds()))
    days, rem = divmod(total_sec, 86_400)
    hours, rem = divmod(rem, 3_600)
    mins = rem // 60
    if days > 0:
        return f"{days}d {hours}h"
    if hours > 0:
        return f"{hours}h {mins}m" if mins > 0 else f"{hours}h"
    return f"{mins}m"


def _style_header(ws: Any) -> None:
    ws.freeze_panes = "A2"
    for cell in ws[1]:
        cell.fill = _HEADER_FILL
        cell.font = _HEADER_FONT


def _autofit_columns(ws: Any) -> None:
    for col_idx, col_cells in enumerate(ws.columns, start=1):
        max_len = 10
        for cell in col_cells:
            val = "" if cell.value is None else str(cell.value)
            max_len = max(max_len, min(len(val) + 2, 48))
        ws.column_dimensions[get_column_letter(col_idx)].width = max_len


def _atomic_save_xlsx(wb: Workbook, out_path: Path) -> Path:
    tmp_path = out_path.with_suffix(".tmp.xlsx")
    try:
        wb.save(tmp_path)
        os.replace(tmp_path, out_path)
    except Exception:
        with contextlib.suppress(OSError):
            tmp_path.unlink(missing_ok=True)
        raise
    return out_path


def _atomic_write_csv(
    headers: list[str], rows: list[list[Any]], out_path: Path
) -> Path:
    tmp_path = out_path.with_suffix(".tmp.csv")
    try:
        with tmp_path.open("w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(headers)
            for row in rows:
                writer.writerow([sanitize_spreadsheet_cell(v) for v in row])
        os.replace(tmp_path, out_path)
    except Exception:
        with contextlib.suppress(OSError):
            tmp_path.unlink(missing_ok=True)
        raise
    return out_path


_TRADE_HEADERS: list[str] = [
    "Symbol Trade #",
    "Symbol",
    "Segment",
    "Direction",
    "Entry Date (IST)",
    "Lot 1 Exit Date (IST)",
    "Exit Date (IST)",
    "Duration",
    "Qty",
    "Lot 1 Qty",
    "Lot 2 Qty",
    "Entry Price",
    "Initial SL",
    "Lot 1 Target",
    "Lot 1 Exit",
    "Lot 2 / Final Exit",
    "Exit Reason",
    "Breakeven Trailed",
    "Rollover Count",
    "Rollover Charges",
    "Rollover Slippage",
    "Gross P&L",
    "Total Charges",
    "Net P&L",
    "Realized R",
    "Actual Risk (INR)",
    "Trade R",
    "Candle Pattern",
    "RSI Divergence",
    "RSI Div (1D)",
    "RSI Div (1H)",
    "Div Priority",
    "Div Suggestion",
]


def _trade_to_row(tr: dict[str, Any]) -> list[Any]:
    entry_iso = tr.get("entry_time_utc")
    l1_iso = tr.get("lot1_exit_time_utc")
    exit_iso = tr.get("exit_time_utc")
    return [
        tr.get("trade_id"),
        sanitize_spreadsheet_cell(str(tr.get("symbol") or "")),
        sanitize_spreadsheet_cell(str(tr.get("segment") or "")),
        sanitize_spreadsheet_cell(str(tr.get("direction") or "")),
        format_ist_datetime(entry_iso),
        format_ist_datetime(l1_iso),
        format_ist_datetime(exit_iso),
        format_duration_human(entry_iso, exit_iso),
        tr.get("total_qty"),
        tr.get("lot1_qty"),
        tr.get("lot2_qty"),
        tr.get("entry_price"),
        tr.get("initial_sl"),
        tr.get("lot1_target"),
        tr.get("lot1_exit_price"),
        tr.get("lot2_exit_price"),
        sanitize_spreadsheet_cell(str(tr.get("exit_reason") or "")),
        "YES" if tr.get("breakeven_trailed") else "NO",
        tr.get("rollover_count", 0) or 0,
        tr.get("rollover_charges", 0.0) or 0.0,
        tr.get("rollover_slippage", 0.0) or 0.0,
        tr.get("gross_pnl"),
        tr.get("total_charges"),
        tr.get("net_pnl"),
        tr.get("realized_r"),
        tr.get("actual_risk_rupees"),
        tr.get("trade_r"),
        sanitize_spreadsheet_cell(str(tr.get("candle_pattern") or "")),
        sanitize_spreadsheet_cell(str(tr.get("rsi_div_tag") or "NONE")),
        sanitize_spreadsheet_cell(str(tr.get("rsi_div_daily") or "NONE")),
        sanitize_spreadsheet_cell(str(tr.get("rsi_div_hourly") or "NONE")),
        int(tr.get("divergence_priority") or 0),
        sanitize_spreadsheet_cell(str(tr.get("divergence_suggestion") or "NEUTRAL")),
    ]


_OPTION_HEADERS: list[str] = [
    "Contract",
    "Expiry",
    "Strike",
    "Option Type",
    "Option Lots",
    "Lot Size",
    "Entry Prem",
    "Exit Prem",
    "Entry IV %",
    "Entry IVP",
    "Entry DTE",
    "Exit Pricing Source",
]


def _has_option_trades(trades: list[dict[str, Any]]) -> bool:
    return any(bool(tr.get("contract_name")) for tr in trades)


def _option_row_values(tr: dict[str, Any]) -> list[Any]:
    return [
        sanitize_spreadsheet_cell(str(tr.get("contract_name") or "")),
        sanitize_spreadsheet_cell(str(tr.get("expiry_date") or "")),
        tr.get("strike_price"),
        sanitize_spreadsheet_cell(str(tr.get("option_type") or "")),
        tr.get("option_lots"),
        tr.get("lot_size"),
        tr.get("entry_premium"),
        tr.get("exit_premium"),
        tr.get("entry_iv_pct"),
        tr.get("entry_ivp"),
        tr.get("entry_dte"),
        sanitize_spreadsheet_cell(str(tr.get("exit_pricing_source") or "")),
    ]


_CURRENCY_HEADER_NAMES: frozenset[str] = frozenset(
    {
        "Entry Price",
        "Initial SL",
        "Lot 1 Target",
        "Lot 1 Exit",
        "Lot 2 / Final Exit",
        "Rollover Charges",
        "Rollover Slippage",
        "Gross P&L",
        "Total Charges",
        "Net P&L",
        "Actual Risk (INR)",
        "Entry Prem",
        "Exit Prem",
    }
)
_BATCH_TRADE_HEADERS: list[str] = ["Batch #", *_TRADE_HEADERS]


def _populate_trades_sheet(
    ws: Any, trade_rows: list[list[Any]], *, headers: list[str] = _TRADE_HEADERS
) -> None:
    ws.append(headers)
    _style_header(ws)
    for row in trade_rows:
        ws.append(row)
    currency_cols = tuple(
        idx for idx, label in enumerate(headers, start=1) if label in _CURRENCY_HEADER_NAMES
    )
    for row_idx in range(2, len(trade_rows) + 2):
        for col_idx in currency_cols:
            cell = ws.cell(row=row_idx, column=col_idx)
            if isinstance(cell.value, int | float):
                cell.number_format = _INR_FORMAT
    _autofit_columns(ws)


def export_single_backtest(
    report: dict[str, Any],
    *,
    fmt: Literal["xlsx", "csv"],
    output_path: Path | None = None,
) -> Path:
    """Export single-symbol backtest report to .xlsx or UTF-8-BOM .csv."""
    overview = dict(report.get("overview") or {})
    sym = _safe_slug(str(overview.get("symbol") or "SYMBOL").upper())
    stamp = datetime.now(IST).strftime("%Y%m%d")
    ext = "xlsx" if fmt == "xlsx" else "csv"
    target = output_path or (
        _exports_dir() / f"quantpulse_backtest_{sym}_{stamp}_{uuid4().hex[:6]}.{ext}"
    )
    target.parent.mkdir(parents=True, exist_ok=True)

    trades = list(report.get("list_of_trades") or [])
    include_opts = _has_option_trades(trades)
    headers = [*_TRADE_HEADERS, *_OPTION_HEADERS] if include_opts else _TRADE_HEADERS
    trade_rows = [
        [*_trade_to_row(tr), *_option_row_values(tr)] if include_opts else _trade_to_row(tr)
        for tr in trades
    ]

    if fmt == "csv":
        return _atomic_write_csv(headers, trade_rows, target)

    wb = Workbook()
    # Sheet 1: Summary & 12-Metric Audit
    ws_sum = wb.active
    assert ws_sum is not None
    ws_sum.title = "Summary & 12-Metric Audit"
    ws_sum.append(["Metric", "All Trades", "Long Only", "Short Only"])
    _style_header(ws_sum)
    perf = dict(report.get("performance_summary") or {})
    all_m = dict(perf.get("all") or {})
    long_m = dict(perf.get("long") or {})
    short_m = dict(perf.get("short") or {})
    for key, label in [
        ("total_trades", "Total Trades"),
        ("win_rate_pct", "Win Rate (%)"),
        ("avg_gain", "Avg Gain (INR)"),
        ("avg_loss", "Avg Loss (INR)"),
        ("gain_to_loss_ratio", "Avg Gain / Avg Loss"),
        ("max_gain", "Max Single Gain"),
        ("max_loss", "Max Single Loss"),
        ("profit_factor", "Profit Factor"),
        ("mean_trade_pnl", "Mean Trade P&L"),
        ("median_trade_pnl", "Median Trade P&L"),
        ("sample_std_dev", "Sample Std Dev"),
        ("skewness", "Sample Skewness"),
        ("coeff_of_variation", "Coeff. of Variation"),
        ("cv_status", "CV Status"),
        ("expense_ratio_gross_pct", "Expense Ratio (%)"),
        ("gross_profit_total", "Gross Profit Total"),
        ("total_charges", "Total Charges"),
        ("net_profit", "Net Profit"),
    ]:
        ws_sum.append([label, all_m.get(key), long_m.get(key), short_m.get(key)])
    _autofit_columns(ws_sum)

    # Sheet 2: List of Trades
    ws_tr = wb.create_sheet("List of Trades")
    _populate_trades_sheet(ws_tr, trade_rows, headers=headers)

    # Sheet 3: Monte Carlo & Parameters
    ws_mc = wb.create_sheet("Monte Carlo & Parameters")
    ws_mc.append(["Parameter / Stat", "Value"])
    _style_header(ws_mc)
    ws_mc.append(["Symbol", sanitize_spreadsheet_cell(sym)])
    ws_mc.append(["Segment", sanitize_spreadsheet_cell(str(overview.get("segment") or ""))])
    ws_mc.append([
        "Style Profile",
        sanitize_spreadsheet_cell(str(overview.get("style_profile") or "")),
    ])
    ws_mc.append([
        "Data Hash (SHA-256)",
        sanitize_spreadsheet_cell(str(report.get("data_hash") or "")),
    ])
    ws_mc.append([
        "Engine Version",
        sanitize_spreadsheet_cell(str(report.get("engine_version") or "")),
    ])
    ws_mc.append([
        "Cost Schedule",
        sanitize_spreadsheet_cell(str(report.get("cost_schedule_version") or "")),
    ])
    for k, v in dict(report.get("monte_carlo") or {}).items():
        if isinstance(v, list):
            continue
        ws_mc.append([sanitize_spreadsheet_cell(k), sanitize_spreadsheet_cell(v)])
    for k, v in dict(report.get("properties") or {}).items():
        ws_mc.append([sanitize_spreadsheet_cell(f"prop.{k}"), sanitize_spreadsheet_cell(str(v))])
    _autofit_columns(ws_mc)

    return _atomic_save_xlsx(wb, target)


_BATCH_HEADERS: list[str] = [
    "Symbol",
    "Trades",
    "Signals",
    "Win Rate %",
    "Profit Factor",
    "Gross P&L",
    "Total Charges",
    "Net P&L",
    "Net P&L %",
    "Max DD %",
    "Expectancy R",
    "Avg R",
    "Skewness",
    "Rollovers",
    "Data Start",
    "Data End",
    "Status / Mode",
]


def _batch_row_values(r: dict[str, Any]) -> list[Any]:
    pf_raw = r.get("profit_factor")
    if (
        pf_raw is None
        and int(r.get("total_trades") or 0) > 0
        and float(r.get("win_rate_pct") or 0.0) > 0.0
    ):
        pf_display: Any = "inf (No Losses)"
    else:
        pf_display = pf_raw
    return [
        sanitize_spreadsheet_cell(str(r.get("symbol") or "")),
        r.get("total_trades", 0),
        r.get("signals_fired", ""),
        r.get("win_rate_pct", 0.0),
        pf_display,
        r.get("gross_pnl", ""),
        r.get("total_charges", ""),
        r.get("net_profit", 0.0),
        r.get("net_profit_pct", 0.0),
        r.get("max_drawdown_pct", 0.0),
        r.get("expectancy_r", 0.0),
        r.get("avg_r", r.get("expectancy_r", 0.0)),
        r.get("skewness"),
        r.get("rollover_count", 0),
        sanitize_spreadsheet_cell(str(r.get("data_start") or "")),
        sanitize_spreadsheet_cell(str(r.get("data_end") or "")),
        sanitize_spreadsheet_cell(str(r.get("data_mode") or "")),
    ]


def export_batch_backtest(
    batch_report: dict[str, Any],
    *,
    fmt: Literal["xlsx", "csv"],
    output_path: Path | None = None,
) -> Path:
    """Export F&O batch backtest report to .xlsx or UTF-8-BOM .csv."""
    stamp = datetime.now(IST).strftime("%Y%m%d")
    results = list(batch_report.get("results") or [])
    rows = [_batch_row_values(r) for r in results]
    combined_trades = list(batch_report.get("all_trades") or [])
    include_opts = _has_option_trades(combined_trades)
    b_trade_headers = (
        [*_BATCH_TRADE_HEADERS, *_OPTION_HEADERS] if include_opts else _BATCH_TRADE_HEADERS
    )
    trade_rows = [
        [idx, *_trade_to_row(tr), *_option_row_values(tr)]
        if include_opts
        else [idx, *_trade_to_row(tr)]
        for idx, tr in enumerate(combined_trades, start=1)
    ]
    open_mtm_trades = list(batch_report.get("open_mtm_trades") or [])
    open_mtm_rows = [
        [idx, *_trade_to_row(tr)] for idx, tr in enumerate(open_mtm_trades, start=1)
    ]

    if fmt == "csv":
        csv_kind = "trades" if trade_rows else "summary"
        target = output_path or (
            _exports_dir() / f"quantpulse_batch_fno_{csv_kind}_{stamp}_{uuid4().hex[:6]}.csv"
        )
        target.parent.mkdir(parents=True, exist_ok=True)
        if trade_rows:
            return _atomic_write_csv(b_trade_headers, trade_rows, target)
        return _atomic_write_csv(_BATCH_HEADERS, rows, target)

    target = output_path or (
        _exports_dir() / f"quantpulse_batch_fno_{stamp}_{uuid4().hex[:6]}.xlsx"
    )
    target.parent.mkdir(parents=True, exist_ok=True)

    wb = Workbook()
    ws_sum = wb.active
    assert ws_sum is not None
    ws_sum.title = "Batch Portfolio Summary"
    ws_sum.append(["Metric", "Value"])
    _style_header(ws_sum)
    ws_sum.append([
        "Strategy Key",
        sanitize_spreadsheet_cell(str(batch_report.get("strategy_key") or "")),
    ])
    ws_sum.append([
        "Style Profile",
        sanitize_spreadsheet_cell(str(batch_report.get("style_profile") or "")),
    ])
    ws_sum.append(["Symbols Tested", batch_report.get("symbols_tested", 0)])
    ws_sum.append(["Symbols Failed", batch_report.get("symbols_failed", 0)])
    ws_sum.append(["Total Trades", batch_report.get("total_trades", 0)])
    ws_sum.append([
        "Cost Schedule Applied",
        sanitize_spreadsheet_cell(str(batch_report.get("cost_schedule_applied") or "")),
    ])
    for dk, dv in dict(batch_report.get("diagnostics") or {}).items():
        ws_sum.append([f"diagnostic.{dk}", dv])
    _autofit_columns(ws_sum)

    ws_sym = wb.create_sheet("Per-Symbol Breakdown")
    ws_sym.append(_BATCH_HEADERS)
    _style_header(ws_sym)
    for row in rows:
        ws_sym.append(row)
    for row_idx in range(2, len(rows) + 2):
        for col_idx in (6, 7, 8):
            cell = ws_sym.cell(row=row_idx, column=col_idx)
            if isinstance(cell.value, int | float):
                cell.number_format = _INR_FORMAT
    _autofit_columns(ws_sym)

    ws_all = wb.create_sheet("All Trades Combined")
    _populate_trades_sheet(ws_all, trade_rows, headers=b_trade_headers)

    if open_mtm_rows:
        ws_mtm = wb.create_sheet("Open Positions (MTM)")
        _populate_trades_sheet(ws_mtm, open_mtm_rows, headers=_BATCH_TRADE_HEADERS)

    return _atomic_save_xlsx(wb, target)
