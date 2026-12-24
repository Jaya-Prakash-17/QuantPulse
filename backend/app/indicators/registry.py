"""Dynamic Indicator Catalog Registry backed by implemented Python indicator functions.

SRP & Open/Closed (AGENT-013):
Introspects `backend.app.indicators.technical` and `backend.app.strategy.price_action`
so `/api/catalog/indicators` is always 100% synchronized with live indicator math.
"""

from __future__ import annotations

import importlib
import inspect
from dataclasses import asdict, dataclass
from typing import Any


@dataclass(frozen=True, slots=True)
class IndicatorSpec:
    """Canonical UI & documentation descriptor for an implemented indicator."""

    id: str
    name: str
    category: str  # Trend | Momentum | Volatility | Volume | Structure
    placement: str  # overlay | subpane
    default_params: dict[str, int | float]
    broker_formula_note: str
    implemented_fn: str
    color: str
    toggleable_on_chart: bool = True
    editable_param_keys: tuple[str, ...] = ()


_RAW_INDICATORS: tuple[IndicatorSpec, ...] = (
    IndicatorSpec(
        id="ema_20",
        name="EMA (20)",
        category="Trend",
        placement="overlay",
        default_params={"period": 20},
        broker_formula_note=(
            "Standard EMA initialized on first N-bar SMA (adjust=False); "
            "Core 3-TF matrix fast line."
        ),
        implemented_fn="backend.app.indicators.technical.ema",
        color="#06B6D4",
        editable_param_keys=("period",),
    ),
    IndicatorSpec(
        id="ema_50",
        name="EMA (50)",
        category="Trend",
        placement="overlay",
        default_params={"period": 50},
        broker_formula_note=(
            "Standard EMA initialized on first 50-bar SMA (adjust=False); "
            "Core 3-TF matrix slow line."
        ),
        implemented_fn="backend.app.indicators.technical.ema",
        color="#F59E0B",
        editable_param_keys=("period",),
    ),
    IndicatorSpec(
        id="ema_200",
        name="EMA (200)",
        category="Trend",
        placement="overlay",
        default_params={"period": 200},
        broker_formula_note="Long-term structural trend baseline (200-bar SMA-seeded EMA).",
        implemented_fn="backend.app.indicators.technical.ema",
        color="#A855F7",
    ),
    IndicatorSpec(
        id="sma_20",
        name="SMA (20 / 21)",
        category="Trend",
        placement="overlay",
        default_params={"period": 20},
        broker_formula_note=(
            "Equal-weighted N-bar Simple Moving Average; "
            "midline for Modified BB (20, 1.0 SD)."
        ),
        implemented_fn="backend.app.indicators.technical.sma",
        color="#E2E8F0",
        editable_param_keys=("period",),
    ),
    IndicatorSpec(
        id="bb_mod",
        name="Modified BB (20, 1.0 SD)",
        category="Volatility",
        placement="overlay",
        default_params={"period": 20, "num_std": 1.0},
        broker_formula_note=(
            "20 SMA +/- K population SD (ddof=0, TradingView parity). "
            "Default 1.0 SD bands identify tight ATH/breakout pullbacks."
        ),
        implemented_fn="backend.app.indicators.technical.modified_bollinger",
        color="#94A3B8",
        editable_param_keys=("period", "num_std"),
    ),
    IndicatorSpec(
        id="rsi",
        name="RSI (Wilder)",
        category="Momentum",
        placement="subpane",
        default_params={"period": 5, "oversold": 30, "overbought": 70},
        broker_formula_note=(
            "Wilder's RMA RS (alpha=1/N). Zero avg-loss -> 100.0, "
            "zero avg-gain -> 0.0. Switchable 5 vs 14."
        ),
        implemented_fn="backend.app.indicators.technical.rsi",
        color="#10B981",
        editable_param_keys=("period",),
    ),
    IndicatorSpec(
        id="adx_dmi",
        name="ADX / DMI (14)",
        category="Trend",
        placement="subpane",
        default_params={"period": 14, "trend_threshold": 25},
        broker_formula_note=(
            "Wilder's RMA on +DM, -DM & TR "
            "(min 28-bar warmup; NaN when DI/TR sum is zero)."
        ),
        implemented_fn="backend.app.indicators.technical.adx_dmi",
        color="#F59E0B",
        editable_param_keys=("period",),
    ),
    IndicatorSpec(
        id="obv",
        name="On-Balance Volume (OBV)",
        category="Volume",
        placement="subpane",
        default_params={"div_min_bars": 20, "div_max_bars": 60},
        broker_formula_note=(
            "Cumulative volume across confirmed closed bars only "
            "(is_closed=True & volume!=NULL)."
        ),
        implemented_fn="backend.app.indicators.technical.obv",
        color="#06B6D4",
    ),
    IndicatorSpec(
        id="stoch_5",
        name="Stochastic %K (5)",
        category="Momentum",
        placement="subpane",
        default_params={"period": 5, "low_band": 20, "high_band": 80},
        broker_formula_note=(
            "Fast raw %K = 100 * (Close - LL_N)/(HH_N - LL_N); "
            "flat range returns 50.0."
        ),
        implemented_fn="backend.app.indicators.technical.stochastic_k",
        color="#38BDF8",
        toggleable_on_chart=False,
    ),
    IndicatorSpec(
        id="stoch_rsi",
        name="StochRSI (5, 5)",
        category="Momentum",
        placement="subpane",
        default_params={"rsi_period": 5, "stoch_period": 5},
        broker_formula_note=(
            "Stochastic normalization over Wilder RSI series; "
            "primary exhaustion trigger for Scalping."
        ),
        implemented_fn="backend.app.indicators.technical.stoch_rsi",
        color="#2DD4BF",
        toggleable_on_chart=False,
    ),
    IndicatorSpec(
        id="cci_20",
        name="CCI (20)",
        category="Momentum",
        placement="subpane",
        default_params={"period": 20, "constant": 0.015},
        broker_formula_note="Typical Price deviation over Mean Absolute Deviation scaled by 0.015.",
        implemented_fn="backend.app.indicators.technical.cci",
        color="#FB923C",
        toggleable_on_chart=False,
    ),
    IndicatorSpec(
        id="atr_14",
        name="ATR (5 / 14)",
        category="Volatility",
        placement="subpane",
        default_params={"period": 14},
        broker_formula_note=(
            "Wilder's RMA True Range used for Signal Candle +/- 1xATR stops "
            "& 3xATR trailing."
        ),
        implemented_fn="backend.app.indicators.technical.atr",
        color="#EC4899",
        toggleable_on_chart=False,
    ),
    IndicatorSpec(
        id="price_action",
        name="Candlesticks & Fib Pivot",
        category="Structure",
        placement="overlay",
        default_params={"fib_lookback": 30},
        broker_formula_note=(
            "Deterministic Hammer, Shooting Star, Piercing, Dark Cloud, "
            "Doji+Gap & 38.2%/61.8% Fib."
        ),
        implemented_fn="backend.app.strategy.price_action.evaluate_price_action",
        color="#FBBF24",
        toggleable_on_chart=False,
    ),
)


def _resolve_fn_signature(dotted_path: str) -> str:
    """Verify the target Python function exists and extract its real signature."""
    mod_path, fn_name = dotted_path.rsplit(".", 1)
    module = importlib.import_module(mod_path)
    fn = getattr(module, fn_name)
    return f"{fn_name}{inspect.signature(fn)}"


def get_indicator_catalog() -> list[dict[str, Any]]:
    """Return dynamic JSON-ready metadata for every implemented QuantPulse indicator."""
    items: list[dict[str, Any]] = []
    for spec in _RAW_INDICATORS:
        row = asdict(spec)
        row["editable_param_keys"] = list(spec.editable_param_keys)
        row["python_signature"] = _resolve_fn_signature(spec.implemented_fn)
        items.append(row)
    return items
