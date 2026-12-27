"""Pluggable Swing & Positional Scanner Registry (Open/Closed, AGENT-013).

Implements deterministic EOD / MTF shortlisting scanners grounded in Sahil
Rohmehtra's 5-Playlist Compendium & docs/04:
- ``sahil_5param``: Core 5-Parameter MTF checklist (all 5 styles)
- ``adx_3atr_swing``: Single-TF ADX(14) fresh >25 cross + 3*ATR(14) SL (Compendium p. 21)
- ``mod_bb_pullback``: Modified BB (20, 1.0 SD) ATH pullback to 20 SMA (Compendium p. 22)
- ``range_retest``: N-bar base breakout + Fib retest + candle trigger (Compendium p. 8-9)
- ``ema_score_leader``: 3-TF EMA (M/W/D) Score 0-3 routing scan (Compendium p. 18)

Single Responsibility: Pure, deterministic strategy scan evaluation & ranking.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd

from backend.app.core.time_utils import build_trigger_date_meta
from backend.app.indicators.divergence import (
    classify_universal_divergence,
    detect_rsi_divergences,
)
from backend.app.indicators.technical import (
    adx_dmi,
    atr,
    check_obv_divergence,
    modified_bollinger,
    round_to_tick,
    rsi,
)
from backend.app.strategy.gfs_strategy import (
    GFS_DEFAULT_PARAMS,
    GFS_STRATEGY_KEYS,
    evaluate_gfs_latest,
)
from backend.app.strategy.price_action import evaluate_price_action, format_pattern_badge
from backend.app.strategy.regime_gate import RegimeArrays, evaluate_regime_at
from backend.app.strategy.sahil_5param import (
    MASTER_CUSTOM_DEFAULT_PARAMS,
    Sahil5ParamStrategy,
    SahilParams,
    StyleProfile,
    compute_directional_3tf_ema_score,
    compute_divergence_alignment,
    resolve_regime_gate_mode,
)

_STATUS_RANK: dict[str, int] = {
    "SIGNAL_FIRED": 0,
    "PULLBACK_READY": 1,
    "WATCHING": 2,
    "PROVISIONAL_WAIT": 3,
    "REJECTED": 4,
    "EXCLUDED": 5,
}


@dataclass(frozen=True, slots=True)
class ScannerMetadata:
    """User-facing descriptor exposed by GET /api/v1/screener/strategies."""

    key: str
    label: str
    description: str
    default_style: str
    eod_compatible: bool = True
    badge: str | None = None


SCANNER_CATALOG: tuple[ScannerMetadata, ...] = (
    ScannerMetadata(
        key="sahil_5param",
        label="MASTER 5-Param MTF",
        description="Full Trend → Momentum → ATR(5) → OBV → Price Action Confluence.",
        default_style="swing_core",
        badge="MTF Core",
    ),
    ScannerMetadata(
        key="master_mtf_custom",
        label="MASTER MTF (Custom)",
        description="Ranked 10-pattern triggers, Swing Low/High SL, 2R Lot-1 & RSI Div.",
        default_style="swing_core",
        badge="V2.2a Custom",
    ),
    ScannerMetadata(
        key="adx_3atr_swing",
        label="ADX + 3xATR Swing",
        description="Single-TF fresh ADX(14) > 25 cross with 3xATR(14) hard stop.",
        default_style="positional",
        badge="Single-TF: 1D / 1W",
    ),
    ScannerMetadata(
        key="mod_bb_pullback",
        label="Mod BB (20, 1.0 SD)",
        description="ATH breakout pullback to 20 SMA (ddof=0); SL -1 SD, T1 +1 SD.",
        default_style="positional",
        badge="ddof=0 TV Parity",
    ),
    ScannerMetadata(
        key="range_retest",
        label="Range Breakout Retest",
        description="Tight base breakout + Fib 38.2%/61.8% pullback & candle confirm.",
        default_style="positional",
        badge="Custom / Price-Action",
    ),
    ScannerMetadata(
        key="ema_score_leader",
        label="3-TF EMA Score (0-3)",
        description="M/W/D EMA(20/50) routing (Monthly=1 required for Cash Delivery).",
        default_style="trend_invest",
        badge="Monthly Gate",
    ),
    ScannerMetadata(
        key="gfs_standard",
        label="GFS Standard (RSI 40)",
        description="1M/1W RSI(14) > 60 trend + Daily pullback into RSI 40 zone (mirror Short).",
        default_style="positional",
        badge="1M→1W→1D RSI 40",
    ),
    ScannerMetadata(
        key="gfs_advance",
        label="GFS Advance (RSI 60)",
        description="1M/1W RSI(14) > 60 + Daily RSI crosses 60 (<=75) & Close > EMA(20).",
        default_style="positional",
        badge="1M→1W→1D RSI 60",
    ),
)

VALID_SCANNER_KEYS: frozenset[str] = frozenset(m.key for m in SCANNER_CATALOG)


def classify_adx_regime(adx_val: float | None) -> str:
    """Map ADX(14) reading to Compendium p. 22 regime bands."""
    if adx_val is None or not np.isfinite(adx_val):
        return "UNAVAILABLE"
    if adx_val < 20.0:
        return "RANGE_LT_20"
    if adx_val <= 25.0:
        return "WATCHLIST_20_25"
    if adx_val <= 35.0:
        return "FRESH_25_35"
    if adx_val <= 50.0:
        return "MATURE_35_50"
    if adx_val <= 75.0:
        return "PARABOLIC_50_75"
    return "EXHAUSTION_GT_75"


def routing_bucket_for_score(tf_score: int) -> str:
    """STRAT-005: Map 3-TF EMA Score (0-3) to instrument routing bucket."""
    if tf_score >= 3:
        return "FNO_AND_CASH"
    if tf_score >= 1:
        return "CASH_ONLY"
    return "EXCLUDED"


def rank_scanner_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Deterministically rank shortlisted rows (status -> div priority -> TF score -> ADX)."""
    def _key(r: dict[str, Any]) -> tuple[int, int, int, float, str]:
        status_r = _STATUS_RANK.get(str(r.get("status", "REJECTED")), 9)
        tf_s = int(r.get("tf_score") or 0)
        div_p = int(r.get("divergence_priority") or 0)
        adx_raw = r.get("adx_14")
        adx_num = (
            float(adx_raw)
            if isinstance(adx_raw, int | float) and np.isfinite(adx_raw)
            else -1.0
        )
        return (status_r, -div_p, -tf_s, -adx_num, str(r.get("symbol", "")))

    return sorted(rows, key=_key)


def _utc_bar_close(df: pd.DataFrame) -> pd.Timestamp:
    ts = pd.Timestamp(df["bar_close_time"].iloc[-1])
    return ts.tz_localize("UTC") if ts.tzinfo is None else ts.tz_convert("UTC")


def _closed_only(df: pd.DataFrame) -> pd.DataFrame:
    if df.empty:
        return df
    if "is_closed" in df.columns:
        return df[df["is_closed"].astype(bool)].reset_index(drop=True)
    return df.reset_index(drop=True)


def _base_row(
    *,
    symbol: str,
    segment: str,
    strategy_key: str,
    style: StyleProfile,
    direction: str,
    status: str,
    rejection_reason: str | None,
    tf_score: int,
    adx_val: float | None,
    rsi_val: float | None,
    atr_val: float | None,
    obv_status: str,
    pa_tag: str,
    entry_px: float | None,
    sl_px: float | None,
    target_px: float | None,
    bar_close_iso: str,
    is_confirmed: bool,
    ca_warning: dict[str, object] | None,
    rank_audit: list[dict[str, Any]] | None = None,
    bar_state: str = "CONFIRMED",
    options_alert: dict[str, Any] | None = None,
    plus_di: float | None = None,
    minus_di: float | None = None,
    pattern_tier: int | None = None,
    needs_confirm: bool = False,
    confirm_status: str = "NONE",
    confirm_level: float | None = None,
    rsi_div_tag: str = "NONE",
    rsi_div_daily: str = "NONE",
    rsi_div_hourly: str = "NONE",
    divergence_priority: int = 0,
    regime_status: str = "BYPASSED",
    sl_mode: str = "atr",
    runner_trail_mode: str = "atr_pivot",
) -> dict[str, Any]:
    # P0-3 invariant: Never emit SIGNAL_FIRED with missing entry / SL / target levels
    if status == "SIGNAL_FIRED" and (
        entry_px is None or sl_px is None or target_px is None
    ):
        status = "EXCLUDED"
        is_confirmed = False
        rejection_reason = rejection_reason or "MISSING_LEVELS_GUARD"
    trigger_meta = build_trigger_date_meta(bar_close_iso)
    pattern_badge = format_pattern_badge(
        pa_tag, pattern_tier, confirm_status, confirm_level, direction=direction
    )
    return {
        "symbol": symbol,
        "segment": segment,
        "strategy_key": strategy_key,
        "style_profile": style.value,
        "direction": direction,
        "bar_state": bar_state,
        "is_confirmed_entry": is_confirmed,
        "status": status,
        "rejection_reason": rejection_reason,
        "tf_score": tf_score,
        "routing_bucket": routing_bucket_for_score(tf_score),
        "adx_14": round(adx_val, 2) if adx_val is not None and np.isfinite(adx_val) else None,
        "plus_di": round(plus_di, 2) if plus_di is not None and np.isfinite(plus_di) else None,
        "minus_di": round(minus_di, 2) if minus_di is not None and np.isfinite(minus_di) else None,
        "adx_regime": classify_adx_regime(adx_val),
        "rsi_5": round(rsi_val, 2) if rsi_val is not None and np.isfinite(rsi_val) else None,
        "atr_value": round(atr_val, 2) if atr_val is not None and np.isfinite(atr_val) else None,
        "obv_status": obv_status,
        "price_action_tag": pa_tag,
        "pattern_tier": pattern_tier,
        "needs_confirm": needs_confirm,
        "confirm_status": confirm_status,
        "confirm_level": confirm_level,
        "pattern_badge": pattern_badge,
        "rsi_div_tag": rsi_div_tag,
        "rsi_div_daily": rsi_div_daily,
        "rsi_div_hourly": rsi_div_hourly,
        "divergence_priority": divergence_priority,
        "regime_status": regime_status,
        "sl_mode": sl_mode,
        "runner_trail_mode": runner_trail_mode,
        "entry_price": entry_px,
        "stop_loss": sl_px,
        "lot1_target": target_px,
        "bar_close_time_utc": bar_close_iso,
        "trigger_date_ist": trigger_meta["trigger_date_ist"],
        "trigger_time_ist": trigger_meta["trigger_time_ist"],
        "next_session_date_ist": trigger_meta["next_session_date_ist"],
        "entry_window_label": trigger_meta["entry_window_label"],
        "rank_audit": rank_audit or [],
        "corporate_action_warning": ca_warning,
        "options_regime_alert": options_alert,
    }


def _eval_adx_3atr(
    *,
    symbol: str,
    segment: str,
    style: StyleProfile,
    direction: str,
    exec_df: pd.DataFrame,
    monthly_df: pd.DataFrame | None,
    weekly_df: pd.DataFrame | None,
    daily_df: pd.DataFrame | None,
    ca_warning: dict[str, object] | None,
    tick_size: float = 0.05,
) -> dict[str, Any]:
    closed = _closed_only(exec_df)
    if len(closed) < 30:
        return _base_row(
            symbol=symbol,
            segment=segment,
            strategy_key="adx_3atr_swing",
            style=style,
            direction=direction,
            status="REJECTED",
            rejection_reason="INSUFFICIENT_BARS_LT_30",
            tf_score=0,
            adx_val=None,
            rsi_val=None,
            atr_val=None,
            obv_status="PASS_INSUFFICIENT_HISTORY",
            pa_tag="NONE",
            entry_px=None,
            sl_px=None,
            target_px=None,
            bar_close_iso=pd.Timestamp(closed["bar_close_time"].iloc[-1]).isoformat()
            if not closed.empty
            else "",
            is_confirmed=False,
            ca_warning=ca_warning,
        )

    bar_close_ts = _utc_bar_close(closed)
    tf_score = compute_directional_3tf_ema_score(
        direction=direction,
        as_of_close_time=bar_close_ts,
        monthly_df=monthly_df,
        weekly_df=weekly_df,
        daily_df=daily_df,
    ).score

    adx_df = adx_dmi(closed, 14)
    atr_s = atr(closed, 14)
    rsi_s = rsi(closed["close"], 5)
    adx_curr = float(adx_df["adx"].iloc[-1])
    adx_prev = float(adx_df["adx"].iloc[-2])
    pdi = float(adx_df["plus_di"].iloc[-1])
    mdi = float(adx_df["minus_di"].iloc[-1])
    atr_v = float(atr_s.iloc[-1])
    rsi_v = float(rsi_s.iloc[-1])
    close_px = float(closed["close"].iloc[-1])
    obv_ok, obv_status = check_obv_divergence(closed, direction=direction)

    dir_ok = (direction == "LONG" and pdi > mdi) or (direction == "SHORT" and mdi > pdi)
    fresh_cross = np.isfinite(adx_prev) and np.isfinite(adx_curr) and adx_prev <= 25.0 < adx_curr
    entry = round_to_tick(close_px, tick_size)
    sl = (
        round_to_tick(close_px - 3.0 * atr_v, tick_size)
        if direction == "LONG"
        else round_to_tick(close_px + 3.0 * atr_v, tick_size)
    )
    tgt = (
        round_to_tick(close_px + 4.5 * atr_v, tick_size)
        if direction == "LONG"
        else round_to_tick(close_px - 4.5 * atr_v, tick_size)
    )

    if fresh_cross and dir_ok and obv_ok and np.isfinite(atr_v) and atr_v > 0:
        status, reason, confirmed = "SIGNAL_FIRED", None, True
    elif 20.0 <= adx_curr <= 25.0 and dir_ok:
        status, reason, confirmed = "WATCHING", "ADX_APPROACHING_25", False
    elif adx_curr > 25.0 and dir_ok and adx_curr <= 75.0:
        status, reason, confirmed = "PULLBACK_READY", "TRENDING_NO_FRESH_CROSS", False
    elif not obv_ok:
        status, reason, confirmed = "REJECTED", obv_status, False
    elif adx_curr > 75.0:
        status, reason, confirmed = "REJECTED", "ADX_ABOVE_75_EXHAUSTION", False
    else:
        status, reason, confirmed = "REJECTED", "NO_ADX_25_CROSS", False

    return _base_row(
        symbol=symbol,
        segment=segment,
        strategy_key="adx_3atr_swing",
        style=style,
        direction=direction,
        status=status,
        rejection_reason=reason,
        tf_score=tf_score,
        adx_val=adx_curr,
        plus_di=pdi,
        minus_di=mdi,
        rsi_val=rsi_v,
        atr_val=atr_v,
        obv_status=obv_status,
        pa_tag="ADX_CROSS_25" if fresh_cross else "WAIT_CROSS",
        entry_px=entry,
        sl_px=sl,
        target_px=tgt,
        bar_close_iso=bar_close_ts.isoformat(),
        is_confirmed=confirmed,
        ca_warning=ca_warning,
        rank_audit=[
            {
                "rank": "R1",
                "label": "ADX > 25 Fresh Cross",
                "passed": bool(fresh_cross and dir_ok and adx_curr <= 75.0),
                "detail": f"ADX={adx_curr:.1f} (prev {adx_prev:.1f}), +DI={pdi:.1f}/-DI={mdi:.1f}",
            },
            {
                "rank": "R2",
                "label": "Momentum Context",
                "passed": True,
                "detail": f"RSI(5)={rsi_v:.1f}",
            },
            {
                "rank": "R3",
                "label": "3xATR Volatility SL",
                "passed": bool(np.isfinite(atr_v) and atr_v > 0),
                "detail": f"ATR(14)={atr_v:.2f}",
            },
            {"rank": "R4", "label": "OBV Filter", "passed": obv_ok, "detail": obv_status},
            {
                "rank": "R5",
                "label": "Trigger",
                "passed": fresh_cross,
                "detail": "ADX_CROSS_25" if fresh_cross else "WAIT_CROSS",
            },
        ],
    )


def _eval_mod_bb_pullback(
    *,
    symbol: str,
    segment: str,
    style: StyleProfile,
    direction: str,
    exec_df: pd.DataFrame,
    monthly_df: pd.DataFrame | None,
    weekly_df: pd.DataFrame | None,
    daily_df: pd.DataFrame | None,
    ca_warning: dict[str, object] | None,
    tick_size: float = 0.05,
) -> dict[str, Any]:
    closed = _closed_only(exec_df)
    if len(closed) < 30:
        return _base_row(
            symbol=symbol,
            segment=segment,
            strategy_key="mod_bb_pullback",
            style=style,
            direction=direction,
            status="REJECTED",
            rejection_reason="INSUFFICIENT_BARS_LT_30",
            tf_score=0,
            adx_val=None,
            rsi_val=None,
            atr_val=None,
            obv_status="PASS_INSUFFICIENT_HISTORY",
            pa_tag="NONE",
            entry_px=None,
            sl_px=None,
            target_px=None,
            bar_close_iso="",
            is_confirmed=False,
            ca_warning=ca_warning,
        )

    bar_close_ts = _utc_bar_close(closed)
    tf_score = compute_directional_3tf_ema_score(
        direction=direction,
        as_of_close_time=bar_close_ts,
        monthly_df=monthly_df,
        weekly_df=weekly_df,
        daily_df=daily_df,
    ).score

    bb = modified_bollinger(closed["close"], period=20, num_std=1.0)
    mid = float(bb["mid"].iloc[-1])
    upper = float(bb["upper"].iloc[-1])
    lower = float(bb["lower"].iloc[-1])
    sd = max(0.0, upper - mid)
    close_px = float(closed["close"].iloc[-1])
    low_px = float(closed["low"].iloc[-1])
    high_px = float(closed["high"].iloc[-1])
    adx_df_bb = adx_dmi(closed, 14)
    adx_v = float(adx_df_bb["adx"].iloc[-1])
    pdi_bb = float(adx_df_bb["plus_di"].iloc[-1])
    mdi_bb = float(adx_df_bb["minus_di"].iloc[-1])
    rsi_v = float(rsi(closed["close"], 5).iloc[-1])
    atr_v = float(atr(closed, 14).iloc[-1])
    obv_ok, obv_status = check_obv_divergence(closed, direction=direction)

    full_hi = float(closed["high"].max())
    full_lo = float(closed["low"].min())
    hi_52w = float(closed["high"].tail(252).max())
    lo_52w = float(closed["low"].tail(252).min())
    lookback_hi = float(closed["high"].tail(120).max())
    lookback_lo = float(closed["low"].tail(120).min())
    recent_hi = float(closed["high"].tail(25).max())
    recent_lo = float(closed["low"].tail(25).min())
    adx_ok = np.isfinite(adx_v) and adx_v >= 20.0

    if direction == "LONG":
        is_full_ath = recent_hi >= full_hi * 0.995
        is_52w_hi = recent_hi >= hi_52w * 0.995
        near_ath = recent_hi >= lookback_hi * 0.995
        extreme_tag = (
            "FULL_ATH" if is_full_ath else ("HIGH_52W" if is_52w_hi else "HIGH_120D")
        )
        pyramid_ready = bool(
            adx_ok and is_full_ath and close_px >= upper
        )
        touch_mid = low_px <= mid + 0.25 * sd and close_px >= lower
        if pyramid_ready:
            entry = round_to_tick(close_px, tick_size)
            sl = round_to_tick(mid, tick_size)
            risk = max(tick_size, entry - sl)
            tgt = round_to_tick(entry + 1.5 * risk, tick_size)
        else:
            entry = round_to_tick(mid, tick_size)
            sl = round_to_tick(lower, tick_size)
            tgt = round_to_tick(upper, tick_size)
    else:
        is_full_ath = recent_lo <= full_lo * 1.005
        is_52w_hi = recent_lo <= lo_52w * 1.005
        near_ath = recent_lo <= lookback_lo * 1.005
        extreme_tag = (
            "FULL_ATL" if is_full_ath else ("LOW_52W" if is_52w_hi else "LOW_120D")
        )
        pyramid_ready = bool(
            adx_ok and is_full_ath and close_px <= lower
        )
        touch_mid = high_px >= mid - 0.25 * sd and close_px <= upper
        if pyramid_ready:
            entry = round_to_tick(close_px, tick_size)
            sl = round_to_tick(mid, tick_size)
            risk = max(tick_size, sl - entry)
            tgt = round_to_tick(entry - 1.5 * risk, tick_size)
        else:
            entry = round_to_tick(mid, tick_size)
            sl = round_to_tick(upper, tick_size)
            tgt = round_to_tick(lower, tick_size)

    if (near_ath and adx_ok and touch_mid and obv_ok and sd > 0) or (
        pyramid_ready and obv_ok
    ):
        status, reason, confirmed = "SIGNAL_FIRED", None, True
    elif near_ath and not adx_ok:
        status, reason, confirmed = "WATCHING", "ADX_LT_20_NO_TREND", False
    elif near_ath and obv_ok:
        status, reason, confirmed = "PULLBACK_READY", "WAIT_20SMA_TOUCH", False
    elif not obv_ok:
        status, reason, confirmed = "REJECTED", obv_status, False
    else:
        status, reason, confirmed = "REJECTED", "NO_RECENT_EXTREME_BREAKOUT", False

    pa_lbl = (
        f"PYRAMID_{extreme_tag}"
        if pyramid_ready
        else (f"MOD_BB_MID_TOUCH_{extreme_tag}" if touch_mid else f"WAIT_MID_{extreme_tag}")
    )
    out = _base_row(
        symbol=symbol,
        segment=segment,
        strategy_key="mod_bb_pullback",
        style=style,
        direction=direction,
        status=status,
        rejection_reason=reason,
        tf_score=tf_score,
        adx_val=adx_v,
        plus_di=pdi_bb,
        minus_di=mdi_bb,
        rsi_val=rsi_v,
        atr_val=atr_v,
        obv_status=obv_status,
        pa_tag=pa_lbl,
        entry_px=entry,
        sl_px=sl,
        target_px=tgt,
        bar_close_iso=bar_close_ts.isoformat(),
        is_confirmed=confirmed,
        ca_warning=ca_warning,
        rank_audit=[
            {
                "rank": "R1",
                "label": f"{extreme_tag} & ADX>=20",
                "passed": bool(near_ath and adx_ok),
                "detail": f"ADX={adx_v:.1f} • {extreme_tag}",
            },
            {
                "rank": "R2",
                "label": "20 SMA Pullback / Pyramid",
                "passed": bool(touch_mid or pyramid_ready),
                "detail": f"Mid={mid:.2f}" + (" • Fresh Pyramid" if pyramid_ready else ""),
            },
            {
                "rank": "R3",
                "label": "Mod BB (ddof=0)",
                "passed": sd > 0,
                "detail": f"-1SD={lower:.2f} / +1SD={upper:.2f}",
            },
            {
                "rank": "R4",
                "label": "OBV Filter",
                "passed": obv_ok,
                "detail": obv_status,
            },
            {
                "rank": "R5",
                "label": "Band Trigger",
                "passed": bool((near_ath and touch_mid and adx_ok) or pyramid_ready),
                "detail": pa_lbl,
            },
        ],
    )
    out["extreme_type"] = extreme_tag
    out["pyramid_ready"] = pyramid_ready
    return out


def _eval_range_retest(
    *,
    symbol: str,
    segment: str,
    style: StyleProfile,
    direction: str,
    exec_df: pd.DataFrame,
    monthly_df: pd.DataFrame | None,
    weekly_df: pd.DataFrame | None,
    daily_df: pd.DataFrame | None,
    ca_warning: dict[str, object] | None,
    tick_size: float = 0.05,
) -> dict[str, Any]:
    closed = _closed_only(exec_df)
    if len(closed) < 30:
        return _base_row(
            symbol=symbol,
            segment=segment,
            strategy_key="range_retest",
            style=style,
            direction=direction,
            status="REJECTED",
            rejection_reason="INSUFFICIENT_BARS_LT_30",
            tf_score=0,
            adx_val=None,
            rsi_val=None,
            atr_val=None,
            obv_status="PASS_INSUFFICIENT_HISTORY",
            pa_tag="NONE",
            entry_px=None,
            sl_px=None,
            target_px=None,
            bar_close_iso="",
            is_confirmed=False,
            ca_warning=ca_warning,
        )

    bar_close_ts = _utc_bar_close(closed)
    tf_score = compute_directional_3tf_ema_score(
        direction=direction,
        as_of_close_time=bar_close_ts,
        monthly_df=monthly_df,
        weekly_df=weekly_df,
        daily_df=daily_df,
    ).score

    base = closed.iloc[-25:-5]
    base_hi = float(base["high"].max())
    base_lo = float(base["low"].min())
    base_pct = ((base_hi - base_lo) / base_lo * 100.0) if base_lo > 0 else 999.0
    tight_base = base_pct <= 12.0

    last_close = float(closed["close"].iloc[-1])
    atr_v = float(atr(closed, 14).iloc[-1])
    adx_df_rr = adx_dmi(closed, 14)
    adx_v = float(adx_df_rr["adx"].iloc[-1])
    pdi_rr = float(adx_df_rr["plus_di"].iloc[-1])
    mdi_rr = float(adx_df_rr["minus_di"].iloc[-1])
    rsi_v = float(rsi(closed["close"], 5).iloc[-1])
    obv_ok, obv_status = check_obv_divergence(closed, direction=direction)
    pa = evaluate_price_action(closed, direction=direction)

    broke_out = (direction == "LONG" and last_close > base_hi) or (
        direction == "SHORT" and last_close < base_lo
    )
    fib_ok = pa.fib_zone in ("STRONG_FIB_38", "MOD_FIB_62")

    entry = (
        round_to_tick(float(closed["high"].iloc[-1]) + atr_v, tick_size)
        if direction == "LONG"
        else round_to_tick(float(closed["low"].iloc[-1]) - atr_v, tick_size)
    )
    sl = (
        round_to_tick(float(closed["low"].iloc[-1]) - atr_v, tick_size)
        if direction == "LONG"
        else round_to_tick(float(closed["high"].iloc[-1]) + atr_v, tick_size)
    )
    risk = abs(entry - sl)
    tgt = (
        round_to_tick(entry + 1.5 * risk, tick_size)
        if direction == "LONG"
        else round_to_tick(entry - 1.5 * risk, tick_size)
    )

    if tight_base and broke_out and obv_ok and pa.triggered:
        status, reason, confirmed = "SIGNAL_FIRED", None, True
    elif tight_base and broke_out and fib_ok and obv_ok:
        status, reason, confirmed = "PULLBACK_READY", "WAIT_CANDLE_CONFIRM", False
    elif tight_base and obv_ok:
        status, reason, confirmed = "WATCHING", "TIGHT_BASE_FORMING", False
    elif not obv_ok:
        status, reason, confirmed = "REJECTED", obv_status, False
    else:
        status, reason, confirmed = "REJECTED", "NO_TIGHT_BASE_BREAKOUT", False

    return _base_row(
        symbol=symbol,
        segment=segment,
        strategy_key="range_retest",
        style=style,
        direction=direction,
        status=status,
        rejection_reason=reason,
        tf_score=tf_score,
        adx_val=adx_v,
        plus_di=pdi_rr,
        minus_di=mdi_rr,
        rsi_val=rsi_v,
        atr_val=atr_v,
        obv_status=obv_status,
        pa_tag=pa.tag,
        entry_px=entry,
        sl_px=sl,
        target_px=tgt,
        bar_close_iso=bar_close_ts.isoformat(),
        is_confirmed=confirmed,
        ca_warning=ca_warning,
        rank_audit=[
            {
                "rank": "R1",
                "label": "Tight Base <=12%",
                "passed": tight_base,
                "detail": f"Base={base_pct:.1f}%",
            },
            {
                "rank": "R2",
                "label": "Base Breakout",
                "passed": broke_out,
                "detail": f"Close={last_close:.2f}",
            },
            {
                "rank": "R3",
                "label": "ATR Entry/SL",
                "passed": risk > 0,
                "detail": f"ATR={atr_v:.2f}",
            },
            {
                "rank": "R4",
                "label": "OBV Filter",
                "passed": obv_ok,
                "detail": obv_status,
            },
            {
                "rank": "R5",
                "label": "Fib + Candle",
                "passed": pa.triggered or fib_ok,
                "detail": f"{pa.tag} ({pa.fib_zone})",
            },
        ],
    )


def _eval_ema_score_leader(
    *,
    symbol: str,
    segment: str,
    style: StyleProfile,
    direction: str,
    exec_df: pd.DataFrame,
    monthly_df: pd.DataFrame | None,
    weekly_df: pd.DataFrame | None,
    daily_df: pd.DataFrame | None,
    ca_warning: dict[str, object] | None,
    tick_size: float = 0.05,
) -> dict[str, Any]:
    closed = _closed_only(exec_df)
    if closed.empty:
        return _base_row(
            symbol=symbol,
            segment=segment,
            strategy_key="ema_score_leader",
            style=style,
            direction=direction,
            status="REJECTED",
            rejection_reason="EMPTY_DATA",
            tf_score=0,
            adx_val=None,
            rsi_val=None,
            atr_val=None,
            obv_status="PASS_INSUFFICIENT_HISTORY",
            pa_tag="NONE",
            entry_px=None,
            sl_px=None,
            target_px=None,
            bar_close_iso="",
            is_confirmed=False,
            ca_warning=ca_warning,
        )

    bar_close_ts = _utc_bar_close(closed)
    # P0-3 / BUG-06: Symmetric directional 3-TF EMA scoring
    score_res = compute_directional_3tf_ema_score(
        direction=direction,
        as_of_close_time=bar_close_ts,
        monthly_df=monthly_df,
        weekly_df=weekly_df,
        daily_df=daily_df,
    )
    tf_score = score_res.score
    if len(closed) >= 28:
        adx_df_ema = adx_dmi(closed, 14)
        adx_v: float | None = float(adx_df_ema["adx"].iloc[-1])
        pdi_ema: float | None = float(adx_df_ema["plus_di"].iloc[-1])
        mdi_ema: float | None = float(adx_df_ema["minus_di"].iloc[-1])
    else:
        adx_v, pdi_ema, mdi_ema = None, None, None
    rsi_v = float(rsi(closed["close"], 5).iloc[-1]) if len(closed) >= 10 else None
    atr_v = float(atr(closed, 14).iloc[-1]) if len(closed) >= 15 else None
    obv_ok, obv_status = check_obv_divergence(closed, direction=direction)
    close_px = float(closed["close"].iloc[-1])
    entry = round_to_tick(close_px, tick_size)
    if atr_v is not None and np.isfinite(atr_v) and atr_v > 0:
        sl: float | None = (
            round_to_tick(close_px - 2.0 * atr_v, tick_size)
            if direction == "LONG"
            else round_to_tick(close_px + 2.0 * atr_v, tick_size)
        )
        tgt: float | None = (
            round_to_tick(close_px + 3.0 * atr_v, tick_size)
            if direction == "LONG"
            else round_to_tick(close_px - 3.0 * atr_v, tick_size)
        )
    else:
        sl = None
        tgt = None

    month_gate_label = (
        "MONTHLY_EMA_NOT_BEARISH" if direction == "SHORT" else "MONTHLY_EMA_NOT_BULLISH"
    )
    if tf_score == 3 and obv_ok and adx_v is not None and adx_v > 25.0:
        status, reason, confirmed = "SIGNAL_FIRED", None, True
    elif tf_score == 3 and obv_ok:
        status, reason, confirmed = "PULLBACK_READY", "SCORE_3_WAIT_ADX_25", False
    elif tf_score in (1, 2) and score_res.monthly_bullish:
        status, reason, confirmed = "WATCHING", "CASH_ONLY_MONTHLY_OK", False
    elif tf_score in (1, 2) and not score_res.monthly_bullish:
        status, reason, confirmed = "REJECTED", month_gate_label, False
    else:
        status, reason, confirmed = "REJECTED", "EXCLUDED_SCORE_0", False

    return _base_row(
        symbol=symbol,
        segment=segment,
        strategy_key="ema_score_leader",
        style=style,
        direction=direction,
        status=status,
        rejection_reason=reason,
        tf_score=tf_score,
        adx_val=adx_v,
        plus_di=pdi_ema,
        minus_di=mdi_ema,
        rsi_val=rsi_v,
        atr_val=atr_v,
        obv_status=obv_status,
        pa_tag=f"SCORE_{tf_score}_{score_res.routing}",
        entry_px=entry,
        sl_px=sl,
        target_px=tgt,
        bar_close_iso=bar_close_ts.isoformat(),
        is_confirmed=confirmed,
        ca_warning=ca_warning,
        rank_audit=[
            {
                "rank": "R1",
                "label": "3-TF EMA Score",
                "passed": tf_score == 3,
                "detail": (
                    f"M={score_res.monthly_bullish} W={score_res.weekly_bullish} "
                    f"D={score_res.daily_bullish}"
                ),
            },
            {
                "rank": "R2",
                "label": "ADX > 25",
                "passed": adx_v is not None and adx_v > 25.0,
                "detail": f"ADX={adx_v:.1f}" if adx_v is not None else "N/A",
            },
            {
                "rank": "R3",
                "label": "ATR Levels",
                "passed": atr_v is not None and atr_v > 0,
                "detail": f"ATR={atr_v:.2f}" if atr_v is not None else "N/A",
            },
            {
                "rank": "R4",
                "label": "OBV Filter",
                "passed": obv_ok,
                "detail": obv_status,
            },
            {
                "rank": "R5",
                "label": "Routing Gate",
                "passed": tf_score == 3,
                "detail": score_res.routing,
            },
        ],
    )


def _enrich_v22_badges(
    row: dict[str, Any],
    *,
    exec_df: pd.DataFrame,
    daily_df: pd.DataFrame | None = None,
    weekly_df: pd.DataFrame | None = None,
    is_daily_exec: bool = False,
    direction: str,
    tick_size: float,
    candle_confirm_mode: str = "high_break_stop",
    precomputed_divs: dict[str, str] | None = None,
    precomputed_pa: dict[tuple[int, str, str], Any] | None = None,
) -> dict[str, Any]:
    """Attach ranked V2.2a Candle Pattern & Universal V2.3 Dual-TF RSI(14) Divergence."""
    if not row.get("pattern_badge"):
        pa_key = (id(exec_df), direction, candle_confirm_mode)
        pa_v22 = precomputed_pa.get(pa_key) if precomputed_pa is not None else None
        if pa_v22 is None:
            pa_v22 = evaluate_price_action(
                exec_df,
                direction=direction,
                candle_confirm_mode=candle_confirm_mode,  # type: ignore[arg-type]
                tick_size=tick_size,
                ranked_v22=True,
            )
            if precomputed_pa is not None:
                precomputed_pa[pa_key] = pa_v22
        if pa_v22.pattern_tier is not None:
            row["pattern_tier"] = pa_v22.pattern_tier
            row["needs_confirm"] = pa_v22.needs_confirm
            row["confirm_status"] = pa_v22.confirm_status
            row["confirm_level"] = pa_v22.confirm_level
            row["pattern_badge"] = format_pattern_badge(
                pa_v22.tag,
                pa_v22.pattern_tier,
                pa_v22.confirm_status,
                pa_v22.confirm_level,
                direction=direction,
            )

    def _cached_div(tf_key: str, frame: pd.DataFrame | None) -> str:
        if frame is None or frame.empty:
            return "NONE"
        if precomputed_divs is not None and tf_key in precomputed_divs:
            return precomputed_divs[tf_key]
        tag = str(detect_rsi_divergences(frame, rsi_period=14).latest_tag)
        if precomputed_divs is not None:
            precomputed_divs[tf_key] = tag
        return tag

    daily_src = (
        daily_df
        if daily_df is not None and not daily_df.empty
        else (exec_df if is_daily_exec else None)
    )
    if is_daily_exec or (daily_df is not None and daily_df is exec_df):
        weekly_div = _cached_div("1W", weekly_df)
        daily_div = _cached_div("1D", daily_src)
        hourly_div = "NONE"
        udiv = classify_universal_divergence(
            direction=direction,
            htf_div=weekly_div,
            ltf_div=daily_div,
            htf_label="1W",
            ltf_label="1D",
        )
    else:
        weekly_div = "NONE"
        hourly_div = _cached_div("1H", exec_df)
        daily_div = _cached_div("1D", daily_src)
        udiv = classify_universal_divergence(
            direction=direction,
            htf_div=daily_div,
            ltf_div=hourly_div,
            htf_label="1D",
            ltf_label="1H",
        )

    row["rsi_div_hourly"] = hourly_div
    row["rsi_div_daily"] = daily_div
    row["rsi_div_weekly"] = weekly_div
    row["rsi_div_tag"] = udiv.primary_tag
    row["divergence_priority"] = udiv.divergence_priority
    row["divergence_suggestion"] = udiv.divergence_suggestion
    row["divergence_note"] = udiv.divergence_note
    return row


def _eval_gfs_scanner(
    *,
    strategy_key: str,
    symbol: str,
    segment: str,
    style: StyleProfile,
    direction: str,
    daily_df: pd.DataFrame | None,
    weekly_df: pd.DataFrame | None,
    monthly_df: pd.DataFrame | None,
    ca_warning: dict[str, Any] | None,
    tick_size: float,
    sahil_params: SahilParams | None,
    nifty_regime_arrays: RegimeArrays | None,
    precomputed_divs: dict[str, str] | None = None,
) -> dict[str, Any]:
    cfg = sahil_params or GFS_DEFAULT_PARAMS
    ev = evaluate_gfs_latest(
        strategy_key=strategy_key,
        direction=direction,
        daily_df=daily_df,
        weekly_df=weekly_df,
        monthly_df=monthly_df,
        tick_size=tick_size,
        params=cfg,
    )
    bar_ts_iso = ""
    d_rsi_val = ev.daily_rsi14
    d_atr_val: float | None = None
    d_div_tag = "NONE"
    w_div_tag = "NONE"
    if daily_df is not None and not daily_df.empty:
        closed_d = (
            daily_df[daily_df["is_closed"].astype(bool)]
            if "is_closed" in daily_df.columns
            else daily_df
        )
        if not closed_d.empty:
            # AUDIT22-02: Sort ascending by bar_close_time before .iloc[-1], ATR, and divergence.
            closed_d = closed_d.sort_values("bar_close_time").reset_index(drop=True)
            last_ts = closed_d["bar_close_time"].iloc[-1]
            bar_ts_iso = pd.to_datetime(last_ts, utc=True).isoformat()
            atr_s = atr(closed_d, 5)
            if not atr_s.empty and np.isfinite(float(atr_s.iloc[-1])):
                d_atr_val = round(float(atr_s.iloc[-1]), 2)
            if precomputed_divs is not None and "1D" in precomputed_divs:
                d_div_tag = precomputed_divs["1D"]
            else:
                d_div_tag = str(detect_rsi_divergences(closed_d, rsi_period=14).latest_tag)
                if precomputed_divs is not None:
                    precomputed_divs["1D"] = d_div_tag
    if weekly_df is not None and not weekly_df.empty:
        closed_w = (
            weekly_df[weekly_df["is_closed"].astype(bool)]
            if "is_closed" in weekly_df.columns
            else weekly_df
        )
        if not closed_w.empty:
            closed_w = closed_w.sort_values("bar_close_time").reset_index(drop=True)
            full_w_len = len(closed_w)
            if bar_ts_iso:
                cutoff_ts = pd.to_datetime(bar_ts_iso, utc=True)
                closed_w = closed_w.loc[
                    pd.to_datetime(closed_w["bar_close_time"], utc=True) <= cutoff_ts
                ]
            if not closed_w.empty:
                if (
                    len(closed_w) == full_w_len
                    and precomputed_divs is not None
                    and "1W" in precomputed_divs
                ):
                    w_div_tag = precomputed_divs["1W"]
                else:
                    w_div_tag = str(detect_rsi_divergences(closed_w, rsi_period=14).latest_tag)
                    if len(closed_w) == full_w_len and precomputed_divs is not None:
                        precomputed_divs["1W"] = w_div_tag

    status = ev.status
    rejection = ev.rejection_reason
    regime_status = "BYPASSED"
    regime_mode = resolve_regime_gate_mode(cfg)
    if regime_mode != "off" and bar_ts_iso:
        ts_ns = int(pd.to_datetime(bar_ts_iso, utc=True).as_unit("ns").value)
        reg_ok, reg_reason = evaluate_regime_at(
            ts_ns, nifty_regime_arrays, direction, mode=regime_mode
        )
        regime_status = reg_reason
        if status == "SIGNAL_FIRED" and not reg_ok:
            status = "REJECTED"
            rejection = reg_reason

    is_opp_div, _ = compute_divergence_alignment(
        direction=direction,
        daily_div=d_div_tag,
        hourly_div="NONE",
    )
    if status == "SIGNAL_FIRED" and cfg.block_opposing_divergence and is_opp_div:
        status = "REJECTED"
        rejection = f"OPPOSING_DIV_{d_div_tag}"

    udiv = classify_universal_divergence(
        direction=direction,
        htf_div=w_div_tag,
        ltf_div=d_div_tag,
        htf_label="1W",
        ltf_label="1D",
    )

    badge_note = format_pattern_badge(
        ev.price_action_tag,
        ev.pattern_tier or None,
        ev.confirm_status,
        ev.confirm_level,
        direction=direction,
    )
    rsi_note = (
        f"1M:{ev.monthly_rsi14 if ev.monthly_rsi14 is not None else '—'} "
        f"/ 1W:{ev.weekly_rsi14 if ev.weekly_rsi14 is not None else '—'} "
        f"/ 1D:{ev.daily_rsi14 if ev.daily_rsi14 is not None else '—'}"
    )
    row = _base_row(
        symbol=symbol,
        segment=segment,
        strategy_key=strategy_key,
        style=style,
        direction=direction,
        status=status,
        rejection_reason=rejection,
        tf_score=ev.tf_score,
        adx_val=None,
        rsi_val=d_rsi_val,
        atr_val=d_atr_val,
        obv_status=ev.obv_status,
        pa_tag=ev.price_action_tag,
        entry_px=ev.entry_price,
        sl_px=ev.stop_loss,
        target_px=ev.lot1_target,
        bar_close_iso=bar_ts_iso,
        is_confirmed=(status == "SIGNAL_FIRED"),
        ca_warning=ca_warning,
        pattern_tier=ev.pattern_tier or None,
        needs_confirm=(ev.confirm_status == "HIGH_BREAK_STOP"),
        confirm_status=ev.confirm_status,
        confirm_level=ev.confirm_level,
        rsi_div_tag=udiv.primary_tag,
        rsi_div_daily=d_div_tag,
        rsi_div_hourly="NONE",
        divergence_priority=udiv.divergence_priority,
        regime_status=regime_status,
        sl_mode="daily_swing_low",
        runner_trail_mode=cfg.runner_trail_mode,
    )
    row["monthly_rsi14"] = ev.monthly_rsi14
    row["weekly_rsi14"] = ev.weekly_rsi14
    row["daily_rsi14"] = ev.daily_rsi14
    row["daily_ema20"] = ev.daily_ema20
    row["rsi_div_weekly"] = w_div_tag
    row["divergence_suggestion"] = udiv.divergence_suggestion
    row["divergence_note"] = udiv.divergence_note
    row["gfs_rsi_summary"] = rsi_note
    row["pattern_badge"] = f"{badge_note} • {rsi_note}"
    row["r2_trigger_tag"] = ev.r2_trigger_tag
    return row


def evaluate_scanner_strategy(
    *,
    strategy_key: str,
    symbol: str,
    segment: str,
    style: StyleProfile,
    direction: str,
    trend_df: pd.DataFrame,
    momentum_df: pd.DataFrame,
    exec_df: pd.DataFrame,
    monthly_df: pd.DataFrame | None = None,
    weekly_df: pd.DataFrame | None = None,
    daily_df: pd.DataFrame | None = None,
    ca_warning: dict[str, object] | None = None,
    tick_size: float = 0.05,
    sahil_params: SahilParams | None = None,
    nifty_daily_df: pd.DataFrame | None = None,
    nifty_regime_arrays: RegimeArrays | None = None,
    precomputed_divs: dict[str, str] | None = None,
    precomputed_pa: dict[tuple[int, str, str], Any] | None = None,
) -> dict[str, Any]:
    """Dispatch scan evaluation to the requested strategy key in SCANNER_CATALOG."""
    daily_exec_src = daily_df if daily_df is not None and not daily_df.empty else exec_df
    if strategy_key == "adx_3atr_swing":
        row = _eval_adx_3atr(
            symbol=symbol,
            segment=segment,
            style=style,
            direction=direction,
            exec_df=daily_exec_src,
            monthly_df=monthly_df,
            weekly_df=weekly_df,
            daily_df=daily_df,
            ca_warning=ca_warning,
            tick_size=tick_size,
        )
        return _enrich_v22_badges(
            row,
            exec_df=daily_exec_src,
            daily_df=daily_exec_src,
            weekly_df=weekly_df,
            is_daily_exec=True,
            direction=direction,
            tick_size=tick_size,
            precomputed_divs=precomputed_divs,
            precomputed_pa=precomputed_pa,
        )
    if strategy_key == "mod_bb_pullback":
        row = _eval_mod_bb_pullback(
            symbol=symbol,
            segment=segment,
            style=style,
            direction=direction,
            exec_df=daily_exec_src,
            monthly_df=monthly_df,
            weekly_df=weekly_df,
            daily_df=daily_df,
            ca_warning=ca_warning,
            tick_size=tick_size,
        )
        return _enrich_v22_badges(
            row,
            exec_df=daily_exec_src,
            daily_df=daily_exec_src,
            weekly_df=weekly_df,
            is_daily_exec=True,
            direction=direction,
            tick_size=tick_size,
            precomputed_divs=precomputed_divs,
            precomputed_pa=precomputed_pa,
        )
    if strategy_key == "range_retest":
        row = _eval_range_retest(
            symbol=symbol,
            segment=segment,
            style=style,
            direction=direction,
            exec_df=daily_exec_src,
            monthly_df=monthly_df,
            weekly_df=weekly_df,
            daily_df=daily_df,
            ca_warning=ca_warning,
            tick_size=tick_size,
        )
        return _enrich_v22_badges(
            row,
            exec_df=daily_exec_src,
            daily_df=daily_exec_src,
            weekly_df=weekly_df,
            is_daily_exec=True,
            direction=direction,
            tick_size=tick_size,
            precomputed_divs=precomputed_divs,
            precomputed_pa=precomputed_pa,
        )
    if strategy_key == "ema_score_leader":
        row = _eval_ema_score_leader(
            symbol=symbol,
            segment=segment,
            style=style,
            direction=direction,
            exec_df=daily_exec_src,
            monthly_df=monthly_df,
            weekly_df=weekly_df,
            daily_df=daily_df,
            ca_warning=ca_warning,
            tick_size=tick_size,
        )
        return _enrich_v22_badges(
            row,
            exec_df=daily_exec_src,
            daily_df=daily_exec_src,
            weekly_df=weekly_df,
            is_daily_exec=True,
            direction=direction,
            tick_size=tick_size,
            precomputed_divs=precomputed_divs,
            precomputed_pa=precomputed_pa,
        )

    if strategy_key in GFS_STRATEGY_KEYS:
        return _eval_gfs_scanner(
            strategy_key=strategy_key,
            symbol=symbol,
            segment=segment,
            style=style,
            direction=direction,
            daily_df=daily_df if daily_df is not None and not daily_df.empty else exec_df,
            weekly_df=weekly_df,
            monthly_df=monthly_df,
            ca_warning=ca_warning,
            tick_size=tick_size,
            sahil_params=sahil_params,
            nifty_regime_arrays=nifty_regime_arrays,
            precomputed_divs=precomputed_divs,
        )

    # Core MTF strategy: sahil_5param (exact V2.1) or master_mtf_custom (V2.2a)
    is_custom = strategy_key == "master_mtf_custom"
    eff_params = (
        sahil_params
        if sahil_params is not None
        else (MASTER_CUSTOM_DEFAULT_PARAMS if is_custom else None)
    )
    strat = Sahil5ParamStrategy(strategy_key=strategy_key, params=eff_params)
    sig = strat.evaluate(
        symbol=symbol,
        segment=segment,
        style=style,
        direction=direction,
        trend_df=trend_df,
        momentum_df=momentum_df,
        exec_df=exec_df,
        monthly_df=monthly_df,
        weekly_df=weekly_df,
        daily_df=daily_df,
        tick_size=tick_size,
        nifty_daily_df=nifty_daily_df,
        nifty_regime_arrays=nifty_regime_arrays,
    )
    opt_alert = (
        {
            "adx_14": sig.options_regime_alert.adx_14,
            "regime_label": sig.options_regime_alert.regime_label,
            "banner_text": sig.options_regime_alert.banner_text,
        }
        if sig.options_regime_alert
        else None
    )
    r1_blocks = (
        "INSUFFICIENT_TREND_BARS",
        "ADX_BELOW_20_NO_TREND",
        "ADX_WATCHLIST_20_25",
        "DI_DIRECTION_MISMATCH",
        "ADX_ABOVE_75_EXHAUSTION",
    )
    r2_blocks = (
        "INSUFFICIENT_MOMENTUM_BARS",
        "OVERBOUGHT_RSI_GT_70",
        "OVERSOLD_RSI_LT_30",
        "NO_PULLBACK_EXHAUSTION",
        "NO_THROWBACK_EXHAUSTION",
    )
    r1_ok = (
        sig.adx_14 is not None
        and sig.adx_14 > 25.0
        and sig.rejection_reason not in r1_blocks
    )
    r2_ok = r1_ok and sig.rejection_reason not in r2_blocks
    r3_ok = sig.entry_price is not None and sig.stop_loss is not None
    r4_ok = sig.obv_status.startswith("PASS")
    r5_ok = sig.status == "SIGNAL_FIRED"
    r1_detail = (
        f"ADX={sig.adx_14:.1f}"
        if sig.adx_14 is not None
        else (sig.rejection_reason or "WAIT")
    )
    r2_detail = (
        f"RSI(5)={sig.rsi_5:.1f}"
        if sig.rsi_5 is not None
        else (sig.rejection_reason or "WAIT")
    )
    r3_detail = f"ATR={sig.atr_value:.2f}" if sig.atr_value is not None else "N/A"
    row = _base_row(
        symbol=sig.symbol,
        segment=sig.segment,
        strategy_key=strategy_key,
        style=sig.style_profile,
        direction=sig.direction,
        status=sig.status,
        rejection_reason=sig.rejection_reason,
        tf_score=sig.tf_score,
        adx_val=sig.adx_14,
        plus_di=sig.plus_di,
        minus_di=sig.minus_di,
        rsi_val=sig.rsi_5,
        atr_val=sig.atr_value,
        obv_status=sig.obv_status,
        pa_tag=sig.price_action_tag,
        entry_px=sig.entry_price,
        sl_px=sig.stop_loss,
        target_px=sig.lot1_target,
        bar_close_iso=sig.bar_close_time_utc.isoformat(),
        is_confirmed=sig.is_confirmed_entry,
        ca_warning=ca_warning,
        rank_audit=[
            {"rank": "R1", "label": "Trend", "passed": r1_ok, "detail": r1_detail},
            {"rank": "R2", "label": "Pullback", "passed": r2_ok, "detail": r2_detail},
            {"rank": "R3", "label": "ATR/Swing SL", "passed": r3_ok, "detail": r3_detail},
            {"rank": "R4", "label": "OBV", "passed": r4_ok, "detail": sig.obv_status},
            {
                "rank": "R5",
                "label": "Price Action",
                "passed": r5_ok,
                "detail": f"{sig.price_action_tag} ({sig.fib_zone})",
            },
        ],
        bar_state=sig.bar_state,
        options_alert=opt_alert,
        pattern_tier=sig.pattern_tier,
        needs_confirm=sig.needs_confirm,
        confirm_status=sig.confirm_status,
        confirm_level=sig.confirm_level,
        rsi_div_tag=sig.rsi_div_tag,
        rsi_div_daily=sig.rsi_div_daily,
        rsi_div_hourly=sig.rsi_div_hourly,
        divergence_priority=sig.divergence_priority,
        regime_status=sig.regime_status,
        sl_mode=sig.sl_mode,
        runner_trail_mode=sig.runner_trail_mode,
    )
    core_is_daily = style in (StyleProfile.POSITIONAL, StyleProfile.TREND_INVEST)
    row = _enrich_v22_badges(
        row,
        exec_df=exec_df,
        daily_df=daily_df,
        weekly_df=weekly_df,
        is_daily_exec=core_is_daily,
        direction=direction,
        tick_size=tick_size,
        precomputed_divs=precomputed_divs,
        precomputed_pa=precomputed_pa,
    )
    return row
