"""V2.9.1 Controlled Realistic Positional Options Buying Matrix Benchmark.

Evaluates 12 scenarios across ``master_mtf_custom`` (Group A) and faster ``1D``
swing strategies (``gfs_standard``, ``adx_3atr_swing``, ``mod_bb_pullback`` — Group B)
using ``StyleProfile.POSITIONAL`` (1W/1D/1D), real Put-Call Parity unadjusted spot
inference, Lot 1 partial booking + BE trail, daily EOD premium SL, max hold time stop,
``RISK_1R`` sizing, real 1.0% per-side slippage, and ``IndianCostEngine("OPTIONS")``.

Outputs:
- ``data/exports/OPTIONS_V291_CONTROLLED_TOP5_BENCHMARK.md``
- ``data/exports/OPTIONS_V291_WINNER_<scenario_slug>_TRADES.csv``
- ``data/exports/OPTIONS_V291_WINNER_<scenario_slug>_REPORT.xlsx``
"""

from __future__ import annotations

import shutil
import sys
import time
from dataclasses import asdict, dataclass
from datetime import date
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from backend.app.backtest.engine import BacktestEngine, BacktestReport  # noqa: E402
from backend.app.backtest.exporter import export_batch_backtest  # noqa: E402
from backend.app.backtest.metrics import TradeRecordForAudit, compute_12_metric_audit  # noqa: E402
from backend.app.backtest.options_backtest import (  # noqa: E402
    OptionsBacktestConfig,
    StrikeTier,
    aggregate_options_audits,
    build_options_index,
    run_options_backtest,
)
from backend.app.risk.matrix import RiskCapitalMode  # noqa: E402
from backend.app.storage.options_store import get_options_history_coverage  # noqa: E402
from backend.app.storage.parquet_store import read_candles  # noqa: E402
from backend.app.strategy.gfs_strategy import GFS_DEFAULT_PARAMS  # noqa: E402
from backend.app.strategy.regime_gate import (  # noqa: E402
    load_nifty_daily_regime_df,
    precompute_regime_arrays,
)
from backend.app.strategy.sahil_5param import SahilParams, StyleProfile  # noqa: E402
from backend.data.fno_lots import resolve_contract_lot_size  # noqa: E402
from backend.data.heal_engine import resolve_active_fno_universe  # noqa: E402

INITIAL_CAPITAL = 10_000_000.0
STYLE = StyleProfile.POSITIONAL  # 1W/1D/1D (exec_tf == "1D", required by Guardrail 1)

MASTER_TESTB_PARAMS = SahilParams(
    adx_min=25.0,
    adx_max=75.0,
    di_dom_min=25.0,
    di_opp_max=20.0,
    momentum_oscillator="RSI5",
    rsi_period=5,
    rsi_oversold=30.0,
    rsi_overbought=70.0,
    reclaim_enabled=True,
    reclaim_lookback=3,
    reclaim_min_rsi=30.0,
    reclaim_max_rsi=45.0,
    atr_period=5,
    require_r5_candle=False,
    lot1_rr=2.0,
    sl_mode="daily_swing_low",
    swing_lookback=5,
    sl_buffer_atr=0.25,
    min_sl_pct=3.0,
    max_sl_pct=8.0,
    candle_tier_filter="TIER_1",
    candle_confirm_mode="high_break_stop",
    runner_trail_mode="daily_swing_low",
    skip_last_15m_entries=True,
    skip_midday_chop=True,
    morning_only_entries=False,
    use_ranked_patterns=True,
    regime_gate_enabled=True,
    regime_gate_mode="ema_20_50_200",
    block_opposing_divergence=True,
)


@dataclass(frozen=True, slots=True)
class ScenarioSpec:
    slug: str
    strategy_key: str
    strike_tier: StrikeTier
    option_sl_pct: float
    min_entry_dte: int
    max_hold_days: int
    max_entry_ivp: float


SCENARIOS: tuple[ScenarioSpec, ...] = (
    # Group A — master_mtf_custom (Test-B Baseline, POSITIONAL 1D, LONG CE, TP1=+100%+BE)
    ScenarioSpec(
        "M01_MASTER_ATM_TP100_SL40_DTE20_IVP70", "master_mtf_custom", "ATM", 40.0, 20, 15, 70.0
    ),
    ScenarioSpec(
        "M02_MASTER_ITM1_TP100_SL40_DTE20_IVP70", "master_mtf_custom", "ITM_1", 40.0, 20, 15, 70.0
    ),
    ScenarioSpec(
        "M03_MASTER_ITM1_TP100_SL35_DTE20_IVP50", "master_mtf_custom", "ITM_1", 35.0, 20, 15, 50.0
    ),
    ScenarioSpec(
        "M04_MASTER_ATM_TP100_SL35_DTE15_IVP50", "master_mtf_custom", "ATM", 35.0, 15, 12, 50.0
    ),
    # Group B — Faster 1D Swing Strategies (LONG CE, TP1=+100%+BE)
    ScenarioSpec(
        "G01_GFS_STD_ATM_TP100_SL40_DTE15_IVP70", "gfs_standard", "ATM", 40.0, 15, 12, 70.0
    ),
    ScenarioSpec(
        "G02_GFS_STD_ITM1_TP100_SL40_DTE15_IVP70", "gfs_standard", "ITM_1", 40.0, 15, 12, 70.0
    ),
    ScenarioSpec(
        "G03_GFS_STD_ITM1_TP100_SL35_DTE20_IVP50", "gfs_standard", "ITM_1", 35.0, 20, 15, 50.0
    ),
    ScenarioSpec(
        "A01_ADX3ATR_ATM_TP100_SL40_DTE15_IVP70", "adx_3atr_swing", "ATM", 40.0, 15, 12, 70.0
    ),
    ScenarioSpec(
        "A02_ADX3ATR_ITM1_TP100_SL40_DTE20_IVP70", "adx_3atr_swing", "ITM_1", 40.0, 20, 15, 70.0
    ),
    ScenarioSpec(
        "B01_MODBB_ATM_TP100_SL40_DTE15_IVP70", "mod_bb_pullback", "ATM", 40.0, 15, 12, 70.0
    ),
    ScenarioSpec(
        "B02_MODBB_ITM1_TP100_SL40_DTE20_IVP70", "mod_bb_pullback", "ITM_1", 40.0, 20, 15, 70.0
    ),
    ScenarioSpec(
        "B03_MODBB_ITM1_TP100_SL35_DTE20_IVP50", "mod_bb_pullback", "ITM_1", 35.0, 20, 15, 50.0
    ),
)


def _portfolio_dd_pct(trades: list[dict[str, Any]], initial_capital: float) -> float:
    eq = initial_capital
    peak = initial_capital
    max_dd = 0.0
    for tr in sorted(
        trades,
        key=lambda t: (
            str(t.get("exit_time_utc") or ""),
            str(t.get("symbol") or ""),
            int(t.get("trade_id") or 0),
        ),
    ):
        eq = max(0.0, eq + float(tr.get("net_pnl") or 0.0))
        peak = max(peak, eq)
        dd = ((peak - eq) / peak * 100.0) if peak > 0 else 0.0
        max_dd = max(max_dd, dd)
    return round(max_dd, 4)


def _fmt_num(val: float | None, digits: int = 2) -> str:
    return "—" if val is None else f"{val:.{digits}f}"


def main() -> int:
    t0 = time.perf_counter()
    cov = get_options_history_coverage()
    min_dt = date.fromisoformat(str(cov["min_date"])) if cov.get("min_date") else date(2020, 1, 1)
    max_dt = date.fromisoformat(str(cov["max_date"])) if cov.get("max_date") else date.today()
    print(
        f"Options Coverage: {cov['symbols_count']} syms | {min_dt} -> {max_dt} | "
        f"{cov['total_rows']:,} rows | {cov['total_size_mb']} MB",
        flush=True,
    )

    symbols = resolve_active_fno_universe()
    nifty_arr = precompute_regime_arrays(load_nifty_daily_regime_df("NSE"))
    engine = BacktestEngine()
    strategy_keys = ("master_mtf_custom", "gfs_standard", "adx_3atr_swing", "mod_bb_pullback")
    params_by_strat: dict[str, SahilParams | None] = {
        "master_mtf_custom": MASTER_TESTB_PARAMS,
        "gfs_standard": GFS_DEFAULT_PARAMS,
        "adx_3atr_swing": None,
        "mod_bb_pullback": None,
    }

    print(
        f"Precomputing underlying 1D POSITIONAL reports for 4 strategies "
        f"+ PCP options indexes across {len(symbols)} F&O symbols...",
        flush=True,
    )
    opt_indexes: dict[str, Any] = {}
    lot_by_sym: dict[str, int] = {}
    rep_cache: dict[str, dict[str, BacktestReport]] = {k: {} for k in strategy_keys}

    for i, sym in enumerate(symbols, start=1):
        d_df = read_candles("NSE", "FNO", "1D", sym)
        if d_df.empty:
            continue
        w_df = read_candles("NSE", "FNO", "1W", sym)
        mo_df = read_candles("NSE", "FNO", "1M", sym)
        lot_sz, _src, _meta = resolve_contract_lot_size(symbol=sym, segment="FNO")
        lot_by_sym[sym] = lot_sz
        t_df = w_df if not w_df.empty else d_df
        has_any = False

        for sk in strategy_keys:
            use_t = d_df if sk == "gfs_standard" else t_df
            use_m = d_df
            rep = engine.run(
                symbol=sym,
                segment="FNO",
                exchange="NSE",
                strategy_key=sk,
                style=STYLE,
                trend_df=use_t,
                momentum_df=use_m,
                exec_df=d_df,
                daily_df=d_df,
                weekly_df=w_df if not w_df.empty else None,
                monthly_df=mo_df if not mo_df.empty else None,
                initial_capital=INITIAL_CAPITAL,
                lot_size=lot_sz,
                directions=("LONG",),
                start_date=min_dt,
                end_date=max_dt,
                run_mc=False,
                sahil_params=params_by_strat[sk],
                risk_capital_mode=RiskCapitalMode.DEDICATED_RISK,
                nifty_regime_arrays=(
                    nifty_arr if sk in ("master_mtf_custom", "gfs_standard") else None
                ),
            )
            if rep.list_of_trades:
                rep_cache[sk][sym] = rep
                has_any = True

        if has_any:
            opt_indexes[sym] = build_options_index(
                sym, daily_df=d_df, exchange="NSE", segment="FNO"
            )
        if i % 50 == 0:
            print(
                f"  precomputed {i}/{len(symbols)} symbols (with opts idx={len(opt_indexes)}) "
                f"in {time.perf_counter()-t0:.1f}s",
                flush=True,
            )

    print(
        f"Precompute DONE ({len(opt_indexes)} symbols indexed) in {time.perf_counter()-t0:.1f}s",
        flush=True,
    )

    scenario_results: list[dict[str, Any]] = []
    batch_payloads: dict[str, dict[str, Any]] = {}
    years = max(0.5, (max_dt - min_dt).days / 365.25)

    for sc in SCENARIOS:
        sc_t0 = time.perf_counter()
        cfg = OptionsBacktestConfig(
            strike_tier=sc.strike_tier,
            min_entry_dte=sc.min_entry_dte,
            forced_exit_dte=2,
            option_slippage_pct=1.0,
            min_entry_oi=500,
            min_entry_volume_contracts=25,
            max_entry_ivp=sc.max_entry_ivp,
            max_capital_per_trade_pct=10.0,
            option_tp1_pct=100.0,
            trail_runner_to_be_after_tp1=True,
            enable_lot1_partial_exit=True,
            trail_runner_option_to_be=True,
            option_sl_pct=sc.option_sl_pct,
            max_hold_days=sc.max_hold_days,
            sizing_mode="RISK_1R",
        )
        all_trades: list[dict[str, Any]] = []
        audit_inputs: list[TradeRecordForAudit] = []
        audits: list[dict[str, Any]] = []
        sym_rows: list[dict[str, Any]] = []
        cost_sched_applied: str | None = None

        for sym, u_rep in rep_cache[sc.strategy_key].items():
            opt_idx = opt_indexes.get(sym)
            if opt_idx is None:
                continue
            o_rep = run_options_backtest(
                u_rep,
                config=cfg,
                style_profile=STYLE,
                strategy_key=sc.strategy_key,
                exchange="NSE",
                default_lot_size=lot_by_sym[sym],
                initial_capital=INITIAL_CAPITAL,
                risk_capital_mode=RiskCapitalMode.DEDICATED_RISK,
                run_mc=False,
                options_index=opt_idx,
            )
            cost_sched_applied = str(
                o_rep.properties.get("cost_schedule_applied") or cost_sched_applied or ""
            )
            if isinstance(o_rep.properties.get("options_audit"), dict):
                audits.append(o_rep.properties["options_audit"])
            ov = o_rep.overview
            sym_rows.append(
                {
                    "symbol": sym,
                    "total_trades": int(ov["total_trades"]),
                    "win_rate_pct": float(ov["win_rate_pct"]),
                    "profit_factor": ov["profit_factor"],
                    "gross_pnl": round(sum(t.gross_pnl for t in o_rep.list_of_trades), 2),
                    "total_charges": round(sum(t.total_charges for t in o_rep.list_of_trades), 2),
                    "net_profit": float(ov["net_profit"]),
                    "net_profit_pct": float(ov["net_profit_pct"]),
                    "max_drawdown_pct": float(ov["max_drawdown_pct"]),
                    "expectancy_r": round(
                        sum(t.realized_r for t in o_rep.list_of_trades) / len(o_rep.list_of_trades),
                        3,
                    )
                    if o_rep.list_of_trades
                    else 0.0,
                    "data_mode": "OPTIONS_BUY",
                    "data_start": str(min_dt),
                    "data_end": str(max_dt),
                }
            )
            for tr in o_rep.list_of_trades:
                all_trades.append(asdict(tr))
                audit_inputs.append(
                    TradeRecordForAudit(
                        direction=tr.direction,
                        gross_pnl=tr.gross_pnl,
                        total_charges=tr.total_charges,
                        net_pnl=tr.net_pnl,
                        realized_r=tr.realized_r,
                    )
                )

        all_trades.sort(
            key=lambda t: (
                str(t.get("entry_time_utc") or ""),
                str(t.get("symbol") or ""),
                int(t.get("trade_id") or 0),
            )
        )
        m = compute_12_metric_audit(audit_inputs)
        port_dd = _portfolio_dd_pct(all_trades, INITIAL_CAPITAL)
        ret_pct = (m.net_profit / INITIAL_CAPITAL) * 100.0
        calmar = (ret_pct / years) / port_dd if port_dd > 0 else 0.0
        agg_audit = aggregate_options_audits(audits)

        res_row = {
            "slug": sc.slug,
            "strategy_key": sc.strategy_key,
            "trades": m.total_trades,
            "win_rate_pct": m.win_rate_pct,
            "profit_factor": m.profit_factor,
            "payoff": m.gain_to_loss_ratio,
            "gross_pnl": m.gross_profit_total,
            "total_charges": m.total_charges,
            "net_pnl": m.net_profit,
            "ret_pct": round(ret_pct, 2),
            "max_dd_pct": port_dd,
            "calmar": round(calmar, 3),
            "real_exit_pct": agg_audit["real_bhavcopy_exit_pct"],
            "drift_fallbacks": agg_audit["bs_drift_fallback_count"],
            "expiry_cutoffs": agg_audit["expiry_cutoff_count"],
            "tp1_hits": agg_audit["tp1_hit_count"],
            "sl_exits": agg_audit["option_sl_exit_count"],
            "time_stops": agg_audit["time_stop_exit_count"],
            "avg_entry_ivp": agg_audit["avg_entry_ivp"],
            "audit": agg_audit,
        }
        scenario_results.append(res_row)
        sym_rows.sort(key=lambda r: (-float(r["net_profit"]), -int(r["total_trades"])))
        batch_payloads[sc.slug] = {
            "strategy_key": sc.strategy_key,
            "style_profile": STYLE.value,
            "instrument_mode": "OPTIONS_BUY",
            "symbols_tested": len(sym_rows),
            "symbols_failed": 0,
            "total_trades": m.total_trades,
            "cost_schedule_applied": cost_sched_applied or "",
            "diagnostics": agg_audit,
            "results": sym_rows,
            "all_trades": all_trades,
            "open_mtm_trades": [],
        }
        print(
            f"  [{sc.slug}] trades={m.total_trades} wr={m.win_rate_pct:.1f}% "
            f"pf={_fmt_num(m.profit_factor)} net=₹{m.net_profit:,.0f} dd=-{port_dd:.2f}% "
            f"real={agg_audit['real_bhavcopy_exit_pct']:.1f}% "
            f"tp1={agg_audit['tp1_hit_count']} "
            f"sl={agg_audit['option_sl_exit_count']} "
            f"ts={agg_audit['time_stop_exit_count']} ({time.perf_counter()-sc_t0:.1f}s)",
            flush=True,
        )

    valid = [r for r in scenario_results if r["trades"] >= 20]
    excluded = [r for r in scenario_results if r["trades"] < 20]
    valid.sort(
        key=lambda r: (
            -(r["profit_factor"] if r["profit_factor"] is not None else -1.0),
            -r["calmar"],
            -r["net_pnl"],
        )
    )
    top5 = valid[:5]

    exports_dir = REPO_ROOT / "data" / "exports"
    exports_dir.mkdir(parents=True, exist_ok=True)
    md_path = exports_dir / "OPTIONS_V291_CONTROLLED_TOP5_BENCHMARK.md"

    lines = [
        "# QuantPulse V2.9.1 — Controlled Realistic Options Buying Benchmark (12 Scenarios)",
        "",
        f"- **Date Range:** `{min_dt}` → `{max_dt}` ({years:.2f} yrs)",
        f"- **Options Lake Coverage:** `{cov['symbols_count']}` symbols | "
        f"`{cov['total_rows']:,}` rows | `{cov['total_size_mb']} MB`",
        f"- **Active F&O Universe:** `{len(symbols)}` symbols (`{len(opt_indexes)}` indexed)",
        "- **Realism Controls:** Put-Call Parity unadjusted spot (split/bonus safe), "
        "Option TP1 (+100% premium) + BE free-roll runner, daily EOD premium SL, "
        "max hold time stop, `RISK_1R` sizing (max 10% cap/trade), `1.0%` per-side slippage, "
        "`IndianCostEngine(\"OPTIONS\")`.",
        "",
        "## Top 5 Scenarios (Ranked by Net PF → Calmar → Closed Net P&L, N ≥ 20)",
        "",
        "| Rank | Scenario | Strategy | Trades | Win Rate % | Net PF | Payoff | Closed Net P&L ₹ | "
        "Max DD % | Calmar | Real Exit % | Drift FB | TP1 | SL Exits | Time Stops | Cutoffs | "
        "Avg IVP |",
        "| ---: | --- | --- | ---: | ---: | ---: | ---: | ---: | "
        "---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for rank, r in enumerate(top5, start=1):
        lines.append(
            f"| {rank} | `{r['slug']}` | `{r['strategy_key']}` | {r['trades']} | "
            f"{r['win_rate_pct']:.1f}% | {_fmt_num(r['profit_factor'])} | "
            f"{_fmt_num(r['payoff'])} | ₹{r['net_pnl']:,.2f} | -{r['max_dd_pct']:.2f}% | "
            f"{r['calmar']:.3f} | {r['real_exit_pct']:.1f}% | {r['drift_fallbacks']} | "
            f"{r['tp1_hits']} | {r['sl_exits']} | {r['time_stops']} | {r['expiry_cutoffs']} | "
            f"{_fmt_num(r['avg_entry_ivp'], 1)}% |"
        )

    lines.extend(
        [
            "",
            "## Full 12-Scenario Matrix",
            "",
            "| Scenario | Strategy | Trades | Win Rate % | Net PF | Payoff | Gross P&L ₹ | "
            "Charges ₹ | Net P&L ₹ | Max DD % | Calmar | Real Exit % | Drift FB | TP1 | SL | TS | "
            "Cut | Avg IVP | Skipped (ND/IL/IVP/CAP) |",
            "| --- | --- | ---: | ---: | ---: | ---: | ---: | "
            "---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |",
        ]
    )
    for r in scenario_results:
        a = r["audit"]
        skip_txt = (
            f"{a['skipped_no_data_count']}/{a['skipped_illiquid_count']}/"
            f"{a['skipped_ivp_count']}/{a['skipped_capital_count']}"
        )
        lines.append(
            f"| `{r['slug']}` | `{r['strategy_key']}` | {r['trades']} | {r['win_rate_pct']:.1f}% | "
            f"{_fmt_num(r['profit_factor'])} | {_fmt_num(r['payoff'])} | "
            f"₹{r['gross_pnl']:,.2f} | ₹{r['total_charges']:,.2f} | ₹{r['net_pnl']:,.2f} | "
            f"-{r['max_dd_pct']:.2f}% | {r['calmar']:.3f} | {r['real_exit_pct']:.1f}% | "
            f"{r['drift_fallbacks']} | {r['tp1_hits']} | {r['sl_exits']} | {r['time_stops']} | "
            f"{r['expiry_cutoffs']} | {_fmt_num(r['avg_entry_ivp'], 1)}% | {skip_txt} |"
        )

    if excluded:
        lines.extend(["", "## Excluded (< 20 Trades)", ""])
        for r in excluded:
            lines.append(f"- `{r['slug']}` (`{r['strategy_key']}`) — {r['trades']} trades")

    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"Saved benchmark markdown: {md_path}", flush=True)

    if valid:
        winner = valid[0]
        w_slug = str(winner["slug"])
        csv_dst = exports_dir / f"OPTIONS_V291_WINNER_{w_slug}_TRADES.csv"
        xlsx_dst = exports_dir / f"OPTIONS_V291_WINNER_{w_slug}_REPORT.xlsx"
        tmp_csv = export_batch_backtest(batch_payloads[w_slug], fmt="csv")
        tmp_xlsx = export_batch_backtest(batch_payloads[w_slug], fmt="xlsx")
        shutil.move(str(tmp_csv), str(csv_dst))
        shutil.move(str(tmp_xlsx), str(xlsx_dst))
        print(f"WINNER: {w_slug}", flush=True)
        print(f"Winner CSV : {csv_dst}", flush=True)
        print(f"Winner XLSX: {xlsx_dst}", flush=True)
    else:
        print("NO VALID SCENARIO (>= 20 trades).", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
