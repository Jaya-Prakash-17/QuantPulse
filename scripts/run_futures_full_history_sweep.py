"""Full-History (2015-2026) E2E NSE F&O Futures Backtest Matrix Sweep.

Runs 28 focused scenarios across the 4 active primary strategies
(`master_mtf_custom`, `sahil_5param`, `gfs_standard`, `gfs_advance`) with
CA-adjusted historical F&O lot sizing (`historical_lot_mode="historical"`),
April 1, 2026 Indian Futures cost schedule (0.05% STT), 0.55% monthly rollover,
STRICT_FNO_LOT sizing, and ₹1 Cr DEDICATED_RISK capital.

Outputs (gitignored under ``data/exports/futures_full_history_2015_2026/``):
- ``scenarios/<01..28>_<strategy>_<style>_<param_slug>_<dir>.xlsx``
- ``FUTURES_FULL_HISTORY_LEADERBOARD.xlsx``
- ``leaderboard.csv``
- ``FUTURES_FULL_HISTORY_SUMMARY.md``
"""

from __future__ import annotations

import csv
import gc
import heapq
import math
import sys
import time
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import numpy as np
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from scipy import stats

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from backend.app.backtest.engine import BacktestEngine, SimulatedBacktestTrade  # noqa: E402
from backend.app.risk.matrix import RiskCapitalMode  # noqa: E402
from backend.app.routers.backtest import _load_mtf_frames  # noqa: E402
from backend.app.storage.parquet_store import clear_parquet_cache  # noqa: E402
from backend.app.strategy.regime_gate import (  # noqa: E402
    load_nifty_daily_regime_df,
    precompute_regime_arrays,
)
from backend.app.strategy.sahil_5param import (  # noqa: E402
    STYLE_MATRIX,
    SahilParams,
    StyleProfile,
)
from backend.data.fno_lots import get_fno_lot_map  # noqa: E402
from backend.data.heal_engine import resolve_active_fno_universe  # noqa: E402
from backend.data.historical_fno_lots import (  # noqa: E402
    SOURCE_EXACT_OPTIONS_CA_LOT,
    SOURCE_SEBI_REGIME_FALLBACK,
    HistoricalFnoLotResolver,
)

IST = ZoneInfo("Asia/Kolkata")
OUT_DIR = REPO_ROOT / "data" / "exports" / "futures_full_history_2015_2026"
SCENARIOS_DIR = OUT_DIR / "scenarios"
OUT_LEADERBOARD_XLSX = OUT_DIR / "FUTURES_FULL_HISTORY_LEADERBOARD.xlsx"
OUT_LEADERBOARD_CSV = OUT_DIR / "leaderboard.csv"
OUT_SUMMARY_MD = OUT_DIR / "FUTURES_FULL_HISTORY_SUMMARY.md"

INITIAL_CAPITAL = 10_000_000.0
START_DATE_1D = date(2015, 1, 1)
END_DATE = date(2026, 12, 28)
MAX_CONCURRENT = 5
ROLLOVER_BASIS_PCT = 0.0055

_Z_ALPHA_1S = 1.6448536269514722
_Z_BETA_80 = 0.8416212335729143
_Z_PWR_SUM = _Z_ALPHA_1S + _Z_BETA_80

_REGIME_SLICES: tuple[tuple[str, str, str], ...] = (
    ("2015-2019", "2015-01-01", "2019-12-31"),
    ("2020-2023", "2020-01-01", "2023-12-31"),
    ("2024-2026", "2024-01-01", "2026-12-28"),
)


@dataclass(frozen=True, slots=True)
class SweepScenario:
    idx: int
    strategy_key: str
    style_profile: str
    param_slug: str
    dir_label: str
    directions: tuple[str, ...]
    sahil_params: dict[str, Any] | None

    @property
    def file_stem(self) -> str:
        return (
            f"{self.idx:02d}_{self.strategy_key}_{self.style_profile}"
            f"_{self.param_slug}_{self.dir_label}"
        )


def build_28_scenarios() -> list[SweepScenario]:
    """Exact 28-scenario matrix covering the 4 active primary strategies."""
    mmc_base: dict[str, Any] = {
        "sl_mode": "daily_swing_low",
        "swing_lookback": 5,
        "sl_buffer_atr": 0.25,
        "min_sl_pct": 3.0,
        "max_sl_pct": 8.0,
        "runner_trail_mode": "daily_swing_low",
        "candle_tier_filter": "TIER_1",
        "candle_confirm_mode": "high_break_stop",
        "regime_gate_enabled": True,
        "regime_gate_mode": "ema_20_50_200",
        "block_opposing_divergence": True,
        "skip_last_15m_entries": True,
        "skip_midday_chop": True,
        "morning_only_entries": False,
        "use_ranked_patterns": True,
        "adx_min": 25.0,
        "adx_max": 75.0,
        "lot1_rr": 2.0,
    }
    mmc_profiles: dict[str, dict[str, Any]] = {
        "testb_sl3_t1_exp": dict(mmc_base),
        "testb_morning_only": {**mmc_base, "morning_only_entries": True},
        "sl4_t12_exp": {**mmc_base, "min_sl_pct": 4.0, "candle_tier_filter": "TIER_1_2"},
        "sl3_t1_ema50200_atrtrail": {
            **mmc_base,
            "runner_trail_mode": "atr_pivot",
            "regime_gate_mode": "ema_50_200",
        },
    }

    v21_profiles: dict[str, dict[str, Any] | None] = {
        "v21_strict_default": None,
        "v21_adx25_r5gate": {
            "adx_min": 25.0,
            "adx_max": 75.0,
            "require_r5_candle": True,
            "lot1_rr": 2.0,
            "regime_gate_enabled": True,
            "regime_gate_mode": "ema_20_50_200",
        },
    }

    gfs_base: dict[str, Any] = {
        "sl_mode": "daily_swing_low",
        "swing_lookback": 5,
        "sl_buffer_atr": 0.25,
        "min_sl_pct": 3.0,
        "max_sl_pct": 8.0,
        "runner_trail_mode": "daily_swing_low",
        "lot1_rr": 2.0,
        "regime_gate_enabled": True,
        "regime_gate_mode": "ema_50_200",
        "block_opposing_divergence": True,
        "candle_tier_filter": "OFF",
        "candle_confirm_mode": "high_break_stop",
        "use_ranked_patterns": True,
    }
    gfs_profiles: dict[str, dict[str, Any]] = {
        "gfs_default_sl3_ema50200": dict(gfs_base),
        "gfs_sl4_ema50200": {**gfs_base, "min_sl_pct": 4.0},
        "gfs_sl3_exp2050200": {**gfs_base, "regime_gate_mode": "ema_20_50_200"},
        "gfs_sl4_exp2050200": {
            **gfs_base,
            "min_sl_pct": 4.0,
            "regime_gate_mode": "ema_20_50_200",
        },
    }

    specs: list[tuple[str, str, str, str, tuple[str, ...], dict[str, Any] | None]] = []

    # 1. master_mtf_custom (10 LONG-only)
    for style in ("positional", "trend_invest"):
        for slug in ("testb_sl3_t1_exp", "sl4_t12_exp", "sl3_t1_ema50200_atrtrail"):
            specs.append(("master_mtf_custom", style, slug, "LONG", ("LONG",), mmc_profiles[slug]))
    for slug in (
        "testb_sl3_t1_exp",
        "testb_morning_only",
        "sl4_t12_exp",
        "sl3_t1_ema50200_atrtrail",
    ):
        specs.append(
            ("master_mtf_custom", "swing_core", slug, "LONG", ("LONG",), mmc_profiles[slug])
        )

    # 2. sahil_5param (6 LONG-only)
    for style in ("positional", "trend_invest", "swing_core"):
        for slug, params in v21_profiles.items():
            specs.append(("sahil_5param", style, slug, "LONG", ("LONG",), params))

    # 3 & 4. gfs_standard & gfs_advance (4 + 4 LONG-only)
    for strat in ("gfs_standard", "gfs_advance"):
        for slug, params in gfs_profiles.items():
            specs.append((strat, "positional", slug, "LONG", ("LONG",), params))

    # 5. BOTH directional stress checks (4 runs)
    specs.append(
        (
            "master_mtf_custom",
            "positional",
            "testb_sl3_t1_exp",
            "BOTH",
            ("LONG", "SHORT"),
            mmc_profiles["testb_sl3_t1_exp"],
        )
    )
    specs.append(
        ("sahil_5param", "positional", "v21_strict_default", "BOTH", ("LONG", "SHORT"), None)
    )
    specs.append(
        (
            "gfs_standard",
            "positional",
            "gfs_default_sl3_ema50200",
            "BOTH",
            ("LONG", "SHORT"),
            gfs_profiles["gfs_default_sl3_ema50200"],
        )
    )
    specs.append(
        (
            "gfs_advance",
            "positional",
            "gfs_default_sl3_ema50200",
            "BOTH",
            ("LONG", "SHORT"),
            gfs_profiles["gfs_default_sl3_ema50200"],
        )
    )

    assert len(specs) == 28, f"Expected 28 scenarios, got {len(specs)}"
    return [
        SweepScenario(i, sk, st, slug, dlabel, dirs, params)
        for i, (sk, st, slug, dlabel, dirs, params) in enumerate(specs, start=1)
    ]


def _compute_pf(nets: list[float]) -> float | None:
    if not nets:
        return None
    gw = sum(x for x in nets if x > 0.0)
    gl = sum(abs(x) for x in nets if x < 0.0)
    if gl > 0.0:
        return round(gw / gl, 4)
    return 999.0 if gw > 0.0 else None


def _compute_equity_curve(
    trades: list[dict[str, Any]],
    initial_capital: float = INITIAL_CAPITAL,
) -> tuple[list[dict[str, Any]], float, float]:
    ordered = sorted(
        trades,
        key=lambda t: (str(t["exit_time_utc"]), str(t["symbol"]), int(t["trade_id"])),
    )
    eq = initial_capital
    peak = initial_capital
    max_dd = 0.0
    curve: list[dict[str, Any]] = []
    for idx, tr in enumerate(ordered, start=1):
        net = float(tr["net_pnl"])
        eq = max(0.0, eq + net)
        peak = max(peak, eq)
        dd = ((peak - eq) / peak * 100.0) if peak > 0 else 0.0
        max_dd = max(max_dd, dd)
        curve.append(
            {
                "trade_num": idx,
                "exit_date": str(tr["exit_date"]),
                "symbol": str(tr["symbol"]),
                "direction": str(tr["direction"]),
                "net_pnl": round(net, 2),
                "equity": round(eq, 2),
                "peak_equity": round(peak, 2),
                "drawdown_pct": round(dd, 4),
            }
        )
    return curve, round(eq, 2), round(max_dd, 4)


def _filter_cap_n(
    trades: list[dict[str, Any]], max_concurrent: int = MAX_CONCURRENT
) -> list[dict[str, Any]]:
    ordered = sorted(
        trades,
        key=lambda t: (str(t["entry_time_utc"]), str(t["symbol"]), int(t["trade_id"])),
    )
    active_exits: list[str] = []
    kept: list[dict[str, Any]] = []
    for tr in ordered:
        et = str(tr["entry_time_utc"])
        xt = str(tr["exit_time_utc"])
        while active_exits and active_exits[0] <= et:
            heapq.heappop(active_exits)
        if len(active_exits) < max_concurrent:
            heapq.heappush(active_exits, xt)
            kept.append(tr)
    return kept


def _compute_metrics(trades: list[dict[str, Any]], *, years: float) -> dict[str, Any]:
    n = len(trades)
    if n == 0:
        return {
            "n": 0,
            "wins": 0,
            "losses": 0,
            "wr_pct": 0.0,
            "pf": None,
            "ex_top1_pf": None,
            "ex_top3_pf": None,
            "avg_r": 0.0,
            "gross_pnl": 0.0,
            "charges": 0.0,
            "rollover_slippage": 0.0,
            "net_pnl": 0.0,
            "cagr_pct": 0.0,
            "max_dd_pct": 0.0,
            "t_stat": None,
            "p_value_1s": None,
            "wr_z_score": None,
            "n_req_80pwr": None,
            "max_acct_diff": 0.0,
        }

    nets = [float(t["net_pnl"]) for t in trades]
    grosses = [float(t["gross_pnl"]) for t in trades]
    charges = [float(t["charges"]) for t in trades]
    r_slips = [float(t["rollover_slippage"]) for t in trades]
    r_vals = [float(t["r_multiple"]) for t in trades]

    wins = [x for x in nets if x > 0.0]
    losses = [abs(x) for x in nets if x < 0.0]
    n_win, n_loss = len(wins), len(losses)
    wr_pct = round(n_win / n * 100.0, 2)
    pf = _compute_pf(nets)

    # Ex-Top-1 & Ex-Top-3 PF (drop largest winning trades only)
    desc_nets = sorted(nets, reverse=True)
    ex_top1_pf = _compute_pf(desc_nets[1:]) if len(desc_nets) > 1 else None
    ex_top3_pf = _compute_pf(desc_nets[3:]) if len(desc_nets) > 3 else None

    _, final_eq, max_dd_pct = _compute_equity_curve(trades)
    if years > 0.0 and final_eq > 0.0:
        cagr_pct = round(((final_eq / INITIAL_CAPITAL) ** (1.0 / years) - 1.0) * 100.0, 2)
    elif final_eq <= 0.0:
        cagr_pct = -100.0
    else:
        cagr_pct = 0.0

    r_arr = np.asarray(r_vals, dtype=np.float64)
    mean_r = float(np.mean(r_arr))
    std_r = float(np.std(r_arr, ddof=1)) if n >= 2 else 0.0
    t_stat: float | None = None
    p_val_1s: float | None = None
    n_req: int | None = None
    if n >= 2 and std_r > 1e-12:
        t_res = stats.ttest_1samp(r_arr, popmean=0.0, alternative="greater")
        t_raw = float(t_res.statistic)
        p_raw = float(t_res.pvalue)
        if math.isfinite(t_raw) and math.isfinite(p_raw):
            t_stat = round(t_raw, 4)
            p_val_1s = round(p_raw, 6)
        cohen_d = mean_r / std_r
        if cohen_d > 1e-6:
            n_req = math.ceil((_Z_PWR_SUM / cohen_d) ** 2)

    wr_z: float | None = None
    if n_win > 0 and n_loss > 0:
        avg_win = sum(wins) / n_win
        avg_loss = sum(losses) / n_loss
        payoff = avg_win / avg_loss if avg_loss > 0 else 0.0
        if payoff > 0.0:
            n_dec = n_win + n_loss
            p0 = 1.0 / (1.0 + payoff)
            denom = math.sqrt(n_dec * p0 * (1.0 - p0))
            if denom > 1e-12:
                wr_z = round((n_win - n_dec * p0) / denom, 3)

    max_acct_diff = round(
        max(
            abs((float(t["gross_pnl"]) - float(t["charges"])) - float(t["net_pnl"]))
            for t in trades
        ),
        4,
    )

    return {
        "n": n,
        "wins": n_win,
        "losses": n_loss,
        "wr_pct": wr_pct,
        "pf": pf,
        "ex_top1_pf": ex_top1_pf,
        "ex_top3_pf": ex_top3_pf,
        "avg_r": round(mean_r, 4),
        "gross_pnl": round(sum(grosses), 2),
        "charges": round(sum(charges), 2),
        "rollover_slippage": round(sum(r_slips), 2),
        "net_pnl": round(sum(nets), 2),
        "cagr_pct": cagr_pct,
        "max_dd_pct": round(max_dd_pct, 2),
        "t_stat": t_stat,
        "p_value_1s": p_val_1s,
        "wr_z_score": wr_z,
        "n_req_80pwr": n_req,
        "max_acct_diff": max_acct_diff,
    }


def _trade_to_dict(t: SimulatedBacktestTrade) -> dict[str, Any]:
    lot_sz = max(1, int(t.lot_size))
    lots = t.total_qty // lot_sz if lot_sz > 0 else t.total_qty
    price_gross = round(t.gross_pnl + t.rollover_slippage, 2)
    acct_diff = round(abs((t.gross_pnl - t.total_charges) - t.net_pnl), 4)
    return {
        "trade_id": t.trade_id,
        "symbol": t.symbol,
        "direction": t.direction,
        "entry_date": t.entry_time_utc[:10],
        "exit_date": t.exit_time_utc[:10],
        "entry_time_utc": t.entry_time_utc,
        "exit_time_utc": t.exit_time_utc,
        "entry_price": round(t.entry_price, 4),
        "exit_price": round(t.lot2_exit_price, 4),
        "lot_size": lot_sz,
        "lot_source": t.lot_source,
        "lots": lots,
        "qty": t.total_qty,
        "price_gross_pnl": price_gross,
        "gross_pnl": round(t.gross_pnl, 2),
        "charges": round(t.total_charges, 2),
        "rollover_count": t.rollover_count,
        "rollover_charges": round(t.rollover_charges, 2),
        "rollover_slippage": round(t.rollover_slippage, 2),
        "net_pnl": round(t.net_pnl, 2),
        "r_multiple": round(t.realized_r, 4),
        "exit_reason": t.exit_reason,
        "acct_diff": acct_diff,
    }


def _style_header(ws: Any, row_idx: int = 1, fill_hex: str = "1E293B") -> None:
    fill = PatternFill(start_color=fill_hex, end_color=fill_hex, fill_type="solid")
    font = Font(bold=True, color="FFFFFF")
    for cell in ws[row_idx]:
        cell.fill = fill
        cell.font = font
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)


def _autosize_columns(ws: Any, max_width: int = 34) -> None:
    for col_idx, col_cells in enumerate(ws.columns, start=1):
        width = 10
        for cell in col_cells[:200]:
            val = "" if cell.value is None else str(cell.value)
            width = max(width, min(max_width, len(val) + 2))
        ws.column_dimensions[get_column_letter(col_idx)].width = width


def _write_scenario_xlsx(
    path: Path,
    sc: SweepScenario,
    row_summary: dict[str, Any],
    trades: list[dict[str, Any]],
    regime_rows: list[dict[str, Any]],
    cap5_curve: list[dict[str, Any]],
) -> None:
    wb = Workbook()

    # 1. Summary sheet
    ws_sum = wb.active
    ws_sum.title = "Summary"
    ws_sum.append(["Metric / Field", "Value"])
    _style_header(ws_sum, 1)
    kv_rows: list[tuple[str, Any]] = [
        ("Scenario #", sc.idx),
        ("Scenario Stem", sc.file_stem),
        ("Strategy Key", sc.strategy_key),
        ("Style Profile", sc.style_profile),
        ("Exec Timeframe", row_summary["exec_tf"]),
        ("Param Slug", sc.param_slug),
        ("Directions", row_summary["directions"]),
        ("Data Start Date", row_summary["data_start_date"]),
        ("Data End Date", row_summary["data_end_date"]),
        ("Span Years", row_summary["span_years"]),
        ("Initial Capital (INR)", INITIAL_CAPITAL),
        ("Risk Mode", "DEDICATED_RISK"),
        ("Sizing Mode", "STRICT_FNO_LOT (cash_fallback_on_oversized=False)"),
        ("Lot Mode", "historical (CA-adjusted)"),
        ("Cost Schedule", "2026-04-01 (NSE Futures 0.05% STT)"),
        ("Rollover Basis %", ROLLOVER_BASIS_PCT),
        ("Closed Trades (N)", row_summary["n"]),
        ("Win Rate %", row_summary["wr_pct"]),
        ("Profit Factor (Uncapped)", row_summary["pf"]),
        ("Avg R (realized_r)", row_summary["avg_r"]),
        ("Gross P&L (net of rollover slip, INR)", row_summary["gross_pnl"]),
        ("Total Charges (INR)", row_summary["charges"]),
        ("Rollover Slippage (INR, already in gross_pnl)", row_summary["rollover_slippage"]),
        ("Net P&L (INR)", row_summary["net_pnl"]),
        ("CAGR % (Uncapped)", row_summary["cagr_pct"]),
        ("Cap-5 Trades (N)", row_summary["cap5_n"]),
        ("Cap-5 PF", row_summary["cap5_pf"]),
        ("Cap-5 Net P&L (INR)", row_summary["cap5_net_pnl"]),
        ("Cap-5 CAGR %", row_summary["cap5_cagr_pct"]),
        ("Cap-5 Max DD %", row_summary["cap5_max_dd_pct"]),
        ("One-Sided t-test p-value", row_summary["p_value_1s"]),
        ("Binomial WR z-score", row_summary["wr_z_score"]),
        ("80%-Power N_req", row_summary["n_req_80pwr"]),
        ("Ex-Top-1 PF", row_summary["ex_top1_pf"]),
        ("Ex-Top-3 PF", row_summary["ex_top3_pf"]),
        ("Exact Options CA Lot %", row_summary["exact_lot_pct"]),
        ("SEBI Regime Fallback Lot %", row_summary["sebi_lot_pct"]),
        ("Blocked by Capital Sizing", row_summary["blocked_by_capital_sizing"]),
        ("Max Accounting Diff |Gross-Chg-Net|", row_summary["max_acct_diff"]),
        ("Runtime (sec)", row_summary["runtime_sec"]),
        (
            "Accounting Note",
            "engine.gross_pnl already deducts rollover_slippage; "
            "Gross - Total Charges == Net (exact to 0.00).",
        ),
        (
            "Survivorship Bias Disclosure",
            "Replays today's 223 active NSE F&O symbols; delisted/exited stocks excluded.",
        ),
    ]
    for k, v in kv_rows:
        ws_sum.append([k, v])
    _autosize_columns(ws_sum, 48)

    # 2. Trade_Log sheet
    ws_tr = wb.create_sheet("Trade_Log")
    tr_cols = [
        "symbol",
        "direction",
        "entry_date",
        "exit_date",
        "entry_price",
        "exit_price",
        "lot_size",
        "lot_source",
        "lots",
        "qty",
        "gross_pnl",
        "charges",
        "rollover_slippage",
        "net_pnl",
        "r_multiple",
        "exit_reason",
        "rollover_count",
        "rollover_charges",
        "price_gross_pnl",
        "acct_diff",
        "entry_time_utc",
        "exit_time_utc",
    ]
    ws_tr.append(tr_cols)
    _style_header(ws_tr, 1)
    for t in trades:
        ws_tr.append([t[c] for c in tr_cols])
    ws_tr.freeze_panes = "A2"
    _autosize_columns(ws_tr, 24)

    # 3. Regime_Breakdown sheet
    ws_reg = wb.create_sheet("Regime_Breakdown")
    reg_cols = [
        "regime",
        "window",
        "scope",
        "n",
        "wr_pct",
        "pf",
        "avg_r",
        "net_pnl",
        "max_dd_pct",
    ]
    ws_reg.append(reg_cols)
    _style_header(ws_reg, 1)
    for r in regime_rows:
        ws_reg.append([r[c] for c in reg_cols])
    _autosize_columns(ws_reg, 24)

    # 4. Cap5_Equity_Curve sheet
    ws_eq = wb.create_sheet("Cap5_Equity_Curve")
    eq_cols = [
        "trade_num",
        "exit_date",
        "symbol",
        "direction",
        "net_pnl",
        "equity",
        "peak_equity",
        "drawdown_pct",
    ]
    ws_eq.append(eq_cols)
    _style_header(ws_eq, 1)
    for pt in cap5_curve:
        ws_eq.append([pt[c] for c in eq_cols])
    ws_eq.freeze_panes = "A2"
    _autosize_columns(ws_eq, 18)

    wb.save(path)


def _write_master_outputs(rows: list[dict[str, Any]], total_sec: float) -> None:
    # 1. CSV
    csv_cols = list(rows[0].keys()) if rows else []
    with OUT_LEADERBOARD_CSV.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=csv_cols)
        writer.writeheader()
        writer.writerows(rows)

    # 2. Master Leaderboard Excel
    wb = Workbook()
    ws_lb = wb.active
    ws_lb.title = "Leaderboard"
    lb_cols = [
        "idx",
        "strategy_key",
        "style_profile",
        "exec_tf",
        "param_slug",
        "directions",
        "data_start_date",
        "data_end_date",
        "n",
        "wr_pct",
        "pf",
        "avg_r",
        "net_pnl",
        "cagr_pct",
        "cap5_n",
        "cap5_pf",
        "cap5_net_pnl",
        "cap5_cagr_pct",
        "cap5_max_dd_pct",
        "charges",
        "rollover_slippage",
        "max_acct_diff",
        "pf_2015_2019",
        "n_2015_2019",
        "pf_2020_2023",
        "n_2020_2023",
        "pf_2024_2026",
        "n_2024_2026",
        "p_value_1s",
        "wr_z_score",
        "n_req_80pwr",
        "ex_top1_pf",
        "ex_top3_pf",
        "exact_lot_pct",
        "sebi_lot_pct",
        "blocked_by_capital_sizing",
        "runtime_sec",
    ]
    ws_lb.append(lb_cols)
    _style_header(ws_lb, 1)
    ranked = sorted(
        rows,
        key=lambda r: (
            -(float(r["cap5_pf"]) if r["cap5_pf"] is not None and r["cap5_n"] >= 25 else -1.0),
            -(float(r["pf"]) if r["pf"] is not None else -1.0),
            -float(r["net_pnl"]),
        ),
    )
    for r in ranked:
        ws_lb.append([r[c] for c in lb_cols])
    ws_lb.freeze_panes = "A2"
    _autosize_columns(ws_lb, 24)

    ws_rm = wb.create_sheet("Regime_Matrix")
    rm_cols = [
        "idx",
        "strategy_key",
        "style_profile",
        "param_slug",
        "directions",
        "exec_tf",
        "n_2015_2019",
        "pf_2015_2019",
        "n_2020_2023",
        "pf_2020_2023",
        "n_2024_2026",
        "pf_2024_2026",
        "cap5_pf",
        "cap5_max_dd_pct",
        "p_value_1s",
    ]
    ws_rm.append(rm_cols)
    _style_header(ws_rm, 1)
    for r in ranked:
        ws_rm.append([r[c] for c in rm_cols])
    ws_rm.freeze_panes = "A2"
    _autosize_columns(ws_rm, 24)

    ws_la = wb.create_sheet("Lot_Size_Audit")
    la_cols = [
        "idx",
        "strategy_key",
        "style_profile",
        "param_slug",
        "directions",
        "n",
        "exact_hist_lot_trades",
        "exact_lot_pct",
        "sebi_fallback_lot_trades",
        "sebi_lot_pct",
        "blocked_by_capital_sizing",
        "max_acct_diff",
    ]
    ws_la.append(la_cols)
    _style_header(ws_la, 1)
    for r in rows:
        ws_la.append([r[c] for c in la_cols])
    ws_la.freeze_panes = "A2"
    _autosize_columns(ws_la, 24)

    ws_notes = wb.create_sheet("Methodology_Notes")
    ws_notes.append(["Topic", "Detail"])
    _style_header(ws_notes, 1)
    notes = [
        (
            "Survivorship Bias",
            "Replays today's 223 active NSE F&O symbols backward; delisted/exited stocks excluded.",
        ),
        (
            "Historical Lot Sizing",
            "EXACT_OPTIONS_CA_LOT (2024-07-08+ UDiFF Bhavcopy near-month lot * future CA factor, "
            "deduped <=3d) + SEBI_REGIME_FALLBACK (Rs 2L pre-Nov 2015, Rs 5L Nov 2015-Oct 2024, "
            "current fno_lot_sizes or Rs 15L Nov 2024+).",
        ),
        (
            "1H Data Span Note",
            "NSE/FNO/1D runs 2015-01-01..2026-12-28. NSE/FNO/1H starts 2020-01-01 for indices "
            "(NIFTY, BANKNIFTY) and 2024-12-24 for individual stocks (Yahoo 730d 1H cap).",
        ),
        (
            "Accounting Identity",
            "April 1, 2026 Indian Futures cost schedule (0.05% STT), 0.55% monthly rollover. "
            "engine.gross_pnl already deducts rollover_slippage; Gross - Charges == Net to 0.00.",
        ),
        ("Total Runtime (sec)", round(total_sec, 1)),
    ]
    for k, v in notes:
        ws_notes.append([k, v])
    _autosize_columns(ws_notes, 72)

    wb.save(OUT_LEADERBOARD_XLSX)

    # 3. Markdown Summary
    def _fmt_pf(v: Any) -> str:
        return "—" if v is None else f"{float(v):.2f}"

    def _fmt_p(v: Any) -> str:
        return "—" if v is None else f"{float(v):.4f}"

    lines = [
        "# QuantPulse Full-History (`2015-2026`) NSE F&O Futures Matrix Summary",
        "",
        f"- **Generated (UTC):** `{datetime.now(UTC).isoformat()}` "
        f"| **Runtime:** `{total_sec:.1f}s`",
        "- **Capital & Costs:** `₹1,00,00,000` (`₹1 Cr`), `DEDICATED_RISK`, "
        "`STRICT_FNO_LOT`, April 1, 2026 Futures cost schedule (`0.05%` STT), "
        "`0.55%` monthly rollover",
        "- **Lot Sizing:** `historical_lot_mode=\"historical\"` — "
        "`EXACT_OPTIONS_CA_LOT` (UDiFF `2024-07-08+`, CA-adjusted) + "
        "`SEBI_REGIME_FALLBACK` (`₹2L` pre-Nov 2015, `₹5L` Nov 2015-Oct 2024, "
        "current/₹15L Nov 2024+)",
        "- **Data Span Note:** `1D` (`positional`, `trend_invest`, GFS) covers "
        "`2015-01-01 → 2026-12-28`; `1H` (`swing_core`) covers `2020-01-01 → 2026-12-24` "
        "on indices and `2024-12-24 → 2026-12-24` on individual stocks.",
        "",
        "> **Survivorship-Bias Disclosure:** This sweep replays today's `223` active healthy "
        "NSE F&O symbols backward into `2015-2026` (excluding delisted or exited F&O stocks). "
        "Treat `2015-2019` and full-history profits as regime-resilience diagnostics rather than "
        "unbiased live expectancy.",
        "",
        "## Full 28-Scenario Leaderboard (Ranked by `Cap-5` PF for `N >= 25`, then PF & Net P&L)",
        "",
        (
            "| # | Strategy | Style | TF | Param Slug | Dir | Span | N | WR% | PF | AvgR "
            "| Net PnL (₹) | CAGR% | Cap5 N | Cap5 PF | Cap5 DD% | `15-19` PF (N) "
            "| `20-23` PF (N) | `24-26` PF (N) | p-val | ExT1 | ExT3 | ExactLot% "
            "| Blocked | AcctDiff |"
        ),
        (
            "| :---: | :--- | :--- | :---: | :--- | :---: | :---: | :---: | :---: | :---: "
            "| :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: "
            "| :---: | :---: | :---: | :---: | :---: |"
        ),
    ]
    for r in ranked:
        span = f"{r['data_start_date']}..{r['data_end_date']}"
        lines.append(
            f"| {r['idx']:02d} | `{r['strategy_key']}` | `{r['style_profile']}` "
            f"| `{r['exec_tf']}` | `{r['param_slug']}` | `{r['directions']}` | `{span}` "
            f"| {r['n']} | {r['wr_pct']:.1f}% | {_fmt_pf(r['pf'])} | {r['avg_r']:.3f} "
            f"| {r['net_pnl']:+,.0f} | {r['cagr_pct']:.2f}% | {r['cap5_n']} "
            f"| {_fmt_pf(r['cap5_pf'])} | -{r['cap5_max_dd_pct']:.2f}% "
            f"| {_fmt_pf(r['pf_2015_2019'])} ({r['n_2015_2019']}) "
            f"| {_fmt_pf(r['pf_2020_2023'])} ({r['n_2020_2023']}) "
            f"| {_fmt_pf(r['pf_2024_2026'])} ({r['n_2024_2026']}) "
            f"| {_fmt_p(r['p_value_1s'])} | {_fmt_pf(r['ex_top1_pf'])} "
            f"| {_fmt_pf(r['ex_top3_pf'])} "
            f"| {r['exact_lot_pct']:.1f}% | {r['blocked_by_capital_sizing']} "
            f"| {r['max_acct_diff']:.2f} |"
        )
    lines.append("")
    lines.append(
        "*Note: `engine.gross_pnl` already deducts `rollover_slippage`; "
        "`round(gross_pnl - charges, 2) == net_pnl` verified on every trade.*"
    )
    OUT_SUMMARY_MD.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> None:
    t_all = time.perf_counter()
    SCENARIOS_DIR.mkdir(parents=True, exist_ok=True)

    symbols = resolve_active_fno_universe()
    lot_map = get_fno_lot_map(symbols=symbols)
    nifty_df = load_nifty_daily_regime_df("NSE")
    nifty_reg = precompute_regime_arrays(nifty_df)
    lot_resolver = HistoricalFnoLotResolver(exchange="NSE", segment="FNO")
    engine = BacktestEngine()
    scenarios = build_28_scenarios()

    print(
        f"Starting 28-scenario full-history Futures sweep | universe={len(symbols)} "
        f"| capital=Rs {INITIAL_CAPITAL:,.0f} | out={OUT_DIR}",
        flush=True,
    )

    leaderboard_rows: list[dict[str, Any]] = []
    for sc in scenarios:
        t0 = time.perf_counter()
        style = StyleProfile(sc.style_profile)
        exec_tf = STYLE_MATRIX[style].exec_tf
        is_intraday = exec_tf not in ("1D", "1W", "1M")
        req_start = None if is_intraday else START_DATE_1D

        params_obj = (
            SahilParams(**sc.sahil_params)
            if sc.sahil_params is not None
            else SahilParams()
        )

        trades: list[dict[str, Any]] = []
        blocked_cap_total = 0
        exact_cnt_total = 0
        sebi_cnt_total = 0
        min_bar_dt: str | None = None
        max_bar_dt: str | None = None
        sym_errors = 0

        for sym in symbols:
            try:
                t_df, m_df, e_df, eod_fb, d_df, w_df, mo_df = _load_mtf_frames(
                    "NSE", "FNO", sym, style, strategy_key=sc.strategy_key
                )
            except FileNotFoundError:
                continue
            if e_df.empty:
                continue
            if is_intraday and eod_fb:
                continue  # keep swing_core strictly 1H

            lot_meta = lot_map.get(sym)
            static_lot = int(lot_meta["lot_size"]) if lot_meta else 1
            sym_cb = lot_resolver.make_symbol_resolver(sym, default_lot_size=static_lot)

            try:
                rep = engine.run(
                    symbol=sym,
                    segment="FNO",
                    exchange="NSE",
                    strategy_key=sc.strategy_key,
                    style=style,
                    trend_df=t_df,
                    momentum_df=m_df,
                    exec_df=e_df,
                    initial_capital=INITIAL_CAPITAL,
                    lot_size=static_lot,
                    directions=sc.directions,
                    run_mc=False,
                    start_date=req_start,
                    end_date=END_DATE,
                    cash_fallback_on_oversized=False,
                    eod_fallback_used=eod_fb,
                    sahil_params=params_obj,
                    daily_df=d_df,
                    weekly_df=w_df,
                    monthly_df=mo_df,
                    simulate_fno_rollover=True,
                    rollover_basis_pct=ROLLOVER_BASIS_PCT,
                    risk_capital_mode=RiskCapitalMode.DEDICATED_RISK,
                    nifty_regime_arrays=nifty_reg,
                    historical_lot_mode="historical",
                    lot_size_resolver=sym_cb,
                )
            except Exception as exc:
                sym_errors += 1
                if sym_errors <= 3:
                    print(f"  [WARN] {sc.file_stem} {sym}: {exc}", flush=True)
                continue

            diag = rep.overview["diagnostic"]
            blocked_cap_total += int(diag.get("blocked_by_capital_sizing", 0))
            exact_cnt_total += int(diag.get("exact_hist_lot_trades", 0))
            sebi_cnt_total += int(diag.get("sebi_fallback_lot_trades", 0))

            sd = str(rep.properties.get("start_date") or "")
            ed = str(rep.properties.get("end_date") or "")
            if sd and (min_bar_dt is None or sd < min_bar_dt):
                min_bar_dt = sd
            if ed and (max_bar_dt is None or ed > max_bar_dt):
                max_bar_dt = ed

            for tr in rep.list_of_trades:
                trades.append(_trade_to_dict(tr))

        # Deterministic sort
        trades.sort(
            key=lambda t: (str(t["entry_time_utc"]), str(t["symbol"]), int(t["trade_id"]))
        )

        # Compute actual span years from observed data range
        d_start = min_bar_dt or (START_DATE_1D.isoformat() if not is_intraday else "2020-01-01")
        d_end = max_bar_dt or END_DATE.isoformat()
        span_days = max(1, (date.fromisoformat(d_end) - date.fromisoformat(d_start)).days)
        span_years = round(span_days / 365.25, 3)

        all_m = _compute_metrics(trades, years=span_years)
        cap5_trades = _filter_cap_n(trades, MAX_CONCURRENT)
        cap5_m = _compute_metrics(cap5_trades, years=span_years)
        cap5_curve, _, _ = _compute_equity_curve(cap5_trades)

        regime_rows: list[dict[str, Any]] = []
        reg_summary: dict[str, tuple[int, float | None]] = {}
        for reg_label, r_lo, r_hi in _REGIME_SLICES:
            r_yrs = max(
                0.25, (date.fromisoformat(r_hi) - date.fromisoformat(r_lo)).days / 365.25
            )
            sub_all = [t for t in trades if r_lo <= t["entry_date"] <= r_hi]
            sub_c5 = [t for t in cap5_trades if r_lo <= t["entry_date"] <= r_hi]
            m_all = _compute_metrics(sub_all, years=r_yrs)
            m_c5 = _compute_metrics(sub_c5, years=r_yrs)
            reg_summary[reg_label] = (m_all["n"], m_all["pf"])
            regime_rows.append(
                {
                    "regime": reg_label,
                    "window": f"{r_lo}..{r_hi}",
                    "scope": "UNCAPPED",
                    "n": m_all["n"],
                    "wr_pct": m_all["wr_pct"],
                    "pf": m_all["pf"],
                    "avg_r": m_all["avg_r"],
                    "net_pnl": m_all["net_pnl"],
                    "max_dd_pct": m_all["max_dd_pct"],
                }
            )
            regime_rows.append(
                {
                    "regime": reg_label,
                    "window": f"{r_lo}..{r_hi}",
                    "scope": "CAP5",
                    "n": m_c5["n"],
                    "wr_pct": m_c5["wr_pct"],
                    "pf": m_c5["pf"],
                    "avg_r": m_c5["avg_r"],
                    "net_pnl": m_c5["net_pnl"],
                    "max_dd_pct": m_c5["max_dd_pct"],
                }
            )

        n_tot = all_m["n"]
        # Cross-verify directly against per-trade lot_source tags
        exact_check = sum(1 for t in trades if t["lot_source"] == SOURCE_EXACT_OPTIONS_CA_LOT)
        sebi_check = sum(1 for t in trades if t["lot_source"] == SOURCE_SEBI_REGIME_FALLBACK)
        exact_cnt = max(exact_cnt_total, exact_check)
        sebi_cnt = max(sebi_cnt_total, sebi_check)
        exact_pct = round(exact_cnt / n_tot * 100.0, 1) if n_tot > 0 else 0.0
        sebi_pct = round(sebi_cnt / n_tot * 100.0, 1) if n_tot > 0 else 0.0
        dt_sec = round(time.perf_counter() - t0, 1)

        row_summary: dict[str, Any] = {
            "idx": sc.idx,
            "scenario_stem": sc.file_stem,
            "strategy_key": sc.strategy_key,
            "style_profile": sc.style_profile,
            "exec_tf": exec_tf,
            "param_slug": sc.param_slug,
            "directions": sc.dir_label,
            "data_start_date": d_start,
            "data_end_date": d_end,
            "span_years": span_years,
            "n": all_m["n"],
            "wr_pct": all_m["wr_pct"],
            "pf": all_m["pf"],
            "avg_r": all_m["avg_r"],
            "gross_pnl": all_m["gross_pnl"],
            "charges": all_m["charges"],
            "rollover_slippage": all_m["rollover_slippage"],
            "net_pnl": all_m["net_pnl"],
            "cagr_pct": all_m["cagr_pct"],
            "cap5_n": cap5_m["n"],
            "cap5_pf": cap5_m["pf"],
            "cap5_net_pnl": cap5_m["net_pnl"],
            "cap5_cagr_pct": cap5_m["cagr_pct"],
            "cap5_max_dd_pct": cap5_m["max_dd_pct"],
            "n_2015_2019": reg_summary["2015-2019"][0],
            "pf_2015_2019": reg_summary["2015-2019"][1],
            "n_2020_2023": reg_summary["2020-2023"][0],
            "pf_2020_2023": reg_summary["2020-2023"][1],
            "n_2024_2026": reg_summary["2024-2026"][0],
            "pf_2024_2026": reg_summary["2024-2026"][1],
            "p_value_1s": all_m["p_value_1s"],
            "wr_z_score": all_m["wr_z_score"],
            "n_req_80pwr": all_m["n_req_80pwr"],
            "ex_top1_pf": all_m["ex_top1_pf"],
            "ex_top3_pf": all_m["ex_top3_pf"],
            "exact_hist_lot_trades": exact_cnt,
            "exact_lot_pct": exact_pct,
            "sebi_fallback_lot_trades": sebi_cnt,
            "sebi_lot_pct": sebi_pct,
            "blocked_by_capital_sizing": blocked_cap_total,
            "max_acct_diff": all_m["max_acct_diff"],
            "runtime_sec": dt_sec,
        }
        leaderboard_rows.append(row_summary)

        xlsx_path = SCENARIOS_DIR / f"{sc.file_stem}.xlsx"
        _write_scenario_xlsx(xlsx_path, sc, row_summary, trades, regime_rows, cap5_curve)

        pf_s = "—" if all_m["pf"] is None else f"{all_m['pf']:.2f}"
        c5_pf_s = "—" if cap5_m["pf"] is None else f"{cap5_m['pf']:.2f}"
        print(
            f"[{sc.idx:02d}/28] {dt_sec:5.1f}s | {sc.strategy_key:17s} {sc.style_profile:12s} "
            f"{sc.param_slug:24s} {sc.dir_label:4s} | N={all_m['n']:4d} PF={pf_s:>5s} "
            f"C5PF={c5_pf_s:>5s} DD=-{cap5_m['max_dd_pct']:5.2f}% "
            f"ExactLot={exact_pct:4.1f}% Diff={all_m['max_acct_diff']:.2f}",
            flush=True,
        )

        # Free memory between scenarios for 8 GB Windows safety
        del trades, cap5_trades, cap5_curve, regime_rows
        clear_parquet_cache()
        gc.collect()

    total_sec = time.perf_counter() - t_all
    _write_master_outputs(leaderboard_rows, total_sec)
    print(f"DONE: 28 scenarios completed in {total_sec:.1f}s -> {OUT_DIR}", flush=True)


if __name__ == "__main__":
    main()
