import { useEffect, useState } from "react";
import { Play, SlidersHorizontal } from "lucide-react";

import type { QuantPulseApiClient } from "../api/client";
import { ApiError } from "../api/client";
import { DEFAULT_SCAN_SYMBOLS, formatInr, formatNum, getStyleMeta } from "../constants/styles";
import type {
  BacktestReportResponse,
  BacktestRunHistoryItem,
  Direction,
  Exchange,
  FnoLotSizeResponse,
  Segment,
  StyleProfile,
  TwelveMetricAudit,
} from "../types/api";
import { EquityCurveSvg, MonteCarloFanSvg } from "./BacktestChartsSvg";

type BacktestTab = "overview" | "summary" | "trades" | "properties";

interface BacktestLabProps {
  api: QuantPulseApiClient;
  exchange: Exchange;
  segment: Segment;
  styleProfile: StyleProfile;
  initialSymbol?: string;
}

const AUDIT_METRICS: ReadonlyArray<{
  key: keyof TwelveMetricAudit;
  label: string;
  format: (row: TwelveMetricAudit) => string;
}> = [
  { key: "total_trades", label: "Total Trades", format: (r) => String(r.total_trades) },
  { key: "win_rate_pct", label: "Win Rate (%)", format: (r) => `${formatNum(r.win_rate_pct, 2)}%` },
  { key: "avg_gain", label: "Avg Gain (INR)", format: (r) => formatInr(r.avg_gain) },
  { key: "avg_loss", label: "Avg Loss (INR)", format: (r) => formatInr(r.avg_loss) },
  {
    key: "gain_to_loss_ratio",
    label: "Avg Gain / Avg Loss Ratio",
    format: (r) => formatNum(r.gain_to_loss_ratio),
  },
  { key: "max_gain", label: "Max Single Gain", format: (r) => formatInr(r.max_gain) },
  { key: "max_loss", label: "Max Single Loss", format: (r) => formatInr(r.max_loss) },
  { key: "profit_factor", label: "Profit Factor", format: (r) => formatNum(r.profit_factor) },
  { key: "mean_trade_pnl", label: "Mean Trade P&L", format: (r) => formatInr(r.mean_trade_pnl) },
  { key: "median_trade_pnl", label: "Median Trade P&L", format: (r) => formatInr(r.median_trade_pnl) },
  { key: "sample_std_dev", label: "Sample Std Dev (ddof=1)", format: (r) => formatInr(r.sample_std_dev) },
  { key: "skewness", label: "Sample Skewness", format: (r) => formatNum(r.skewness, 3) },
  {
    key: "coeff_of_variation",
    label: "Coeff. of Variation (CV)",
    format: (r) =>
      r.coeff_of_variation !== null ? `${formatNum(r.coeff_of_variation, 2)} (${r.cv_status})` : r.cv_status,
  },
  {
    key: "expense_ratio_gross_pct",
    label: "Expense Ratio (Charges / Gross)",
    format: (r) =>
      r.expense_ratio_gross_pct !== null ? `${formatNum(r.expense_ratio_gross_pct, 2)}%` : "—",
  },
  { key: "net_profit", label: "Net Profit After Costs", format: (r) => formatInr(r.net_profit) },
];

export function BacktestLab({
  api,
  exchange,
  segment,
  styleProfile,
  initialSymbol,
}: BacktestLabProps) {
  const styleMeta = getStyleMeta(styleProfile);
  const [activeTab, setActiveTab] = useState<BacktestTab>("overview");
  const [symbol, setSymbol] = useState<string>(initialSymbol ?? DEFAULT_SCAN_SYMBOLS[segment][0]);
  const [initialCapitalStr, setInitialCapitalStr] = useState<string>("1000000");
  const [lotSizeStr, setLotSizeStr] = useState<string>("1");
  const [lotMeta, setLotMeta] = useState<FnoLotSizeResponse | null>(null);

  // April 1, 2026 Cost & Slippage Controls (BT-004 / SRC-06 / UI-006 #3)
  const defaultSttPct = segment === "FNO" ? "0.05" : "0.10";
  const [sttSellPctStr, setSttSellPctStr] = useState<string>(defaultSttPct);
  const [brokerageStr, setBrokerageStr] = useState<string>("20");
  const [slippageMode, setSlippageMode] = useState<"ticks" | "rupees" | "percent">("ticks");
  const [slippageValStr, setSlippageValStr] = useState<string>("2");
  const [includeDp, setIncludeDp] = useState<boolean>(segment === "CASH");
  const [mcMode, setMcMode] = useState<"bootstrap" | "permutation">("bootstrap");
  const [mcRunsStr, setMcRunsStr] = useState<string>("10000");
  const [randomSeedStr, setRandomSeedStr] = useState<string>("42");
  const [directions, setDirections] = useState<Direction[]>(["LONG", "SHORT"]);

  const [report, setReport] = useState<BacktestReportResponse | null>(null);
  const [history, setHistory] = useState<BacktestRunHistoryItem[]>([]);
  const [isRunning, setIsRunning] = useState<boolean>(false);
  const [isLoadingHistory, setIsLoadingHistory] = useState<boolean>(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    setSttSellPctStr(segment === "FNO" ? "0.05" : "0.10");
    setIncludeDp(segment === "CASH");
  }, [segment]);

  // Auto-resolve official NSE F&O lot size when symbol or segment changes
  useEffect(() => {
    const cleanSym = symbol.trim().toUpperCase();
    if (segment !== "FNO" || !cleanSym) {
      setLotSizeStr("1");
      setLotMeta(null);
      return;
    }
    let cancelled = false;
    api
      .fetchFnoLotSize(cleanSym, "FNO")
      .then((info) => {
        if (!cancelled) {
          setLotMeta(info);
          if (info.lot_size > 0) {
            setLotSizeStr(String(info.lot_size));
          }
        }
      })
      .catch(() => {
        // Non-fatal in mocked or offline unit tests
      });
    return () => {
      cancelled = true;
    };
  }, [api, symbol, segment]);

  useEffect(() => {
    let cancelled = false;
    setIsLoadingHistory(true);
    api
      .fetchBacktestRuns(25)
      .then((runs) => {
        if (!cancelled) setHistory(runs);
      })
      .catch(() => {
        // Non-fatal if no runs exist
      })
      .finally(() => {
        if (!cancelled) setIsLoadingHistory(false);
      });
    return () => {
      cancelled = true;
    };
  }, [api]);

  async function handleRunBacktest() {
    const cleanSym = symbol.trim().toUpperCase();
    if (!cleanSym) return;
    setIsRunning(true);
    setError(null);

    const parsedSttRatio = Math.max(0, Number.parseFloat(sttSellPctStr || "0") / 100);
    const parsedBrokerage = Math.max(0, Number.parseFloat(brokerageStr || "20"));
    const parsedSlippage = Math.max(0, Number.parseFloat(slippageValStr || "2"));
    const parsedCapital = Math.max(10_000, Number.parseFloat(initialCapitalStr || "1000000"));
    const parsedLotSize = Math.max(1, Number.parseInt(lotSizeStr || "1", 10) || 1);
    const parsedMcRuns = Math.min(25_000, Math.max(1_000, Number.parseInt(mcRunsStr || "10000", 10)));
    const parsedSeed = Math.max(0, Number.parseInt(randomSeedStr || "42", 10));

    try {
      const res = await api.runBacktest({
        symbol: cleanSym,
        exchange,
        segment,
        strategy_key: "sahil_5param",
        style_profile: styleProfile,
        initial_capital: parsedCapital,
        tick_size: 0.05,
        lot_size: parsedLotSize,
        directions: directions.length > 0 ? directions : ["LONG", "SHORT"],
        random_seed: parsedSeed,
        mc_runs: parsedMcRuns,
        mc_mode: mcMode,
        cost_overrides: {
          stt_sell_pct: Number.isFinite(parsedSttRatio) ? parsedSttRatio : null,
          brokerage_flat: Number.isFinite(parsedBrokerage) ? parsedBrokerage : null,
          slippage_mode: slippageMode,
          slippage_value: Number.isFinite(parsedSlippage) ? parsedSlippage : null,
          include_dp_charges: includeDp,
        },
      });
      setReport(res);
      const runs = await api.fetchBacktestRuns(25);
      setHistory(runs);
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Backtest execution failed");
    } finally {
      setIsRunning(false);
    }
  }

  return (
    <div className="space-y-4" data-testid="screen-backtest-lab">
      {/* Header & Tabs */}
      <div className="bento-card flex flex-wrap items-center justify-between gap-3 px-4 py-3">
        <div>
          <h1 className="text-base font-semibold text-slate-100">
            Sahil 5-Param MTF — Backtest Lab &amp; 10,000-Run Monte Carlo
          </h1>
          <p className="text-xs text-slate-400">
            {exchange} {segment} • {styleMeta.label} ({styleMeta.trendTf} / {styleMeta.momentumTf} /{" "}
            {styleMeta.execTf}) • Conservative Same-Bar SL-First Execution
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <input
            type="text"
            aria-label="Backtest Symbol"
            value={symbol}
            onChange={(e) => setSymbol(e.target.value)}
            className="tabular-mono w-32 rounded-lg border border-[#1F2937] bg-[#0B0F17] px-2.5 py-1.5 text-xs font-bold text-slate-100 uppercase"
          />
          <button
            type="button"
            onClick={handleRunBacktest}
            disabled={isRunning}
            data-testid="run-backtest-btn"
            className="inline-flex items-center gap-1.5 rounded-lg bg-[#10B981] px-3.5 py-1.5 text-xs font-bold text-slate-950 transition hover:bg-emerald-400 disabled:opacity-60"
          >
            <Play className="h-3.5 w-3.5" aria-hidden="true" />
            {isRunning ? "Running 10k Sim…" : "Run Backtest"}
          </button>
        </div>
      </div>

      {/* 4 TradingView-Style Tabs */}
      <div
        role="tablist"
        aria-label="Backtest Report Tabs"
        className="flex flex-wrap items-center gap-1 rounded-xl border border-[#1F2937] bg-[#111827] p-1"
      >
        {(
          [
            { id: "overview", label: "Overview" },
            { id: "summary", label: "Performance Summary" },
            { id: "trades", label: "List of Trades" },
            { id: "properties", label: "Properties" },
          ] as const
        ).map((tab) => (
          <button
            key={tab.id}
            type="button"
            role="tab"
            aria-selected={activeTab === tab.id}
            onClick={() => setActiveTab(tab.id)}
            className={`rounded-lg px-3.5 py-1.5 text-xs font-semibold transition ${
              activeTab === tab.id
                ? "bg-[#06B6D4] text-slate-950"
                : "text-slate-300 hover:bg-slate-800/70"
            }`}
          >
            {tab.label}
          </button>
        ))}
      </div>

      <div className="grid grid-cols-1 gap-4 xl:grid-cols-12">
        {/* Left 9-col: Active Tab Output */}
        <div className="space-y-4 xl:col-span-9">
          {error && (
            <div role="alert" className="rounded-lg border border-red-500/40 bg-red-950/40 px-4 py-3 text-xs text-red-200">
              {error}
            </div>
          )}

          {isRunning ? (
            <div className="bento-card space-y-3 p-4" aria-busy="true" data-testid="backtest-skeleton">
              <div className="grid grid-cols-3 gap-3">
                <div className="h-20 animate-pulse rounded-lg bg-[#0B0F17]" />
                <div className="h-20 animate-pulse rounded-lg bg-[#0B0F17]" />
                <div className="h-20 animate-pulse rounded-lg bg-[#0B0F17]" />
              </div>
              <div className="h-44 animate-pulse rounded-lg bg-[#0B0F17]" />
              <div className="h-44 animate-pulse rounded-lg bg-[#0B0F17]" />
            </div>
          ) : !report ? (
            <div
              data-testid="empty-backtest-cta"
              className="bento-card flex flex-col items-center justify-center p-8 text-center"
            >
              <p className="text-sm font-semibold text-slate-100">
                No Backtest Report Generated Yet
              </p>
              <p className="mt-1 max-w-lg text-xs text-slate-400">
                Run a look-ahead-free MTF backtest against the local Parquet candle store using April 1,
                2026 Indian statutory charges (0.05% Futures Sell STT / 0.10% CNC) and 10,000-run Monte
                Carlo resampling.
              </p>
              <button
                type="button"
                onClick={handleRunBacktest}
                className="mt-4 rounded-lg bg-[#10B981] px-4 py-2 text-xs font-bold text-slate-950 hover:bg-emerald-400"
              >
                Run Sahil 5-Param Backtest Now
              </button>

              {!isLoadingHistory && history.length > 0 && (
                <div className="mt-6 w-full text-left">
                  <h2 className="mb-2 text-xs font-semibold uppercase tracking-wider text-slate-400">
                    Recent Persisted Runs ({history.length})
                  </h2>
                  <div className="overflow-x-auto rounded-lg border border-[#1F2937] bg-[#0B0F17]">
                    <table className="w-full text-left text-xs">
                      <thead>
                        <tr className="border-b border-[#1F2937] text-[11px] text-slate-400">
                          <th scope="col" className="px-3 py-2">
                            Symbol
                          </th>
                          <th scope="col" className="px-3 py-2">
                            Style
                          </th>
                          <th scope="col" className="px-3 py-2">
                            Window
                          </th>
                          <th scope="col" className="px-3 py-2">
                            Cost Schedule
                          </th>
                          <th scope="col" className="px-3 py-2">
                            Seed
                          </th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-[#1F2937]/60">
                        {history.slice(0, 5).map((run) => (
                          <tr key={run.id}>
                            <td className="px-3 py-2 font-semibold text-slate-100">
                              {run.universe_name}
                            </td>
                            <td className="px-3 py-2 text-slate-300">{run.style_profile}</td>
                            <td className="tabular-mono px-3 py-2 text-slate-400">
                              {run.start_date} → {run.end_date}
                            </td>
                            <td className="tabular-mono px-3 py-2 text-cyan-300">
                              {run.cost_schedule_version}
                            </td>
                            <td className="tabular-mono px-3 py-2 text-slate-300">{run.random_seed}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>
              )}
            </div>
          ) : (
            <div className="space-y-4">
              {report.warnings.length > 0 && (
                <div className="rounded-lg border border-[#F59E0B]/40 bg-[#F59E0B]/10 px-4 py-2 text-xs text-amber-100">
                  {report.warnings.map((w, idx) => (
                    <p key={idx}>{w}</p>
                  ))}
                </div>
              )}

              {activeTab === "overview" && (
                <div className="bento-card space-y-4 p-4">
                  <div className="grid grid-cols-2 gap-3 md:grid-cols-3 lg:grid-cols-6">
                    <div className="rounded-lg border border-[#1F2937] bg-[#0B0F17] p-3">
                      <div className="text-[11px] text-slate-400">Net Profit</div>
                      <div
                        className={`tabular-mono mt-1 text-sm font-bold ${
                          report.overview.net_profit >= 0 ? "text-[#10B981]" : "text-[#EF4444]"
                        }`}
                      >
                        {formatInr(report.overview.net_profit, 0)}
                      </div>
                      <div className="tabular-mono text-[10px] text-slate-400">
                        {formatNum(report.overview.net_profit_pct)}%
                      </div>
                    </div>
                    <div className="rounded-lg border border-[#1F2937] bg-[#0B0F17] p-3">
                      <div className="text-[11px] text-slate-400">Profit Factor</div>
                      <div className="tabular-mono mt-1 text-sm font-bold text-slate-100">
                        {formatNum(report.overview.profit_factor)}
                      </div>
                      <div className="tabular-mono text-[10px] text-slate-400">
                        Win Rate {formatNum(report.overview.win_rate_pct, 1)}%
                      </div>
                    </div>
                    <div className="rounded-lg border border-[#1F2937] bg-[#0B0F17] p-3">
                      <div className="text-[11px] text-slate-400">Max Drawdown</div>
                      <div className="tabular-mono mt-1 text-sm font-bold text-[#EF4444]">
                        -{formatNum(report.overview.max_drawdown_pct, 2)}%
                      </div>
                      <div className="tabular-mono text-[10px] text-slate-400">
                        {report.overview.total_trades} trades
                      </div>
                    </div>
                    <div className="rounded-lg border border-[#1F2937] bg-[#0B0F17] p-3">
                      <div className="text-[11px] text-slate-400">Skewness</div>
                      <div className="tabular-mono mt-1 text-sm font-bold text-[#10B981]">
                        {formatNum(report.overview.skewness, 3)}
                      </div>
                      <div className="text-[10px] text-slate-400">Fisher-Pearson</div>
                    </div>
                    <div className="rounded-lg border border-[#1F2937] bg-[#0B0F17] p-3">
                      <div className="text-[11px] text-slate-400">Coeff. of Variation</div>
                      <div className="tabular-mono mt-1 text-sm font-bold text-slate-100">
                        {report.overview.coeff_of_variation !== null
                          ? formatNum(report.overview.coeff_of_variation, 2)
                          : report.overview.cv_status}
                      </div>
                      <div className="text-[10px] text-slate-400">{report.overview.cv_status}</div>
                    </div>
                    <div className="rounded-lg border border-[#1F2937] bg-[#0B0F17] p-3">
                      <div className="text-[11px] text-slate-400">Expense Ratio</div>
                      <div className="tabular-mono mt-1 text-sm font-bold text-[#F59E0B]">
                        {report.overview.expense_ratio_gross_pct !== null
                          ? `${formatNum(report.overview.expense_ratio_gross_pct, 2)}%`
                          : "—"}
                      </div>
                      <div className="text-[10px] text-slate-400">Statutory + Slippage</div>
                    </div>
                  </div>

                  <EquityCurveSvg
                    equityCurve={report.overview.equity_curve}
                    initialCapital={report.overview.initial_capital}
                  />
                  <MonteCarloFanSvg mc={report.monte_carlo} />
                </div>
              )}

              {activeTab === "summary" && (
                <div className="bento-card overflow-x-auto p-4">
                  <h2 className="mb-3 text-sm font-semibold text-slate-100">
                    12-Metric Sahil P&amp;L Audit (All / Long / Short)
                  </h2>
                  <table className="w-full border-collapse text-left text-xs">
                    <thead>
                      <tr className="border-b border-[#1F2937] text-[11px] uppercase text-slate-400">
                        <th scope="col" className="py-2 pr-4">
                          Metric
                        </th>
                        <th scope="col" className="py-2 pr-4">
                          All Trades
                        </th>
                        <th scope="col" className="py-2 pr-4">
                          Long Only
                        </th>
                        <th scope="col" className="py-2">
                          Short Only
                        </th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-[#1F2937]/70">
                      {AUDIT_METRICS.map((metric) => {
                        const allRow = report.performance_summary.all;
                        const longRow = report.performance_summary.long;
                        const shortRow = report.performance_summary.short;
                        return (
                          <tr key={metric.key}>
                            <td className="py-2 pr-4 font-medium text-slate-300">{metric.label}</td>
                            <td className="tabular-mono py-2 pr-4 text-slate-100">
                              {allRow ? metric.format(allRow) : "—"}
                            </td>
                            <td className="tabular-mono py-2 pr-4 text-[#10B981]">
                              {longRow ? metric.format(longRow) : "—"}
                            </td>
                            <td className="tabular-mono py-2 text-[#F59E0B]">
                              {shortRow ? metric.format(shortRow) : "—"}
                            </td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
              )}

              {activeTab === "trades" && (
                <div className="bento-card overflow-x-auto p-4">
                  <h2 className="mb-3 text-sm font-semibold text-slate-100">
                    Simulated List of Trades ({report.list_of_trades.length})
                  </h2>
                  {report.list_of_trades.length === 0 ? (
                    <p className="text-xs text-slate-400">No trades executed in this window.</p>
                  ) : (
                    <table className="w-full border-collapse text-left text-xs">
                      <thead>
                        <tr className="border-b border-[#1F2937] text-[11px] uppercase text-slate-400">
                          <th scope="col" className="py-2 pr-3">
                            #
                          </th>
                          <th scope="col" className="py-2 pr-3">
                            Dir
                          </th>
                          <th scope="col" className="py-2 pr-3">
                            Entry / Exit
                          </th>
                          <th scope="col" className="py-2 pr-3">
                            Qty (L1/L2)
                          </th>
                          <th scope="col" className="py-2 pr-3">
                            Trail Status
                          </th>
                          <th scope="col" className="py-2 pr-3">
                            Charges
                          </th>
                          <th scope="col" className="py-2 pr-3">
                            Net P&amp;L
                          </th>
                          <th scope="col" className="py-2">
                            Realized R
                          </th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-[#1F2937]/70">
                        {report.list_of_trades.map((tr) => (
                          <tr key={tr.trade_id}>
                            <td className="tabular-mono py-2 pr-3 text-slate-400">#{tr.trade_id}</td>
                            <td className="py-2 pr-3 font-bold text-slate-100">{tr.direction}</td>
                            <td className="tabular-mono py-2 pr-3 text-slate-200">
                              {formatNum(tr.entry_price)} → {formatNum(tr.lot2_exit_price)}
                              <div className="text-[10px] text-slate-400">{tr.exit_reason}</div>
                            </td>
                            <td className="tabular-mono py-2 pr-3 text-slate-300">
                              {tr.total_qty} ({tr.lot1_qty}/{tr.lot2_qty})
                            </td>
                            <td className="py-2 pr-3">
                              {tr.breakeven_trailed ? (
                                <span className="rounded bg-[#06B6D4]/20 px-1.5 py-0.5 text-[10px] font-semibold text-[#06B6D4]">
                                  Breakeven-Trailed
                                </span>
                              ) : (
                                <span className="text-[11px] text-slate-400">Initial Stop</span>
                              )}
                            </td>
                            <td className="tabular-mono py-2 pr-3 text-[#F59E0B]">
                              {formatInr(tr.total_charges)}
                            </td>
                            <td
                              className={`tabular-mono py-2 pr-3 font-semibold ${
                                tr.net_pnl >= 0 ? "text-[#10B981]" : "text-[#EF4444]"
                              }`}
                            >
                              {formatInr(tr.net_pnl)}
                            </td>
                            <td className="tabular-mono py-2 text-slate-100">
                              {formatNum(tr.realized_r)}R
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  )}
                </div>
              )}

              {activeTab === "properties" && (
                <div className="bento-card p-4">
                  <h2 className="mb-3 text-sm font-semibold text-slate-100">
                    Reproducibility Hash &amp; Properties (BT-002)
                  </h2>
                  <dl className="tabular-mono grid grid-cols-1 gap-2 text-xs md:grid-cols-2">
                    <div className="rounded border border-[#1F2937] bg-[#0B0F17] p-2.5">
                      <dt className="text-slate-400">Parquet Data SHA-256</dt>
                      <dd className="mt-0.5 break-all text-slate-100">{report.data_hash}</dd>
                    </div>
                    <div className="rounded border border-[#1F2937] bg-[#0B0F17] p-2.5">
                      <dt className="text-slate-400">Engine / Cost Schedule</dt>
                      <dd className="mt-0.5 text-slate-100">
                        v{report.engine_version} • {report.cost_schedule_version}
                      </dd>
                    </div>
                    <div className="rounded border border-[#1F2937] bg-[#0B0F17] p-2.5">
                      <dt className="text-slate-400">Random Seed / MC</dt>
                      <dd className="mt-0.5 text-slate-100">
                        seed={report.random_seed} • {report.monte_carlo.n_runs} runs ({report.monte_carlo.mode})
                      </dd>
                    </div>
                    <div className="rounded border border-[#1F2937] bg-[#0B0F17] p-2.5">
                      <dt className="text-slate-400">Date Range</dt>
                      <dd className="mt-0.5 text-slate-100">
                        {String(report.properties.start_date ?? "—")} →{" "}
                        {String(report.properties.end_date ?? "—")}
                      </dd>
                    </div>
                    <div className="rounded border border-[#1F2937] bg-[#0B0F17] p-2.5">
                      <dt className="text-slate-400">Contract Lot Size</dt>
                      <dd className="mt-0.5 text-slate-100">
                        {String(report.properties.lot_size ?? 1)} units (
                        {String(report.properties.lot_size_source ?? "EXPLICIT")})
                      </dd>
                    </div>
                  </dl>
                </div>
              )}
            </div>
          )}
        </div>

        {/* Right 3-col: April 1, 2026 Cost & Slippage Controls Drawer (UI-006 #3) */}
        <aside className="bento-card space-y-3 p-4 xl:col-span-3" data-testid="cost-drawer">
          <div className="flex items-center justify-between border-b border-[#1F2937] pb-2.5">
            <div className="flex items-center gap-2">
              <SlidersHorizontal className="h-4 w-4 text-[#06B6D4]" aria-hidden="true" />
              <h2 className="text-sm font-semibold text-slate-100">Cost &amp; Slippage Drawer</h2>
            </div>
            <span className="rounded bg-[#06B6D4]/15 px-1.5 py-0.5 text-[10px] font-bold text-[#06B6D4]">
              Apr 1, 2026
            </span>
          </div>

          <div className="space-y-2.5 text-xs">
            <div>
              <label htmlFor="cost-stt-sell" className="block text-[11px] text-slate-400">
                Sell STT (%) — {segment === "FNO" ? "0.05% Futures default" : "0.10% CNC default"}
              </label>
              <input
                id="cost-stt-sell"
                type="number"
                step="0.005"
                min="0"
                max="5"
                value={sttSellPctStr}
                onChange={(e) => setSttSellPctStr(e.target.value)}
                className="tabular-mono mt-1 w-full rounded border border-[#1F2937] bg-[#0B0F17] px-2.5 py-1.5 text-xs text-slate-100"
              />
            </div>

            <div>
              <label htmlFor="cost-brokerage" className="block text-[11px] text-slate-400">
                Groww Brokerage (INR / order)
              </label>
              <input
                id="cost-brokerage"
                type="number"
                step="1"
                min="0"
                value={brokerageStr}
                onChange={(e) => setBrokerageStr(e.target.value)}
                className="tabular-mono mt-1 w-full rounded border border-[#1F2937] bg-[#0B0F17] px-2.5 py-1.5 text-xs text-slate-100"
              />
            </div>

            <div className="grid grid-cols-2 gap-2">
              <div>
                <label htmlFor="cost-slippage-mode" className="block text-[11px] text-slate-400">
                  Slippage Mode
                </label>
                <select
                  id="cost-slippage-mode"
                  value={slippageMode}
                  onChange={(e) =>
                    setSlippageMode(e.target.value as "ticks" | "rupees" | "percent")
                  }
                  className="mt-1 w-full rounded border border-[#1F2937] bg-[#0B0F17] px-2 py-1.5 text-xs text-slate-100"
                >
                  <option value="ticks">Ticks</option>
                  <option value="rupees">INR</option>
                  <option value="percent">%</option>
                </select>
              </div>
              <div>
                <label htmlFor="cost-slippage-val" className="block text-[11px] text-slate-400">
                  Slippage Value
                </label>
                <input
                  id="cost-slippage-val"
                  type="number"
                  step="0.5"
                  min="0"
                  value={slippageValStr}
                  onChange={(e) => setSlippageValStr(e.target.value)}
                  className="tabular-mono mt-1 w-full rounded border border-[#1F2937] bg-[#0B0F17] px-2 py-1.5 text-xs text-slate-100"
                />
              </div>
            </div>

            <div>
              <label htmlFor="bt-capital" className="block text-[11px] text-slate-400">
                Initial Capital (INR)
              </label>
              <input
                id="bt-capital"
                type="number"
                step="10000"
                min="10000"
                value={initialCapitalStr}
                onChange={(e) => setInitialCapitalStr(e.target.value)}
                className="tabular-mono mt-1 w-full rounded border border-[#1F2937] bg-[#0B0F17] px-2.5 py-1.5 text-xs text-slate-100"
              />
            </div>

            <div>
              <label
                htmlFor="bt-lot-size"
                className="flex items-center justify-between text-[11px] text-slate-400"
              >
                <span>F&amp;O Contract Lot Size</span>
                {segment === "FNO" && (
                  <span className="tabular-mono text-[10px] text-[#06B6D4]">
                    {lotMeta?.effective_month ? `NSE ${lotMeta.effective_month}` : "Auto (NSE)"}
                  </span>
                )}
              </label>
              <input
                id="bt-lot-size"
                data-testid="bt-lot-size"
                type="number"
                step="1"
                min="1"
                value={lotSizeStr}
                onChange={(e) => setLotSizeStr(e.target.value)}
                className="tabular-mono mt-1 w-full rounded border border-[#1F2937] bg-[#0B0F17] px-2.5 py-1.5 text-xs text-slate-100"
              />
            </div>

            <div className="grid grid-cols-2 gap-2">
              <div>
                <label htmlFor="mc-mode" className="block text-[11px] text-slate-400">
                  MC Method
                </label>
                <select
                  id="mc-mode"
                  value={mcMode}
                  onChange={(e) => setMcMode(e.target.value as "bootstrap" | "permutation")}
                  className="mt-1 w-full rounded border border-[#1F2937] bg-[#0B0F17] px-2 py-1.5 text-xs text-slate-100"
                >
                  <option value="bootstrap">Bootstrap</option>
                  <option value="permutation">Permutation</option>
                </select>
              </div>
              <div>
                <label htmlFor="mc-runs" className="block text-[11px] text-slate-400">
                  MC Runs / Seed
                </label>
                <div className="mt-1 flex gap-1">
                  <input
                    id="mc-runs"
                    type="number"
                    min="1000"
                    max="25000"
                    step="1000"
                    value={mcRunsStr}
                    onChange={(e) => setMcRunsStr(e.target.value)}
                    className="tabular-mono w-full rounded border border-[#1F2937] bg-[#0B0F17] px-1.5 py-1.5 text-xs text-slate-100"
                  />
                  <input
                    aria-label="Monte Carlo Seed"
                    type="number"
                    min="0"
                    value={randomSeedStr}
                    onChange={(e) => setRandomSeedStr(e.target.value)}
                    className="tabular-mono w-14 rounded border border-[#1F2937] bg-[#0B0F17] px-1.5 py-1.5 text-xs text-slate-100"
                  />
                </div>
              </div>
            </div>

            <label className="flex items-center gap-2 text-xs text-slate-300">
              <input
                type="checkbox"
                checked={includeDp}
                onChange={(e) => setIncludeDp(e.target.checked)}
              />
              Include CNC DP Charge (₹15.93 + GST)
            </label>

            <div className="flex items-center gap-3 pt-1 text-xs text-slate-300">
              <label className="inline-flex items-center gap-1.5">
                <input
                  type="checkbox"
                  checked={directions.includes("LONG")}
                  onChange={(e) =>
                    setDirections((prev) =>
                      e.target.checked
                        ? Array.from(new Set([...prev, "LONG"]))
                        : prev.filter((d) => d !== "LONG"),
                    )
                  }
                />
                LONG
              </label>
              <label className="inline-flex items-center gap-1.5">
                <input
                  type="checkbox"
                  checked={directions.includes("SHORT")}
                  onChange={(e) =>
                    setDirections((prev) =>
                      e.target.checked
                        ? Array.from(new Set([...prev, "SHORT"]))
                        : prev.filter((d) => d !== "SHORT"),
                    )
                  }
                />
                SHORT
              </label>
            </div>
          </div>
        </aside>
      </div>
    </div>
  );
}
