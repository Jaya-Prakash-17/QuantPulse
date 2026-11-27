"""13-Tier Statistical Risk Management Matrix (RISK-001, RISK-002, DEC-02, DEC-03).

Preserved verbatim from the Owner-Specified Heuristic Sizing Matrix in
docs/04_SAHIL_5PARAM_AND_RISK_ENGINE.md §4.4:
- OAS = 10 * Quit
- Exact OBS = 100 / OAS; Table OBS = round(100 / OAS, 2)
- Compounded drawdown ~9.52%-9.57% holds ONLY under idealized zero-gap,
  zero-cost, stationary, uncorrelated assumptions (not a live guarantee).
- RISK-002: Locked at 21% (OAS=520) until >= 30 closed losses per (strategy, style).

Single Responsibility: Pure 13-tier lookup and R-value calculation.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class RiskSizingMode(str, Enum):
    """DEC-02: Exact Capital/OAS (V1 default) vs rounded table OBS%."""

    EXACT_OAS = "EXACT_OAS"
    ROUNDED_OBS = "ROUNDED_OBS"


class RiskCapitalMode(str, Enum):
    """DEC-02: Conservative total-capital default vs dedicated risk-capital."""

    CONSERVATIVE = "CONSERVATIVE"
    DEDICATED_RISK = "DEDICATED_RISK"


@dataclass(frozen=True, slots=True)
class RiskTierRow:
    """One row of the 13-tier owner heuristic matrix."""

    accuracy_pct: int
    indifferent_max: int
    alert_at: int
    react_at: int
    quit_at: int
    table_obs_pct: float
    oas: int

    @property
    def exact_obs_pct(self) -> float:
        return 100.0 / self.oas


# Verbatim 13-tier table from §4.4 (81% down to 21%)
RISK_MATRIX_13_TIERS: tuple[RiskTierRow, ...] = (
    RiskTierRow(81, 4, 5, 7, 8, 1.25, 80),
    RiskTierRow(76, 4, 6, 8, 10, 1.00, 100),
    RiskTierRow(71, 4, 7, 9, 11, 0.91, 110),
    RiskTierRow(66, 5, 8, 10, 14, 0.71, 140),
    RiskTierRow(61, 6, 8, 11, 15, 0.67, 150),
    RiskTierRow(56, 6, 9, 12, 17, 0.59, 170),
    RiskTierRow(51, 7, 10, 13, 20, 0.50, 200),
    RiskTierRow(46, 8, 11, 15, 23, 0.43, 230),
    RiskTierRow(41, 9, 13, 17, 25, 0.40, 250),
    RiskTierRow(36, 10, 15, 20, 35, 0.29, 350),
    RiskTierRow(31, 12, 17, 23, 39, 0.26, 390),
    RiskTierRow(26, 14, 20, 27, 42, 0.24, 420),
    RiskTierRow(21, 16, 24, 33, 52, 0.19, 520),
)

DEFAULT_TIER: RiskTierRow = RISK_MATRIX_13_TIERS[-1]  # 21%, OAS=520


def resolve_risk_tier(
    *,
    empirical_accuracy_pct: float,
    logged_losses_count: int,
    min_losses_to_unlock: int = 30,
) -> RiskTierRow:
    """Resolve active tier enforcing the 30-loss lock rule (RISK-002, DEC-03).

    Until ``logged_losses_count >= min_losses_to_unlock``, accuracy stays
    locked at 21% (OAS=520). Afterward, selects the highest tier <= accuracy.
    """
    if logged_losses_count < min_losses_to_unlock:
        return DEFAULT_TIER

    for row in RISK_MATRIX_13_TIERS:  # Sorted descending 81 -> 21
        if empirical_accuracy_pct >= row.accuracy_pct:
            return row
    return DEFAULT_TIER


def compute_one_r(
    *,
    total_capital: float,
    tier: RiskTierRow,
    sizing_mode: RiskSizingMode = RiskSizingMode.EXACT_OAS,
    risk_capital_mode: RiskCapitalMode = RiskCapitalMode.CONSERVATIVE,
) -> float:
    """Compute 1R (INR) for the given capital and tier (DEC-02 Option A default)."""
    if total_capital <= 0:
        return 0.0

    if risk_capital_mode == RiskCapitalMode.DEDICATED_RISK:
        # Dedicated risk-capital allocates Capital / Quit across the quit streak
        return total_capital / tier.quit_at

    if sizing_mode == RiskSizingMode.ROUNDED_OBS:
        return total_capital * (tier.table_obs_pct / 100.0)

    # DEC-02 Option A default: exact Capital / OAS
    return total_capital / tier.oas
