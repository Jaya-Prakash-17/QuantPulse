"""Interactive Trade Decision Advisor / Setup Evaluator (QuantPulse V2.3).

Single Responsibility (`AGENT-013`):
Reuses QuantPulse's canonical strategy evaluation (`evaluate_scanner_strategy`),
NIFTY 50 regime gate, universal dual-TF RSI(14) divergence classifier, official
NSE F&O lot sizes, and 13-tier Risk Matrix position sizing (`calculate_position_size`)
to deliver an instant, strategy-grounded 4-state verdict:
- ``ENTER_CONFIRMED``
- ``WAIT_FOR_CONFIRMATION``
- ``ADD_TO_WATCHLIST``
- ``IGNORE_AVOID``
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any, Literal

import pandas as pd

from backend.app.indicators.divergence import classify_universal_divergence
from backend.app.risk.matrix import RiskCapitalMode, compute_one_r, resolve_risk_tier
from backend.app.risk.nse_margin import resolve_symbol_margin_rate
from backend.app.risk.sizer import calculate_position_size
from backend.app.storage.parquet_store import SCREENER_TAIL_ROWS, read_candles
from backend.app.strategy.gfs_strategy import GFS_DEFAULT_PARAMS, GFS_STRATEGY_KEYS
from backend.app.strategy.regime_gate import (
    RegimeArrays,
    load_nifty_daily_regime_df,
    precompute_regime_arrays,
)
from backend.app.strategy.registry import (
    AUDIT_TIER_RANK,
    STRATEGY_AUDIT_BENCHMARKS_2020_2026,
    build_audit_default_params,
)
from backend.app.strategy.sahil_5param import (
    MASTER_CUSTOM_DEFAULT_PARAMS,
    STYLE_MATRIX,
    SahilParams,
    StyleProfile,
    compute_divergence_alignment,
    resolve_regime_gate_mode,
)
from backend.app.strategy.swing_scanners import (
    SCANNER_CATALOG,
    evaluate_scanner_strategy,
)
from backend.data.fno_lots import resolve_contract_lot_size

Verdict = Literal[
    "ENTER_CONFIRMED",
    "WAIT_FOR_CONFIRMATION",
    "ADD_TO_WATCHLIST",
    "IGNORE_AVOID",
]

_VERDICT_RANK: dict[Verdict, int] = {
    "ENTER_CONFIRMED": 0,
    "WAIT_FOR_CONFIRMATION": 1,
    "ADD_TO_WATCHLIST": 2,
    "IGNORE_AVOID": 3,
}

_VERDICT_LABELS: dict[Verdict, str] = {
    "ENTER_CONFIRMED": "ENTER / CONFIRMED",
    "WAIT_FOR_CONFIRMATION": "WAIT FOR CONFIRMATION",
    "ADD_TO_WATCHLIST": "ADD TO WATCHLIST",
    "IGNORE_AVOID": "IGNORE / AVOID",
}

_STRATEGY_LABELS: dict[str, str] = {m.key: m.label for m in SCANNER_CATALOG}

_HARD_FAIL_REASONS: frozenset[str] = frozenset(
    {
        "MISSING_DAILY_DATA",
        "GFS_WARMUP_OR_MISSING_HTF",
        "GFS_WARMUP_DAILY_RSI",
        "GFS_WARMUP_EMA20",
        "GFS_MONTHLY_RSI_FAIL",
        "GFS_WEEKLY_RSI_FAIL",
        "NIFTY_NOT_IN_EXPANSION",
        "NIFTY_NOT_IN_DOWNTREND",
        "NIFTY_BELOW_EMA50_OR_200",
        "NIFTY_ABOVE_EMA50_OR_200",
        "SL_TOO_WIDE_EXCEEDS_MAX_PCT",
        "SL_TOO_TIGHT_BELOW_MIN_PCT",
        "INSUFFICIENT_TREND_BARS",
        "ADX_BELOW_20_NO_TREND",
        "ADX_ABOVE_75_EXHAUSTION",
        "DI_DIRECTION_MISMATCH",
        "MISSING_HTF_DATA",
        "MISSING_LEVELS_GUARD",
    }
)


ADVISOR_MASTER_CUSTOM_DEFAULT_PARAMS = replace(
    MASTER_CUSTOM_DEFAULT_PARAMS,
    min_sl_pct=3.0,
    max_sl_pct=8.0,
    candle_tier_filter="TIER_1",
    runner_trail_mode="daily_swing_low",
    skip_last_15m_entries=True,
    skip_midday_chop=True,
    regime_gate_enabled=True,
    regime_gate_mode="ema_20_50_200",
    block_opposing_divergence=True,
    use_ranked_patterns=True,
)


def resolve_default_advisor_params(
    strategy_key: str,
    override: SahilParams | None = None,
) -> SahilParams:
    """Resolve canonical default strategy params matching Backtest & Screener."""
    if override is not None:
        return override
    if strategy_key in GFS_STRATEGY_KEYS:
        return GFS_DEFAULT_PARAMS
    if strategy_key == "master_mtf_custom":
        return ADVISOR_MASTER_CUSTOM_DEFAULT_PARAMS
    return SahilParams()


def _load_advisor_frames(
    exchange: str,
    segment: str,
    symbol: str,
    strategy_key: str,
    style: StyleProfile,
) -> tuple[
    pd.DataFrame,
    pd.DataFrame,
    pd.DataFrame,
    pd.DataFrame | None,
    pd.DataFrame | None,
    pd.DataFrame | None,
    str,
]:
    """Load strictly closed Parquet frames required by the chosen strategy + style."""
    def _read(iv: str) -> pd.DataFrame:
        return read_candles(exchange, segment, iv, symbol, tail_rows=SCREENER_TAIL_ROWS.get(iv))

    if strategy_key in GFS_STRATEGY_KEYS:
        daily_df = _read("1D")
        weekly_df = _read("1W")
        monthly_df = _read("1M")
        return (
            daily_df,
            daily_df,
            daily_df,
            monthly_df if not monthly_df.empty else None,
            weekly_df if not weekly_df.empty else None,
            daily_df if not daily_df.empty else None,
            "GFS_1M_1W_1D",
        )

    is_daily_scanner = strategy_key in (
        "adx_3atr_swing",
        "mod_bb_pullback",
        "range_retest",
        "ema_score_leader",
    )
    if is_daily_scanner:
        daily_df = _read("1D")
        weekly_df = _read("1W")
        monthly_df = _read("1M")
        return (
            daily_df,
            daily_df,
            daily_df,
            monthly_df if not monthly_df.empty else None,
            weekly_df if not weekly_df.empty else None,
            daily_df if not daily_df.empty else None,
            "DAILY_EXEC",
        )

    tf = STYLE_MATRIX[style]
    exec_df = _read(tf.exec_tf)
    eod_fallback = False
    if exec_df.empty and tf.exec_tf != "1D":
        daily_fb = _read("1D")
        if not daily_fb.empty:
            exec_df = daily_fb
            eod_fallback = True
    daily_df = exec_df if tf.exec_tf == "1D" or eod_fallback else _read("1D")
    weekly_df = _read("1W")
    monthly_df = (
        _read("1M")
        if style == StyleProfile.TREND_INVEST or tf.trend_tf == "1M"
        else pd.DataFrame()
    )
    if eod_fallback:
        mom_df = exec_df
        trend_df = weekly_df if not weekly_df.empty else exec_df
        data_mode = "POSITIONAL_EOD_FALLBACK"
    else:
        mom_df = (
            exec_df
            if tf.momentum_tf == tf.exec_tf
            else (
                daily_df
                if tf.momentum_tf == "1D"
                else (weekly_df if tf.momentum_tf == "1W" else _read(tf.momentum_tf))
            )
        )
        trend_df = (
            mom_df
            if tf.trend_tf == tf.momentum_tf
            else (
                daily_df
                if tf.trend_tf == "1D"
                else (
                    weekly_df
                    if tf.trend_tf == "1W"
                    else (monthly_df if tf.trend_tf == "1M" else _read(tf.trend_tf))
                )
            )
        )
        data_mode = f"MTF_{tf.exec_tf}_EXEC"
    if mom_df.empty:
        mom_df = exec_df
    if trend_df.empty:
        trend_df = mom_df
    return (
        trend_df,
        mom_df,
        exec_df,
        monthly_df if not monthly_df.empty else None,
        weekly_df if not weekly_df.empty else None,
        daily_df if not daily_df.empty else None,
        data_mode,
    )


def _lot2_trail_description(strategy_key: str, cfg: SahilParams) -> str:
    if strategy_key in GFS_STRATEGY_KEYS or cfg.runner_trail_mode == "daily_swing_low":
        return "5-Bar Daily Swing Low/High (Breakeven armed after Lot 1)"
    return "ATR(5) Pivotal Stop with Daily ATR(5) floor (Breakeven armed after Lot 1)"


def _build_rule_checks(
    *,
    strategy_key: str,
    direction: str,
    row: dict[str, Any],
    cfg: SahilParams,
    sl_pct: float | None,
    udiv_dict: dict[str, Any],
    is_opposing_for_block: bool | None = None,
) -> list[dict[str, str]]:
    """Return ordered, strategy-specific PASS / WAIT / FAIL / INFO audit items."""
    checks: list[dict[str, str]] = []
    reason = str(row.get("rejection_reason") or "")
    obv = str(row.get("obv_status") or "SKIP")
    regime_st = str(row.get("regime_status") or "BYPASSED")
    regime_mode = resolve_regime_gate_mode(cfg)

    if strategy_key in GFS_STRATEGY_KEYS:
        m_rsi = row.get("monthly_rsi14")
        w_rsi = row.get("weekly_rsi14")
        d_rsi = row.get("daily_rsi14")
        d_ema20 = row.get("daily_ema20")
        m_txt = f"{float(m_rsi):.2f}" if isinstance(m_rsi, int | float) else "—"
        w_txt = f"{float(w_rsi):.2f}" if isinstance(w_rsi, int | float) else "—"
        d_txt = f"{float(d_rsi):.2f}" if isinstance(d_rsi, int | float) else "—"
        thresh = "> 60" if direction == "LONG" else "< 40"
        m_pass = (
            isinstance(m_rsi, int | float)
            and ((m_rsi > 60.0) if direction == "LONG" else (m_rsi < 40.0))
        )
        w_pass = (
            isinstance(w_rsi, int | float)
            and ((w_rsi > 60.0) if direction == "LONG" else (w_rsi < 40.0))
        )
        checks.append(
            {
                "rule_id": "gfs_monthly",
                "rule_name": f"Grandfather (1M RSI {thresh})",
                "status": "PASS" if m_pass else "FAIL",
                "observed_value": f"1M RSI(14): {m_txt}",
                "reason": (
                    "Structural HTF momentum aligned."
                    if m_pass
                    else f"Monthly RSI(14) must be {thresh}."
                ),
            }
        )
        checks.append(
            {
                "rule_id": "gfs_weekly",
                "rule_name": f"Father (1W RSI {thresh})",
                "status": "PASS" if w_pass else "FAIL",
                "observed_value": f"1W RSI(14): {w_txt}",
                "reason": (
                    "Intermediate momentum aligned."
                    if w_pass
                    else f"Weekly RSI(14) must be {thresh}."
                ),
            }
        )
        if strategy_key == "gfs_standard":
            zone_lbl = "RSI 40 Pullback" if direction == "LONG" else "RSI 60 Throwback"
            son_observed = f"1D RSI(14): {d_txt}"
        else:
            zone_lbl = (
                "RSI 60 Breakout (<=75)"
                if direction == "LONG"
                else "RSI 40 Breakdown (>=25)"
            )
            son_observed = (
                f"1D RSI(14): {d_txt} | 1D EMA(20): ₹{float(d_ema20):,.2f}"
                if isinstance(d_ema20, int | float)
                else f"1D RSI(14): {d_txt}"
            )
        son_ok = row.get("status") == "SIGNAL_FIRED" or reason in (
            "OBV_REJECT_BEARISH_DIV",
            "OBV_REJECT_BULLISH_DIV",
            "SL_TOO_WIDE_EXCEEDS_MAX_PCT",
            "SL_TOO_TIGHT_BELOW_MIN_PCT",
        ) or reason.startswith(("NIFTY_", "OPPOSING_DIV_"))
        son_wait = reason in (
            "GFS_STD_WAIT_RSI40_ZONE",
            "GFS_STD_WAIT_RSI60_ZONE",
            "GFS_ADV_WAIT_RSI60_CROSS",
            "GFS_ADV_WAIT_RSI40_CROSS",
            "GFS_ADV_OVEREXTENDED_GT_75",
            "GFS_ADV_OVEREXTENDED_LT_25",
        )
        checks.append(
            {
                "rule_id": "gfs_daily",
                "rule_name": f"Son (1D {zone_lbl})",
                "status": (
                    "PASS"
                    if (m_pass and w_pass and son_ok)
                    else ("WAIT" if son_wait else "FAIL")
                ),
                "observed_value": son_observed,
                "reason": (
                    str(row.get("r2_trigger_tag") or "Triggered")
                    if son_ok and m_pass and w_pass
                    else (reason or "Waiting for Daily RSI trigger zone.")
                ),
            }
        )
    elif strategy_key in ("sahil_5param", "master_mtf_custom"):
        audit_items = list(row.get("rank_audit") or [])
        for idx, item in enumerate(audit_items):
            passed = bool(item.get("passed"))
            label = str(item.get("label") or item.get("rank") or f"Rule {idx + 1}")
            detail = str(item.get("detail") or "")
            st = (
                "PASS"
                if passed
                else (
                    "WAIT"
                    if label == "Price Action" and row.get("status") == "PULLBACK_READY"
                    else "FAIL"
                )
            )
            checks.append(
                {
                    "rule_id": str(item.get("rank") or f"r{idx + 1}").lower(),
                    "rule_name": f"{item.get('rank', '')} {label}".strip(),
                    "status": st,
                    "observed_value": detail,
                    "reason": (
                        f"{label} rule satisfied."
                        if passed
                        else (reason or f"{label} condition not met yet.")
                    ),
                }
            )
    else:
        tf_s = int(row.get("tf_score") or 0)
        adx_v = row.get("adx_14")
        checks.append(
            {
                "rule_id": "scanner_setup",
                "rule_name": f"{_STRATEGY_LABELS.get(strategy_key, strategy_key)} Trigger",
                "status": (
                    "PASS"
                    if row.get("status") == "SIGNAL_FIRED"
                    else ("WAIT" if row.get("status") in ("WATCHING", "PULLBACK_READY") else "FAIL")
                ),
                "observed_value": (
                    f"TF Score: {tf_s}/3"
                    + (f" | ADX(14): {adx_v:.1f}" if isinstance(adx_v, int | float) else "")
                ),
                "reason": (
                    str(row.get("price_action_tag") or "Signal confirmed")
                    if row.get("status") == "SIGNAL_FIRED"
                    else (reason or "Setup condition pending.")
                ),
            }
        )

    # Shared Regime Gate Check
    if regime_mode != "off":
        reg_fail = regime_st.startswith("NIFTY_")
        checks.append(
            {
                "rule_id": "regime_gate",
                "rule_name": f"NIFTY 50 Regime Gate ({regime_mode})",
                "status": (
                    "FAIL"
                    if reg_fail
                    else ("INFO" if regime_st == "REGIME_WARMUP_OR_UNAVAILABLE" else "PASS")
                ),
                "observed_value": regime_st,
                "reason": (
                    "Index regime blocks entries in this direction."
                    if reg_fail
                    else "NIFTY 50 daily regime permits trade direction."
                ),
            }
        )

    # Shared OBV Volume Check (avoid duplicate if already emitted inside rank_audit)
    if not any(c["rule_id"] == "r4" for c in checks):
        obv_fail = obv.startswith("REJECT")
        checks.append(
            {
                "rule_id": "obv_volume",
                "rule_name": "Closed-Bar OBV Divergence",
                "status": "FAIL" if obv_fail else ("INFO" if obv == "SKIP" else "PASS"),
                "observed_value": obv,
                "reason": (
                    "Opposing volume divergence detected on closed bars."
                    if obv_fail
                    else "No opposing OBV divergence."
                ),
            }
        )

    # SL % Bounds Check
    if sl_pct is not None and (cfg.min_sl_pct > 0.0 or cfg.max_sl_pct > 0.0):
        sl_bad = (cfg.min_sl_pct > 0.0 and sl_pct < cfg.min_sl_pct) or (
            cfg.max_sl_pct > 0.0 and sl_pct > cfg.max_sl_pct
        )
        checks.append(
            {
                "rule_id": "sl_bounds",
                "rule_name": f"SL% Bounds ({cfg.min_sl_pct:.1f}%-{cfg.max_sl_pct:.1f}%)",
                "status": "FAIL" if sl_bad else "PASS",
                "observed_value": f"SL Distance: {sl_pct:.2f}%",
                "reason": (
                    "Stop-loss width is outside allowed bounds."
                    if sl_bad
                    else "Stop-loss width is within risk bounds."
                ),
            }
        )

    # Universal RSI(14) Divergence Priority Check
    prio = int(udiv_dict["divergence_priority"])
    opp_flag = (
        bool(udiv_dict["is_opposing"])
        if is_opposing_for_block is None
        else is_opposing_for_block
    )
    div_blocked = bool(cfg.block_opposing_divergence and opp_flag)
    div_status = (
        "FAIL"
        if div_blocked
        else ("PASS" if prio > 0 else ("WAIT" if prio < 0 else "INFO"))
    )
    checks.append(
        {
            "rule_id": "rsi_divergence",
            "rule_name": "RSI(14) Divergence Priority",
            "status": div_status,
            "observed_value": (
                f"{udiv_dict['htf_label']}: {udiv_dict['htf_div']} | "
                f"{udiv_dict['ltf_label']}: {udiv_dict['ltf_div']} (Prio {prio:+d})"
            ),
            "reason": str(udiv_dict["divergence_note"]),
        }
    )
    return checks


def _decide_verdict(
    *,
    strategy_key: str,
    row: dict[str, Any],
    cfg: SahilParams,
    sl_pct: float | None,
    is_opposing_div: bool,
    udiv_primary_tag: str = "NONE",
) -> tuple[Verdict, str, str | None]:
    """Classify one direction's evaluation into the 4 canonical advisor verdicts."""
    status = str(row.get("status") or "REJECTED")
    reason = str(row.get("rejection_reason") or "")
    confirm_status = str(row.get("confirm_status") or "NONE")
    confirm_level = row.get("confirm_level")
    regime_st = str(row.get("regime_status") or "BYPASSED")
    obv = str(row.get("obv_status") or "PASS")
    tf_score = int(row.get("tf_score") or 0)
    adx_val = row.get("adx_14")
    direction = str(row.get("direction") or "LONG")

    regime_failed = regime_st.startswith("NIFTY_")
    obv_failed = obv.startswith("REJECT")
    div_hard_blocked = bool(cfg.block_opposing_divergence and is_opposing_div)
    sl_out_of_bounds = sl_pct is not None and (
        (cfg.min_sl_pct > 0.0 and sl_pct < cfg.min_sl_pct)
        or (cfg.max_sl_pct > 0.0 and sl_pct > cfg.max_sl_pct)
    )

    if (
        regime_failed
        or obv_failed
        or div_hard_blocked
        or sl_out_of_bounds
        or reason in _HARD_FAIL_REASONS
        or reason.startswith("OPPOSING_DIV_")
        or reason.startswith("OBV_")
        or status == "EXCLUDED"
    ):
        msg = reason or (
            "Regime gate blocked"
            if regime_failed
            else (
                f"Opposing RSI(14) divergence ({udiv_primary_tag})"
                if div_hard_blocked
                else "Setup disqualified"
            )
        )
        return "IGNORE_AVOID", f"Avoid {direction}: {msg}.", None

    if status == "SIGNAL_FIRED":
        needs_break = confirm_status in ("HIGH_BREAK_STOP", "LOW_BREAK_STOP") or bool(
            row.get("needs_confirm")
        )
        if needs_break and isinstance(confirm_level, int | float):
            op = ">" if direction == "LONG" else "<"
            watch = (
                f"Break {op} ₹{float(confirm_level):,.2f} within 3 closed bars "
                f"({confirm_status})."
            )
            return (
                "WAIT_FOR_CONFIRMATION",
                f"Setup ready — place stop trigger {op} ₹{float(confirm_level):,.2f} (3-bar TTL).",
                watch,
            )
        return (
            "ENTER_CONFIRMED",
            f"Confirmed {direction} setup on closed bar — ready for planned entry.",
            None,
        )

    if status == "PULLBACK_READY":
        watch = "Wait for Price Action trigger candle or reclaim close on next closed bar."
        return (
            "WAIT_FOR_CONFIRMATION",
            "HTF trend, momentum, and OBV pass — awaiting trigger candle confirmation.",
            watch,
        )

    if status == "WATCHING":
        watch = (
            "Watch for Daily RSI pullback to 40-zone bounce."
            if strategy_key == "gfs_standard" and direction == "LONG"
            else (
                "Watch for Daily RSI throwback to 60-zone rejection."
                if strategy_key == "gfs_standard"
                else (
                    "Watch for Daily RSI cross above 60 (<= 75) with Close > EMA(20)."
                    if strategy_key == "gfs_advance" and direction == "LONG"
                    else (
                        "Watch for Daily RSI cross below 40 (>= 25) with Close < EMA(20)."
                        if strategy_key == "gfs_advance"
                        else f"Monitor {direction} pullback / trigger zone for promotion."
                    )
                )
            )
        )
        return (
            "ADD_TO_WATCHLIST",
            f"Trend aligned for {direction} — entry zone has not arrived yet.",
            watch,
        )

    # Trend aligned (without hard fail) -> watchlist; otherwise avoid
    trend_aligned = (
        tf_score >= 2
        if strategy_key in (*GFS_STRATEGY_KEYS, "ema_score_leader")
        else (isinstance(adx_val, int | float) and adx_val >= 20.0)
    )
    if trend_aligned:
        return (
            "ADD_TO_WATCHLIST",
            f"Higher-timeframe trend aligned for {direction}; waiting for setup pullback.",
            "Wait for pullback into strategy momentum/retest zone.",
        )

    return (
        "IGNORE_AVOID",
        f"No qualified {direction} setup ({reason or 'HTF trend misaligned/choppy'}).",
        None,
    )


def evaluate_setup_advisor(
    *,
    symbol: str,
    exchange: str = "NSE",
    segment: Literal["FNO", "CASH"] = "FNO",
    strategy_key: str = "master_mtf_custom",
    style_profile: StyleProfile = StyleProfile.SWING_CORE,
    direction: Literal["BOTH", "LONG", "SHORT"] = "BOTH",
    capital: float = 1_000_000.0,
    risk_capital_mode: RiskCapitalMode = RiskCapitalMode.DEDICATED_RISK,
    sahil_params: SahilParams | None = None,
    nifty_regime_arrays: RegimeArrays | None = None,
) -> dict[str, Any]:
    """Evaluate a symbol for immediate trade decision across any of the 8 strategies."""
    clean_sym = symbol.strip().upper()
    cfg = resolve_default_advisor_params(strategy_key, sahil_params)
    trend_df, mom_df, exec_df, monthly_df, weekly_df, daily_df, data_mode = (
        _load_advisor_frames(exchange, segment, clean_sym, strategy_key, style_profile)
    )
    if nifty_regime_arrays is None:
        nifty_regime_arrays = precompute_regime_arrays(load_nifty_daily_regime_df(exchange))

    lot_size, _lot_src, _lot_meta = resolve_contract_lot_size(
        symbol=clean_sym, segment=segment
    )
    if segment == "CASH":
        lot_size = 1
    margin_rate = resolve_symbol_margin_rate(symbol=clean_sym, segment=segment)
    tier = resolve_risk_tier(empirical_accuracy_pct=21.0, logged_losses_count=0)
    one_r = compute_one_r(
        total_capital=capital,
        tier=tier,
        risk_capital_mode=risk_capital_mode,
    )

    last_close: float | None = None
    bar_close_iso = ""
    if not exec_df.empty:
        closed_e = (
            exec_df[exec_df["is_closed"].astype(bool)]
            if "is_closed" in exec_df.columns
            else exec_df
        )
        if not closed_e.empty:
            closed_e = closed_e.sort_values("bar_close_time").reset_index(drop=True)
            last_close = round(float(closed_e["close"].iloc[-1]), 2)
            bar_close_iso = pd.to_datetime(
                closed_e["bar_close_time"].iloc[-1], utc=True
            ).isoformat()

    dirs: tuple[Literal["LONG", "SHORT"], ...] = (
        ("LONG", "SHORT") if direction == "BOTH" else (direction,)
    )
    precomputed_divs: dict[str, str] = {}
    evaluations: list[dict[str, Any]] = []
    for d in dirs:
        row = evaluate_scanner_strategy(
            strategy_key=strategy_key,
            symbol=clean_sym,
            segment=segment,
            style=style_profile,
            direction=d,
            trend_df=trend_df,
            momentum_df=mom_df,
            exec_df=exec_df,
            monthly_df=monthly_df,
            weekly_df=weekly_df,
            daily_df=daily_df,
            sahil_params=cfg,
            nifty_regime_arrays=nifty_regime_arrays,
            precomputed_divs=precomputed_divs,
        )
        if not bar_close_iso and row.get("bar_close_time_utc"):
            bar_close_iso = str(row["bar_close_time_utc"])

        entry_px = float(row["entry_price"]) if row.get("entry_price") is not None else None
        sl_px = float(row["stop_loss"]) if row.get("stop_loss") is not None else None
        tgt_px = float(row["lot1_target"]) if row.get("lot1_target") is not None else None
        confirm_level = (
            float(row["confirm_level"]) if row.get("confirm_level") is not None else None
        )
        confirm_status = str(row.get("confirm_status") or "NONE")

        risk_per_share = (
            round(abs(entry_px - sl_px), 2)
            if entry_px is not None and sl_px is not None and entry_px != sl_px
            else None
        )
        sl_pct = (
            round((risk_per_share / entry_px) * 100.0, 2)
            if risk_per_share is not None and entry_px is not None and entry_px > 0
            else None
        )
        lot1_rr = (
            round(abs(tgt_px - entry_px) / risk_per_share, 2)
            if tgt_px is not None and entry_px is not None and risk_per_share and risk_per_share > 0
            else cfg.lot1_rr
        )

        # Position sizing via shared 13-tier risk matrix sizer
        rec_qty = 0
        rec_lots: int | None = None
        notional_inr: float | None = None
        sizing_note = "Entry/Stop levels unavailable for sizing."
        if entry_px is not None and sl_px is not None and risk_per_share is not None:
            sized = calculate_position_size(
                segment=segment,
                total_capital=capital,
                one_r_rupees=one_r,
                size_multiplier=1.0,
                entry_price=entry_px,
                stop_loss=sl_px,
                lot_size=lot_size,
                symbol=clean_sym,
                fno_margin_pct=margin_rate.fno_margin_pct if segment == "FNO" else None,
                cash_upfront_margin_pct=margin_rate.cash_upfront_pct,
                margin_source=margin_rate.source,
            )
            if sized.approved:
                rec_qty = int(sized.total_qty)
                rec_lots = int(sized.lots_count) if segment == "FNO" else None
                notional_inr = round(float(sized.notional_value), 2)
                sizing_note = sized.warning or (
                    f"{sized.lots_count} F&O lot(s) ({sized.total_qty} qty) • "
                    f"Margin ₹{sized.margin_required:,.0f} ({sized.margin_pct:.1f}%)"
                    if segment == "FNO"
                    else f"{sized.total_qty} share(s) (L1 {sized.lot1_qty} / L2 {sized.lot2_qty})"
                )
            else:
                one_lot_r = sized.one_lot_risk or 0.0
                sizing_note = (
                    f"0 qty ({sized.rejection_reason}): 1-lot risk ₹{one_lot_r:,.0f} "
                    f"vs 1R cap ₹{one_r:,.0f}."
                )

        # Universal divergence context (reuses scanner output cleanly)
        is_daily = (
            strategy_key in GFS_STRATEGY_KEYS
            or strategy_key
            in ("adx_3atr_swing", "mod_bb_pullback", "range_retest", "ema_score_leader")
            or style_profile in (StyleProfile.POSITIONAL, StyleProfile.TREND_INVEST)
            or data_mode == "POSITIONAL_EOD_FALLBACK"
        )
        htf_lbl = "1W" if is_daily else "1D"
        ltf_lbl = "1D" if is_daily else "1H"
        htf_tag = str(
            (row.get("rsi_div_weekly") if is_daily else row.get("rsi_div_daily")) or "NONE"
        )
        ltf_tag = str(
            (row.get("rsi_div_daily") if is_daily else row.get("rsi_div_hourly")) or "NONE"
        )
        udiv = classify_universal_divergence(
            direction=d,
            htf_div=htf_tag,
            ltf_div=ltf_tag,
            htf_label=htf_lbl,
            ltf_label=ltf_lbl,
        )
        udiv_dict = udiv.to_dict()
        # GFS hard-blocks solely on opposing Daily (1D) divergence; 1W remains advisory
        if strategy_key in GFS_STRATEGY_KEYS:
            is_opp_for_block, _ = compute_divergence_alignment(
                direction=d,
                daily_div=ltf_tag,
                hourly_div="NONE",
            )
        else:
            is_opp_for_block = udiv.is_opposing

        verdict, summary, next_watch = _decide_verdict(
            strategy_key=strategy_key,
            row=row,
            cfg=cfg,
            sl_pct=sl_pct,
            is_opposing_div=is_opp_for_block,
            udiv_primary_tag=udiv.primary_tag,
        )
        rule_checks = _build_rule_checks(
            strategy_key=strategy_key,
            direction=d,
            row=row,
            cfg=cfg,
            sl_pct=sl_pct,
            udiv_dict=udiv_dict,
            is_opposing_for_block=is_opp_for_block,
        )
        evaluations.append(
            {
                "direction": d,
                "verdict": verdict,
                "verdict_label": _VERDICT_LABELS[verdict],
                "verdict_summary": summary,
                "tf_score": int(row.get("tf_score") or 0),
                "action_plan": {
                    "entry_price": entry_px,
                    "confirm_level": confirm_level,
                    "confirm_status": confirm_status,
                    "stop_loss": sl_px,
                    "sl_pct": sl_pct,
                    "lot1_target": tgt_px,
                    "lot1_rr": lot1_rr,
                    "lot2_trail_rule": _lot2_trail_description(strategy_key, cfg),
                    "risk_per_share": risk_per_share,
                    "one_r_inr": round(one_r, 2),
                    "recommended_qty": rec_qty,
                    "recommended_lots": rec_lots,
                    "position_notional_inr": notional_inr,
                    "sizing_note": sizing_note,
                },
                "divergence": udiv_dict,
                "regime_status": str(row.get("regime_status") or "BYPASSED"),
                "rule_checks": rule_checks,
                "next_trigger_watch": next_watch,
            }
        )

    best = sorted(
        evaluations,
        key=lambda ev: (
            _VERDICT_RANK[ev["verdict"]],
            -int(ev["divergence"]["divergence_priority"]),
            -int(ev["tf_score"]),
            ev["direction"],
        ),
    )[0]
    rec_dir: Literal["LONG", "SHORT", "NONE"] = (
        "NONE" if best["verdict"] == "IGNORE_AVOID" else best["direction"]
    )
    return {
        "symbol": clean_sym,
        "segment": segment,
        "strategy_key": strategy_key,
        "strategy_label": _STRATEGY_LABELS.get(strategy_key, strategy_key),
        "style_profile": style_profile.value,
        "evaluated_at_bar_close_iso": bar_close_iso,
        "last_close_price": last_close,
        "lot_size": lot_size,
        "data_mode": data_mode,
        "recommended_direction": rec_dir,
        "evaluations": evaluations,
    }


_CONSENSUS_PRIMARY_KEYS: tuple[str, ...] = (
    "master_mtf_custom",
    "sahil_5param",
    "gfs_standard",
    "gfs_advance",
)
_CONSENSUS_WEIGHTS: dict[str, float] = {
    "master_mtf_custom": 3.0,
    "sahil_5param": 3.0,
    "gfs_standard": 2.0,
    "gfs_advance": 1.5,
}
_VERDICT_WEIGHT_MULT: dict[str, float] = {
    "ENTER_CONFIRMED": 1.0,
    "WAIT_FOR_CONFIRMATION": 0.7,
    "ADD_TO_WATCHLIST": 0.4,
    "IGNORE_AVOID": 0.0,
}
_ACTIONABLE_VERDICTS: frozenset[str] = frozenset(
    {"ENTER_CONFIRMED", "WAIT_FOR_CONFIRMATION", "ADD_TO_WATCHLIST"}
)
_TIER_S_KEYS: frozenset[str] = frozenset({"master_mtf_custom", "sahil_5param"})


def _advisor_tf_pair(strategy_key: str, style_profile: StyleProfile) -> tuple[str, str]:
    if strategy_key in GFS_STRATEGY_KEYS:
        return "1D", "1M → 1W → 1D"
    tf = STYLE_MATRIX[style_profile]
    return tf.exec_tf, f"{tf.trend_tf} → {tf.momentum_tf} → {tf.exec_tf}"


def compute_advisor_consensus(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Compute tier-weighted majority consensus across the 4 primary advisor rows."""
    long_votes = 0
    short_votes = 0
    neutral_avoid = 0
    long_score = 0.0
    short_score = 0.0
    tier_s_dirs: dict[str, str] = {}

    for row in rows:
        verdict = str(row.get("verdict") or "IGNORE_AVOID")
        direction = str(row.get("recommended_direction") or "NONE")
        sk = str(row.get("strategy_key") or "")
        if verdict in _ACTIONABLE_VERDICTS and direction in ("LONG", "SHORT"):
            wt = _CONSENSUS_WEIGHTS.get(sk, 1.0) * _VERDICT_WEIGHT_MULT.get(verdict, 0.0)
            if direction == "LONG":
                long_votes += 1
                long_score += wt
            else:
                short_votes += 1
                short_score += wt
            if sk in _TIER_S_KEYS:
                tier_s_dirs[sk] = direction
        else:
            neutral_avoid += 1

    tier_s_conflict = len(set(tier_s_dirs.values())) > 1
    max_score = max(long_score, short_score)
    within_20pct = max_score > 0.0 and abs(long_score - short_score) <= (0.20 * max_score)

    majority_dir: Literal["LONG", "SHORT", "CONFLICTED", "NEUTRAL"]
    if long_votes == 0 and short_votes == 0:
        majority_dir = "NEUTRAL"
    elif long_votes > 0 and short_votes > 0 and (tier_s_conflict or within_20pct):
        majority_dir = "CONFLICTED"
    elif long_votes > short_votes:
        majority_dir = "LONG"
    elif short_votes > long_votes:
        majority_dir = "SHORT"
    elif long_score > short_score and not tier_s_conflict:
        majority_dir = "LONG"
    elif short_score > long_score and not tier_s_conflict:
        majority_dir = "SHORT"
    else:
        majority_dir = "CONFLICTED"

    verdict_rank_str: dict[str, int] = {str(k): v for k, v in _VERDICT_RANK.items()}

    def _lead_rank(r: dict[str, Any]) -> tuple[int, int, float, str]:
        v_key = str(r.get("verdict") or "IGNORE_AVOID")
        v_rank = verdict_rank_str.get(v_key, 3)
        t_rank = AUDIT_TIER_RANK.get(str(r.get("audit_tier") or ""), 9)
        rr = float(r["rr_ratio"]) if isinstance(r.get("rr_ratio"), int | float) else 0.0
        return (v_rank, t_rank, -rr, str(r.get("strategy_key") or ""))

    matching = (
        [r for r in rows if r.get("recommended_direction") == majority_dir]
        if majority_dir in ("LONG", "SHORT")
        else []
    )
    lead_pool = matching if matching else rows
    lead_row = sorted(lead_pool, key=_lead_rank)[0] if lead_pool else None

    return {
        "majority_direction": majority_dir,
        "long_votes": long_votes,
        "short_votes": short_votes,
        "neutral_avoid_count": neutral_avoid,
        "total_strategies": len(rows),
        "long_score": round(long_score, 2),
        "short_score": round(short_score, 2),
        "tier_s_conflict": tier_s_conflict,
        "lead_strategy_key": str(lead_row["strategy_key"]) if lead_row else "",
        "lead_strategy_label": str(lead_row["strategy_label"]) if lead_row else "",
    }


def evaluate_setup_advisor_all_strategies(
    *,
    symbol: str,
    exchange: str = "NSE",
    segment: Literal["FNO", "CASH"] = "FNO",
    direction: Literal["BOTH", "LONG", "SHORT"] = "BOTH",
    capital: float = 1_000_000.0,
    risk_capital_mode: RiskCapitalMode = RiskCapitalMode.DEDICATED_RISK,
    nifty_regime_arrays: RegimeArrays | None = None,
) -> dict[str, Any]:
    """Evaluate all 4 primary strategies using audit defaults and compute consensus."""
    if nifty_regime_arrays is None:
        nifty_regime_arrays = precompute_regime_arrays(load_nifty_daily_regime_df(exchange))

    raw_by_key: dict[str, dict[str, Any]] = {}
    all_strategy_results: list[dict[str, Any]] = []

    for sk in _CONSENSUS_PRIMARY_KEYS:
        cfg, style, preset_name = build_audit_default_params(sk)
        eff_dir: Literal["BOTH", "LONG", "SHORT"] = (
            "LONG" if (sk in GFS_STRATEGY_KEYS and direction == "BOTH") else direction
        )
        res = evaluate_setup_advisor(
            symbol=symbol,
            exchange=exchange,
            segment=segment,
            strategy_key=sk,
            style_profile=style,
            direction=eff_dir,
            capital=capital,
            risk_capital_mode=risk_capital_mode,
            sahil_params=cfg,
            nifty_regime_arrays=nifty_regime_arrays,
        )
        raw_by_key[sk] = res
        evals = res.get("evaluations") or []
        rec_dir = str(res.get("recommended_direction") or "NONE")
        chosen_ev = next(
            (ev for ev in evals if ev.get("direction") == rec_dir),
            evals[0] if evals else None,
        )
        ap = (chosen_ev or {}).get("action_plan") or {}
        bench = STRATEGY_AUDIT_BENCHMARKS_2020_2026.get(sk) or {}
        exec_tf, tf_stack = _advisor_tf_pair(sk, style)
        all_strategy_results.append(
            {
                "strategy_key": sk,
                "strategy_label": _STRATEGY_LABELS.get(sk, sk),
                "audit_tier": str(bench.get("tier") or "TIER_A"),
                "preset_name": preset_name,
                "style_profile": style.value,
                "exec_tf": exec_tf,
                "timeframe_stack": tf_stack,
                "recommended_direction": rec_dir,
                "verdict": str((chosen_ev or {}).get("verdict") or "IGNORE_AVOID"),
                "verdict_label": str(
                    (chosen_ev or {}).get("verdict_label") or _VERDICT_LABELS["IGNORE_AVOID"]
                ),
                "entry_price": ap.get("entry_price"),
                "stop_loss": ap.get("stop_loss"),
                "lot1_target": ap.get("lot1_target"),
                "rr_ratio": ap.get("lot1_rr"),
                "sl_pct": ap.get("sl_pct"),
                "one_r_inr": ap.get("one_r_inr"),
                "position_qty": int(ap.get("recommended_qty") or 0),
                "reason_summary": str((chosen_ev or {}).get("verdict_summary") or ""),
                "is_warning": bool(bench.get("is_warning") or False),
                "evaluations": evals,
            }
        )

    consensus = compute_advisor_consensus(all_strategy_results)
    lead_key = consensus["lead_strategy_key"] or _CONSENSUS_PRIMARY_KEYS[0]
    lead_res = raw_by_key[lead_key]
    return {
        **lead_res,
        "mode": "ALL_STRATEGIES",
        "consensus": consensus,
        "all_strategy_results": all_strategy_results,
    }
