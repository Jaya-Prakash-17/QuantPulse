"""Formula-injection-safe 4-sheet Excel journal exporter & Groww CSV importer.

Implements PAPER-005 & SEC-006:
- All string cells starting with '=', '+', '-', '@', '\\t', or '\\r' are
  prefixed with a single quote ("'") unless explicitly generated as a trusted
  12_Metric_Audit formula cell.
- Exports 4 sheets: Trade_Log, 12_Metric_Audit, Risk_Circuit_Tracker, Monthly_Heatmap.
- Atomic .tmp.xlsx -> os.replace() writes.
- Groww Console P&L CSV import enforces <= 25 MB cap and plain-text parsing.
"""

from __future__ import annotations

import contextlib
import csv
import io
import os
from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill

from backend.app.backtest.metrics import TradeRecordForAudit, compute_12_metric_audit
from backend.app.core.config import REPO_ROOT, settings
from backend.app.models.tables import PaperTrade, RiskAuditLog, RiskState

IST = ZoneInfo("Asia/Kolkata")
MAX_CSV_IMPORT_BYTES = 25 * 1024 * 1024  # SEC-006: <= 25 MB cap
_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def sanitize_spreadsheet_cell(value: Any) -> Any:
    """Prefix leading '= + - @ \\t \\r' strings with single quote (SEC-006)."""
    if not isinstance(value, str):
        return value
    if not value:
        return value
    stripped_lead = value.lstrip(" ")
    if value[0] in _FORMULA_PREFIXES or (
        stripped_lead and stripped_lead[0] in _FORMULA_PREFIXES
    ):
        return f"'{value}"
    return value


def _to_ist_iso(dt: datetime | None) -> str:
    if dt is None:
        return ""
    aware = dt if dt.tzinfo is not None else dt.replace(tzinfo=UTC)
    return aware.astimezone(IST).strftime("%Y-%m-%d %H:%M:%S")


def export_journal_workbook(
    *,
    trades: list[PaperTrade],
    risk_states: list[RiskState],
    risk_audit_logs: list[RiskAuditLog],
    output_path: Path | None = None,
) -> Path:
    """Export 4-sheet QuantPulse Journal .xlsx workbook safely (PAPER-005, SEC-006)."""
    if output_path is None:
        exports_dir = REPO_ROOT / settings.storage.data_dir / "exports"
        exports_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(IST).strftime("%Y%m%d")
        output_path = exports_dir / f"QuantPulse_Journal_{stamp}.xlsx"
    else:
        output_path.parent.mkdir(parents=True, exist_ok=True)

    wb = Workbook()
    header_fill = PatternFill(start_color="111827", end_color="111827", fill_type="solid")
    header_font = Font(bold=True, color="E5E7EB")

    # ------------------------------------------------------------------
    # Sheet 1: Trade_Log
    # ------------------------------------------------------------------
    ws_log = wb.active
    assert ws_log is not None
    ws_log.title = "Trade_Log"
    log_headers = [
        "ID",
        "Symbol",
        "Segment",
        "Style",
        "Direction",
        "Entry Time (IST)",
        "Entry Price",
        "Initial SL",
        "Current SL",
        "Total Qty",
        "Lot1 Exit",
        "Lot2 Exit",
        "Gross PnL",
        "Charges",
        "Net PnL",
        "Planned R",
        "Realized R",
        "Behavior Penalty",
        "Status",
        "CAPA Notes",
    ]
    ws_log.append(log_headers)
    for cell in ws_log[1]:
        cell.fill = header_fill
        cell.font = header_font

    for t in trades:
        row = [
            t.id,
            sanitize_spreadsheet_cell(t.symbol),
            sanitize_spreadsheet_cell(t.segment),
            sanitize_spreadsheet_cell(t.style_profile),
            sanitize_spreadsheet_cell(t.direction),
            _to_ist_iso(t.entry_time_utc),
            t.entry_price,
            t.initial_sl,
            t.current_sl,
            t.total_qty,
            t.lot1_exit_price,
            t.lot2_exit_price,
            t.gross_pnl,
            t.total_charges,
            t.net_pnl,
            t.planned_r_rupees,
            t.realized_r,
            t.behavior_penalty,
            sanitize_spreadsheet_cell(t.status),
            sanitize_spreadsheet_cell(t.capa_notes or ""),
        ]
        ws_log.append(row)

    # ------------------------------------------------------------------
    # Sheet 2: 12_Metric_Audit (Trusted Excel Formulas + Cached Reference)
    # ------------------------------------------------------------------
    ws_audit = wb.create_sheet("12_Metric_Audit")
    ws_audit.append(["Metric", "Live Formula", "Cached Python Reference"])
    for cell in ws_audit[1]:
        cell.fill = header_fill
        cell.font = header_font

    closed_trades = [t for t in trades if t.status == "CLOSED" and t.net_pnl is not None]
    audit_records = [
        TradeRecordForAudit(
            direction=t.direction,
            gross_pnl=float(t.gross_pnl or 0.0),
            total_charges=float(t.total_charges or 0.0),
            net_pnl=float(t.net_pnl or 0.0),
            realized_r=float(t.realized_r or 0.0),
        )
        for t in closed_trades
    ]
    cached = compute_12_metric_audit(audit_records)

    last_row = max(2, len(trades) + 1)
    net_rng = f"Trade_Log!O2:O{last_row}"
    gross_rng = f"Trade_Log!M2:M{last_row}"
    chg_rng = f"Trade_Log!N2:N{last_row}"

    metric_rows: list[tuple[str, str, Any]] = [
        ("1. Total Trades (N)", f"=COUNT({net_rng})", cached.total_trades),
        (
            "2. Win Rate (%)",
            f'=IF(B2=0,0,COUNTIF({net_rng},">0")/B2*100)',
            cached.win_rate_pct,
        ),
        ("3. Average Gain", f'=IFERROR(AVERAGEIF({net_rng},">0"),0)', cached.avg_gain),
        ("4. Average Loss", f'=IFERROR(ABS(AVERAGEIF({net_rng},"<0")),0)', cached.avg_loss),
        ("5. Gain-to-Loss Ratio", '=IF(B5=0,"",B4/B5)', cached.gain_to_loss_ratio),
        ("6a. Max Gain", f"=IF(B2=0,0,MAX(0,MAX({net_rng})))", cached.max_gain),
        ("6b. Max Loss", f"=IF(B2=0,0,ABS(MIN(0,MIN({net_rng}))))", cached.max_loss),
        (
            "7. Profit Factor",
            f'=IF(SUMIF({net_rng},"<0")=0,"",SUMIF({net_rng},">0")/ABS(SUMIF({net_rng},"<0")))',
            cached.profit_factor,
        ),
        ("8a. Mean Trade PnL", f"=IF(B2=0,0,AVERAGE({net_rng}))", cached.mean_trade_pnl),
        ("8b. Median Trade PnL", f"=IF(B2=0,0,MEDIAN({net_rng}))", cached.median_trade_pnl),
        ("9. Sample SD (ddof=1)", f'=IF(B2<2,"",STDEV.S({net_rng}))', cached.sample_std_dev),
        ("10. Sample Skewness", f'=IF(B2<3,"",IFERROR(SKEW({net_rng}),""))', cached.skewness),
        (
            "11. Coeff of Variation",
            '=IF(B2<2,"Insufficient Data",IF(B10<=0,"Negative Mean",B12/B10))',
            (
                cached.coeff_of_variation
                if cached.coeff_of_variation is not None
                else cached.cv_status
            ),
        ),
        (
            "12. Expense Ratio (% Gross)",
            f'=IF(SUM({gross_rng})<=0,"",SUM({chg_rng})/SUM({gross_rng})*100)',
            cached.expense_ratio_gross_pct,
        ),
    ]
    for label, formula, ref_val in metric_rows:
        ws_audit.append([label, formula, sanitize_spreadsheet_cell(ref_val)])

    # ------------------------------------------------------------------
    # Sheet 3: Risk_Circuit_Tracker
    # ------------------------------------------------------------------
    ws_risk = wb.create_sheet("Risk_Circuit_Tracker")
    ws_risk.append(
        [
            "Strategy",
            "Style",
            "Capital",
            "Risk Mode",
            "Logged Losses",
            "Accuracy %",
            "Loss Streak",
            "Circuit State",
            "OBS %",
            "OAS",
            "1R Value",
            "Size Multiplier",
        ]
    )
    for cell in ws_risk[1]:
        cell.fill = header_fill
        cell.font = header_font

    for rs in risk_states:
        ws_risk.append(
            [
                sanitize_spreadsheet_cell(rs.strategy_key),
                sanitize_spreadsheet_cell(rs.style_profile),
                rs.total_capital,
                sanitize_spreadsheet_cell(rs.risk_mode),
                rs.logged_losses_count,
                rs.system_accuracy_pct,
                rs.current_loss_streak,
                sanitize_spreadsheet_cell(rs.circuit_state),
                rs.current_obs_pct,
                rs.current_oas,
                rs.current_r_value,
                rs.size_multiplier,
            ]
        )

    ws_risk.append([])
    ws_risk.append(
        ["Event Time (IST)", "Strategy", "Style", "Prev State", "New State", "Reason", "CAPA Note"]
    )
    for log in risk_audit_logs:
        ws_risk.append(
            [
                _to_ist_iso(log.event_time_utc),
                sanitize_spreadsheet_cell(log.strategy_key),
                sanitize_spreadsheet_cell(log.style_profile),
                sanitize_spreadsheet_cell(log.prev_state),
                sanitize_spreadsheet_cell(log.new_state),
                sanitize_spreadsheet_cell(log.trigger_reason),
                sanitize_spreadsheet_cell(log.capa_note or ""),
            ]
        )

    # ------------------------------------------------------------------
    # Sheet 4: Monthly_Heatmap
    # ------------------------------------------------------------------
    ws_heat = wb.create_sheet("Monthly_Heatmap")
    ws_heat.append(["Month (IST)", "Trades", "Win %", "Net PnL", "Total Realized R"])
    for cell in ws_heat[1]:
        cell.fill = header_fill
        cell.font = header_font

    monthly: dict[str, list[PaperTrade]] = defaultdict(list)
    for t in closed_trades:
        ts = t.lot2_exit_time_utc or t.entry_time_utc
        if ts is not None:
            aware = ts if ts.tzinfo is not None else ts.replace(tzinfo=UTC)
            key = aware.astimezone(IST).strftime("%Y-%m")
        else:
            key = "UNKNOWN"
        monthly[key].append(t)

    for month_key in sorted(monthly):
        grp = monthly[month_key]
        wins = sum(1 for x in grp if float(x.net_pnl or 0.0) > 0.0)
        win_pct = round(wins / len(grp) * 100.0, 2)
        net_sum = round(sum(float(x.net_pnl or 0.0) for x in grp), 2)
        r_sum = round(sum(float(x.realized_r or 0.0) for x in grp), 4)
        ws_heat.append([month_key, len(grp), win_pct, net_sum, r_sum])

    tmp_path = output_path.with_suffix(".tmp.xlsx")
    try:
        wb.save(tmp_path)
        os.replace(tmp_path, output_path)
    except Exception:
        with contextlib.suppress(OSError):
            tmp_path.unlink(missing_ok=True)
        raise

    return output_path


@dataclass(frozen=True, slots=True)
class ImportedGrowwRow:
    """Sanitized row parsed from a Groww Console P&L CSV import."""

    symbol: str
    quantity: float
    buy_value: float
    sell_value: float
    realized_pnl: float
    notes: str


def import_groww_pnl_csv(
    *,
    raw_bytes: bytes,
    filename: str,
    content_type: str | None = None,
) -> list[ImportedGrowwRow]:
    """Validate <= 25 MB Groww CSV and parse strictly as plain text/numbers (SEC-006)."""
    if len(raw_bytes) > MAX_CSV_IMPORT_BYTES:
        raise ValueError(
            f"CSV size ({len(raw_bytes)} bytes) exceeds 25 MB limit (SEC-006)."
        )
    if not filename.lower().endswith(".csv"):
        raise ValueError("Imported file must have a .csv extension.")
    if content_type and content_type not in (
        "text/csv",
        "application/csv",
        "application/vnd.ms-excel",
        "text/plain",
    ):
        raise ValueError(f"Unsupported CSV MIME type: {content_type!r}")

    text_body = raw_bytes.decode("utf-8-sig")
    reader = csv.DictReader(io.StringIO(text_body))
    rows: list[ImportedGrowwRow] = []
    for raw in reader:
        norm = {str(k).strip().lower(): (v or "").strip() for k, v in raw.items() if k}
        sym = str(
            sanitize_spreadsheet_cell(
                norm.get("symbol") or norm.get("stock name") or norm.get("scrip") or ""
            )
        )
        if not sym:
            continue
        rows.append(
            ImportedGrowwRow(
                symbol=sym,
                quantity=float(norm.get("quantity") or norm.get("qty") or 0.0),
                buy_value=float(norm.get("buy value") or norm.get("buy_value") or 0.0),
                sell_value=float(norm.get("sell value") or norm.get("sell_value") or 0.0),
                realized_pnl=float(
                    norm.get("realised pnl")
                    or norm.get("realized pnl")
                    or norm.get("pnl")
                    or 0.0
                ),
                notes=str(sanitize_spreadsheet_cell(norm.get("notes") or "")),
            )
        )
    return rows
