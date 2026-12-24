"""Effective-dated Indian statutory cost & slippage engine (BT-004, SRC-06, AGENT-012).

Loads statutory rates dynamically from ``config/cost_schedules.yaml`` keyed by
``effective_from`` date, exchange, segment, and side — never hardcoded constants.
Supports user overrides from the Backtest Lab Cost Drawer.

Single Responsibility: Transaction cost, statutory tax, and slippage math.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

import yaml

from backend.app.core.config import REPO_ROOT


@dataclass(frozen=True, slots=True)
class CostOverrides:
    """User-tweakable parameters from the Backtest Lab Cost Drawer."""

    stt_sell_pct: float | None = None
    stt_buy_pct: float | None = None
    brokerage_flat: float | None = None
    slippage_mode: str | None = None  # ticks | rupees | percent
    slippage_value: float | None = None
    include_dp_charges: bool | None = None


@dataclass(frozen=True, slots=True)
class LegCostBreakdown:
    """Statutory cost breakdown for a single BUY or SELL execution leg."""

    brokerage: float
    stt: float
    exchange_txn: float
    sebi_turnover: float
    stamp_duty: float
    gst: float
    dp_charge: float

    @property
    def total(self) -> float:
        return (
            self.brokerage
            + self.stt
            + self.exchange_txn
            + self.sebi_turnover
            + self.stamp_duty
            + self.gst
            + self.dp_charge
        )


@dataclass(frozen=True, slots=True)
class RoundTripCostBreakdown:
    """Full entry + exit cost & slippage summary for one completed trade."""

    effective_from: str
    segment_key: str
    entry: LegCostBreakdown
    exit: LegCostBreakdown
    slippage_rupees: float

    @property
    def total_charges(self) -> float:
        return round(self.entry.total + self.exit.total, 2)

    @property
    def stt_total(self) -> float:
        return round(self.entry.stt + self.exit.stt, 2)

    @property
    def brokerage_total(self) -> float:
        return round(self.entry.brokerage + self.exit.brokerage, 2)

    @property
    def gst_total(self) -> float:
        return round(self.entry.gst + self.exit.gst, 2)


_SEGMENT_ALIASES: dict[str, str] = {
    "CASH": "cash_delivery",
    "CASH_DELIVERY": "cash_delivery",
    "CASH_INTRADAY": "cash_intraday",
    "FNO": "equity_futures",
    "EQUITY_FUTURES": "equity_futures",
    "OPTIONS": "equity_options",
    "EQUITY_OPTIONS": "equity_options",
}


class IndianCostEngine:
    """Computes effective-dated Indian brokerage, STT, exchange, stamp, GST & DP."""

    def __init__(self, schedule_path: Path | None = None) -> None:
        self._path = schedule_path or (REPO_ROOT / "config" / "cost_schedules.yaml")
        with open(self._path, encoding="utf-8") as handle:
            raw = yaml.safe_load(handle) or {}
        schedules = raw.get("schedules") or []
        if not schedules:
            raise ValueError(f"No cost schedules found in {self._path}")
        self._schedules: list[dict[str, Any]] = sorted(
            schedules,
            key=lambda s: str(s["effective_from"]),
        )

    def resolve_schedule(
        self, *, trade_date: date, exchange: str = "NSE"
    ) -> dict[str, Any]:
        """Select latest schedule for ``exchange`` with ``effective_from <= trade_date``."""
        matching_ex = [s for s in self._schedules if s.get("exchange", "NSE") == exchange]
        if not matching_ex:
            raise ValueError(f"No cost schedules configured for exchange={exchange!r}")

        target_iso = trade_date.isoformat()
        eligible = [s for s in matching_ex if str(s["effective_from"]) <= target_iso]
        return eligible[-1] if eligible else matching_ex[0]

    @staticmethod
    def normalize_segment_key(segment: str) -> str:
        key = segment.strip().upper()
        if key in _SEGMENT_ALIASES:
            return _SEGMENT_ALIASES[key]
        low = segment.strip().lower()
        if low in _SEGMENT_ALIASES.values():
            return low
        raise ValueError(f"Unsupported cost segment: {segment!r}")

    def compute_slippage_per_unit(
        self,
        *,
        price: float,
        tick_size: float,
        segment: str,
        trade_date: date,
        exchange: str = "NSE",
        overrides: CostOverrides | None = None,
    ) -> float:
        """Compute one-way price slippage per share/unit."""
        sched = self.resolve_schedule(trade_date=trade_date, exchange=exchange)
        seg_key = self.normalize_segment_key(segment)
        slip_cfg = sched["segments"][seg_key]["slippage"]

        mode = (
            overrides.slippage_mode
            if overrides and overrides.slippage_mode is not None
            else str(slip_cfg["default_mode"])
        )
        val = (
            overrides.slippage_value
            if overrides and overrides.slippage_value is not None
            else float(slip_cfg["default_value"])
        )

        if mode == "ticks":
            return val * tick_size
        if mode == "rupees":
            return val
        if mode == "percent":
            return price * val
        raise ValueError(f"Unsupported slippage_mode: {mode!r}")

    def compute_leg_cost(
        self,
        *,
        side: str,  # BUY | SELL
        price: float,
        quantity: int,
        segment: str,
        trade_date: date,
        exchange: str = "NSE",
        overrides: CostOverrides | None = None,
    ) -> LegCostBreakdown:
        """Calculate itemized statutory fees for one order leg."""
        if side not in ("BUY", "SELL"):
            raise ValueError(f"Invalid side: {side!r}")
        turnover = abs(price * quantity)
        if turnover == 0.0 or quantity <= 0:
            return LegCostBreakdown(0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0)

        sched = self.resolve_schedule(trade_date=trade_date, exchange=exchange)
        seg_key = self.normalize_segment_key(segment)
        cfg = sched["segments"][seg_key]

        # 1. Brokerage
        brk_cfg = cfg["brokerage"]
        flat_val = (
            overrides.brokerage_flat
            if overrides and overrides.brokerage_flat is not None
            else float(brk_cfg["flat_per_order"])
        )
        if brk_cfg["type"] == "flat":
            brokerage = flat_val
        elif brk_cfg["type"] == "min_of":
            pct_amt = turnover * float(brk_cfg["pct_of_turnover"])
            min_amt = float(brk_cfg.get("minimum", 0.0))
            brokerage = min(flat_val, max(min_amt, pct_amt))
        else:
            raise ValueError(f"Unsupported brokerage type: {brk_cfg['type']!r}")

        # 2. STT
        stt_cfg = cfg["stt"]
        if side == "BUY":
            rate = (
                overrides.stt_buy_pct
                if overrides and overrides.stt_buy_pct is not None
                else float(stt_cfg["buy_pct"])
            )
        else:
            rate = (
                overrides.stt_sell_pct
                if overrides and overrides.stt_sell_pct is not None
                else float(stt_cfg["sell_pct"])
            )
        stt = turnover * rate

        # 3. Exchange txn + SEBI turnover
        exchange_txn = turnover * float(cfg["exchange_txn_pct"])
        sebi_turnover = turnover * float(cfg["sebi_turnover_pct"])

        # 4. Stamp duty (Buy only in standard schedules)
        stamp_cfg = cfg["stamp_duty"]
        stamp_rate = float(stamp_cfg["buy_pct"]) if side == "BUY" else float(stamp_cfg["sell_pct"])
        stamp_duty = turnover * stamp_rate

        # 5. GST on (Brokerage + Exch + SEBI)
        gst = float(cfg["gst_pct"]) * (brokerage + exchange_txn + sebi_turnover)

        # 6. DP charges (optional on cash_delivery SELL)
        dp_cfg = cfg.get("dp_charges", {})
        dp_enabled = bool(dp_cfg.get("enabled", False))
        if overrides and overrides.include_dp_charges is not None:
            dp_enabled = overrides.include_dp_charges
        dp_charge = 0.0
        if side == "SELL" and dp_enabled and float(dp_cfg.get("per_sell_scrip", 0.0)) > 0:
            base_dp = float(dp_cfg["per_sell_scrip"])
            dp_charge = base_dp * (1.0 + float(dp_cfg.get("gst_on_dp_pct", 0.0)))

        return LegCostBreakdown(
            brokerage=round(brokerage, 4),
            stt=round(stt, 4),
            exchange_txn=round(exchange_txn, 4),
            sebi_turnover=round(sebi_turnover, 4),
            stamp_duty=round(stamp_duty, 4),
            gst=round(gst, 4),
            dp_charge=round(dp_charge, 4),
        )

    def compute_round_trip(
        self,
        *,
        direction: str,  # LONG | SHORT
        entry_price: float,
        exit_price: float,
        quantity: int,
        segment: str,
        trade_date: date,
        entry_date: date | None = None,
        exit_date: date | None = None,
        tick_size: float = 0.05,
        exchange: str = "NSE",
        overrides: CostOverrides | None = None,
    ) -> RoundTripCostBreakdown:
        """Calculate complete round-trip costs (entry + exit + slippage)."""
        if direction not in ("LONG", "SHORT"):
            raise ValueError(f"Unsupported direction: {direction!r}")

        e_dt = entry_date or trade_date
        x_dt = exit_date or trade_date
        sched = self.resolve_schedule(trade_date=x_dt, exchange=exchange)
        seg_key = self.normalize_segment_key(segment)
        entry_side = "BUY" if direction == "LONG" else "SELL"
        exit_side = "SELL" if direction == "LONG" else "BUY"

        entry_cost = self.compute_leg_cost(
            side=entry_side,
            price=entry_price,
            quantity=quantity,
            segment=segment,
            trade_date=e_dt,
            exchange=exchange,
            overrides=overrides,
        )
        exit_cost = self.compute_leg_cost(
            side=exit_side,
            price=exit_price,
            quantity=quantity,
            segment=segment,
            trade_date=x_dt,
            exchange=exchange,
            overrides=overrides,
        )
        slip_entry = self.compute_slippage_per_unit(
            price=entry_price,
            tick_size=tick_size,
            segment=segment,
            trade_date=e_dt,
            exchange=exchange,
            overrides=overrides,
        )
        slip_exit = self.compute_slippage_per_unit(
            price=exit_price,
            tick_size=tick_size,
            segment=segment,
            trade_date=x_dt,
            exchange=exchange,
            overrides=overrides,
        )
        return RoundTripCostBreakdown(
            effective_from=str(sched["effective_from"]),
            segment_key=seg_key,
            entry=entry_cost,
            exit=exit_cost,
            slippage_rupees=round((slip_entry + slip_exit) * quantity, 2),
        )

    def compute_split_round_trip(
        self,
        *,
        direction: str,
        entry_price: float,
        entry_date: date,
        total_qty: int,
        exit_legs: list[tuple[float, int, date]],
        segment: str,
        tick_size: float = 0.05,
        exchange: str = "NSE",
        overrides: CostOverrides | None = None,
    ) -> RoundTripCostBreakdown:
        """Calculate entry + 1 or 2 separate exit legs (split brokerage/DP/dates)."""
        if direction not in ("LONG", "SHORT"):
            raise ValueError(f"Unsupported direction: {direction!r}")
        valid_legs = [(px, q, dt) for px, q, dt in exit_legs if q > 0]
        if not valid_legs:
            raise ValueError("At least one positive-quantity exit leg is required.")

        sched = self.resolve_schedule(trade_date=valid_legs[-1][2], exchange=exchange)
        seg_key = self.normalize_segment_key(segment)
        entry_side = "BUY" if direction == "LONG" else "SELL"
        exit_side = "SELL" if direction == "LONG" else "BUY"

        entry_cost = self.compute_leg_cost(
            side=entry_side,
            price=entry_price,
            quantity=total_qty,
            segment=segment,
            trade_date=entry_date,
            exchange=exchange,
            overrides=overrides,
        )
        slip_total = (
            self.compute_slippage_per_unit(
                price=entry_price,
                tick_size=tick_size,
                segment=segment,
                trade_date=entry_date,
                exchange=exchange,
                overrides=overrides,
            )
            * total_qty
        )

        brk = stt = exch = sebi = stamp = gst = dp = 0.0
        for px, qty, dt in valid_legs:
            leg = self.compute_leg_cost(
                side=exit_side,
                price=px,
                quantity=qty,
                segment=segment,
                trade_date=dt,
                exchange=exchange,
                overrides=overrides,
            )
            brk += leg.brokerage
            stt += leg.stt
            exch += leg.exchange_txn
            sebi += leg.sebi_turnover
            stamp += leg.stamp_duty
            gst += leg.gst
            dp += leg.dp_charge
            slip_total += (
                self.compute_slippage_per_unit(
                    price=px,
                    tick_size=tick_size,
                    segment=segment,
                    trade_date=dt,
                    exchange=exchange,
                    overrides=overrides,
                )
                * qty
            )

        exit_sum = LegCostBreakdown(
            brokerage=round(brk, 4),
            stt=round(stt, 4),
            exchange_txn=round(exch, 4),
            sebi_turnover=round(sebi, 4),
            stamp_duty=round(stamp, 4),
            gst=round(gst, 4),
            dp_charge=round(dp, 4),
        )
        return RoundTripCostBreakdown(
            effective_from=str(sched["effective_from"]),
            segment_key=seg_key,
            entry=entry_cost,
            exit=exit_sum,
            slippage_rupees=round(slip_total, 2),
        )

    def compute_rollover_cost(
        self,
        *,
        direction: str,
        price: float,
        quantity: int,
        trade_date: date,
        lot_size: int = 1,
        tick_size: float = 0.05,
        exchange: str = "NSE",
        basis_pct: float = 0.0055,
        flat_inr_per_lot: float | None = None,
        overrides: CostOverrides | None = None,
    ) -> tuple[float, float]:
        """Compute one NSE monthly F&O expiry rollover cost (total_charge, slippage_rupees).

        - If ``flat_inr_per_lot`` is set, charges ``flat_inr_per_lot * lots`` directly.
        - Otherwise charges 1 SELL leg + 1 BUY leg (statutory + brokerage) plus
          ``basis_pct`` carry on LONG positions (0.0% conservative on SHORT).
        """
        if quantity <= 0 or price <= 0:
            return 0.0, 0.0
        if flat_inr_per_lot is not None:
            lots = max(1, quantity // max(1, lot_size))
            return round(float(flat_inr_per_lot) * lots, 2), 0.0

        sell_leg = self.compute_leg_cost(
            side="SELL",
            price=price,
            quantity=quantity,
            segment="FNO",
            trade_date=trade_date,
            exchange=exchange,
            overrides=overrides,
        )
        buy_leg = self.compute_leg_cost(
            side="BUY",
            price=price,
            quantity=quantity,
            segment="FNO",
            trade_date=trade_date,
            exchange=exchange,
            overrides=overrides,
        )
        one_way_slip = self.compute_slippage_per_unit(
            price=price,
            tick_size=tick_size,
            segment="FNO",
            trade_date=trade_date,
            exchange=exchange,
            overrides=overrides,
        )
        slip_total = round(one_way_slip * 2.0 * quantity, 2)
        basis_cost = (
            abs(price * quantity) * max(0.0, float(basis_pct))
            if direction == "LONG"
            else 0.0
        )
        total = round(sell_leg.total + buy_leg.total + basis_cost, 2)
        return total, slip_total
