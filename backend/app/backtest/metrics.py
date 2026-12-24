"""12-Metric Sahil P&L Audit & TradingView Performance Summary (BT-005).

All 12 metrics follow explicit formulas and defined edge-case guards:
- Sample SD uses ddof=1 (None if N < 2)
- Sample skewness uses Fisher-Pearson bias=False (None if N < 3 or SD == 0)
- CV = SD / Mean when Mean > 0; returns None + cv_status='Negative Mean' when Mean <= 0

Single Responsibility: Pure statistical trade audit calculation.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
from scipy.stats import skew


@dataclass(frozen=True, slots=True)
class TradeRecordForAudit:
    """Minimal closed-trade vector consumed by the 12-metric calculator."""

    direction: str  # LONG | SHORT
    gross_pnl: float
    total_charges: float
    net_pnl: float
    realized_r: float


@dataclass(frozen=True, slots=True)
class TwelveMetricAudit:
    """All 12 enumerated Sahil P&L Audit metrics + summary totals (BT-005)."""

    total_trades: int
    win_rate_pct: float
    avg_gain: float
    avg_loss: float
    gain_to_loss_ratio: float | None
    max_gain: float
    max_loss: float
    profit_factor: float | None
    mean_trade_pnl: float
    median_trade_pnl: float
    mean_trade_r: float
    median_trade_r: float
    sample_std_dev: float | None
    skewness: float | None
    coeff_of_variation: float | None
    cv_status: str  # OK | Negative Mean | Insufficient Data
    expense_ratio_gross_pct: float | None
    expense_ratio_net_pct: float | None
    gross_profit_total: float
    total_charges: float
    net_profit: float


def compute_12_metric_audit(trades: list[TradeRecordForAudit]) -> TwelveMetricAudit:
    """Compute exact 12-metric audit with zero/negative-mean edge guards (BT-005)."""
    n = len(trades)
    if n == 0:
        return TwelveMetricAudit(
            total_trades=0,
            win_rate_pct=0.0,
            avg_gain=0.0,
            avg_loss=0.0,
            gain_to_loss_ratio=None,
            max_gain=0.0,
            max_loss=0.0,
            profit_factor=None,
            mean_trade_pnl=0.0,
            median_trade_pnl=0.0,
            mean_trade_r=0.0,
            median_trade_r=0.0,
            sample_std_dev=None,
            skewness=None,
            coeff_of_variation=None,
            cv_status="Insufficient Data",
            expense_ratio_gross_pct=None,
            expense_ratio_net_pct=None,
            gross_profit_total=0.0,
            total_charges=0.0,
            net_profit=0.0,
        )

    nets = np.array([t.net_pnl for t in trades], dtype=np.float64)
    grosses = np.array([t.gross_pnl for t in trades], dtype=np.float64)
    charges = np.array([t.total_charges for t in trades], dtype=np.float64)
    rs = np.array([t.realized_r for t in trades], dtype=np.float64)

    wins = nets[nets > 0.0]
    losses = nets[nets < 0.0]

    win_rate = float(len(wins) / n * 100.0)
    avg_gain = float(np.mean(wins)) if len(wins) > 0 else 0.0
    avg_loss = float(np.mean(np.abs(losses))) if len(losses) > 0 else 0.0
    gain_to_loss = (avg_gain / avg_loss) if avg_loss > 0.0 else None

    max_gain = float(np.max(wins)) if len(wins) > 0 else 0.0
    max_loss = float(np.max(np.abs(losses))) if len(losses) > 0 else 0.0

    sum_wins = float(np.sum(wins)) if len(wins) > 0 else 0.0
    sum_losses_abs = float(np.sum(np.abs(losses))) if len(losses) > 0 else 0.0
    profit_factor = (sum_wins / sum_losses_abs) if sum_losses_abs > 0.0 else None

    mean_pnl = float(np.mean(nets))
    median_pnl = float(np.median(nets))
    mean_r = float(np.mean(rs))
    median_r = float(np.median(rs))

    std_dev: float | None = float(np.std(nets, ddof=1)) if n >= 2 else None

    if n >= 3 and std_dev is not None and std_dev > 1e-12:
        raw_skew = float(skew(nets, bias=False))
        skew_val: float | None = raw_skew if math.isfinite(raw_skew) else None
    else:
        skew_val = None

    if std_dev is None:
        cv: float | None = None
        cv_status = "Insufficient Data"
    elif mean_pnl <= 0.0:
        cv = None
        cv_status = "Negative Mean"
    else:
        cv = std_dev / mean_pnl
        cv_status = "OK"

    total_charges = float(np.sum(charges))
    gross_total = float(np.sum(grosses))
    net_total = float(np.sum(nets))

    exp_gross = (total_charges / gross_total * 100.0) if gross_total > 0.0 else None
    exp_net = (total_charges / net_total * 100.0) if net_total > 0.0 else None

    return TwelveMetricAudit(
        total_trades=n,
        win_rate_pct=round(win_rate, 4),
        avg_gain=round(avg_gain, 4),
        avg_loss=round(avg_loss, 4),
        gain_to_loss_ratio=round(gain_to_loss, 4) if gain_to_loss is not None else None,
        max_gain=round(max_gain, 4),
        max_loss=round(max_loss, 4),
        profit_factor=round(profit_factor, 4) if profit_factor is not None else None,
        mean_trade_pnl=round(mean_pnl, 4),
        median_trade_pnl=round(median_pnl, 4),
        mean_trade_r=round(mean_r, 4),
        median_trade_r=round(median_r, 4),
        sample_std_dev=round(std_dev, 4) if std_dev is not None else None,
        skewness=round(skew_val, 4) if skew_val is not None else None,
        coeff_of_variation=round(cv, 4) if cv is not None else None,
        cv_status=cv_status,
        expense_ratio_gross_pct=round(exp_gross, 4) if exp_gross is not None else None,
        expense_ratio_net_pct=round(exp_net, 4) if exp_net is not None else None,
        gross_profit_total=round(gross_total, 2),
        total_charges=round(total_charges, 2),
        net_profit=round(net_total, 2),
    )


def compute_split_performance(
    trades: list[TradeRecordForAudit],
) -> dict[str, TwelveMetricAudit]:
    """Return TradingView Performance Summary split across All | Long | Short."""
    longs = [t for t in trades if t.direction == "LONG"]
    shorts = [t for t in trades if t.direction == "SHORT"]
    return {
        "all": compute_12_metric_audit(trades),
        "long": compute_12_metric_audit(longs),
        "short": compute_12_metric_audit(shorts),
    }
