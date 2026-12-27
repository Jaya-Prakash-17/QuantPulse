import { useEffect, useMemo, useRef, useState } from "react";
import type { KeyboardEvent } from "react";
import { Panel, Group, Separator } from "react-resizable-panels";
import {
  BookmarkPlus,
  Calculator,
  Download,
  Layers,
  Loader2,
  Play,
  SlidersHorizontal,
  X,
} from "lucide-react";

import type { QuantPulseApiClient } from "../api/client";
import { ApiError } from "../api/client";
import {
  DEFAULT_SCAN_SYMBOLS,
  formatHoldingDuration,
  formatInr,
  formatIstDateTime,
  formatNum,
  getStyleMeta,
} from "../constants/styles";
import { useQuantStore } from "../store/useQuantStore";
import type {
  BacktestReportResponse,
  BacktestRunHistoryItem,
  BacktestSavedPreset,
  BatchBacktestPayload,
  BatchBacktestResponse,
  BatchBacktestStatusResponse,
  ChartCandlePoint,
  ChartInterval,
  Direction,
  Exchange,
  FnoLotSizeResponse,
  InstrumentMode,
  OptionsBacktestAudit,
  OptionsBacktestConfigPayload,
  RiskCapitalMode,
  SahilParamsPayload,
  Segment,
  SimulatedBacktestTrade,
  StyleProfile,
  TwelveMetricAudit,
} from "../types/api";
import { EquityCurveSvg, MonteCarloFanSvg } from "./BacktestChartsSvg";
import { BacktestTradeChart } from "./BacktestTradeChart";

type BacktestTab = "overview" | "summary" | "trades" | "monte_carlo" | "properties";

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

const DEFAULT_SLIPPAGE_BY_MODE: Record<"ticks" | "rupees" | "percent", string> = {
  ticks: "2",
  rupees: "0.10",
  percent: "0.05",
};

const DEFAULT_SAHIL_PARAMS: SahilParamsPayload = {
  adx_min: 25,
  adx_max: 75,
  di_dom_min: 25,
  di_opp_max: 20,
  momentum_oscillator: "RSI5",
  rsi_period: 5,
  rsi_oversold: 30,
  rsi_overbought: 70,
  reclaim_enabled: true,
  reclaim_lookback: 3,
  reclaim_min_rsi: 30,
  reclaim_max_rsi: 45,
  atr_period: 5,
  require_r5_candle: false,
  lot1_rr: 1.5,
  sl_mode: "atr",
  swing_lookback: 7,
  sl_buffer_atr: 0.25,
  min_sl_pct: 0.0,
  max_sl_pct: 8.0,
  candle_tier_filter: "OFF",
  candle_confirm_mode: "high_break_stop",
  runner_trail_mode: "atr_pivot",
  skip_last_15m_entries: false,
  skip_midday_chop: false,
  morning_only_entries: false,
  use_ranked_patterns: false,
  regime_gate_enabled: false,
  regime_gate_mode: "off",
  block_opposing_divergence: false,
};

const DEFAULT_MASTER_CUSTOM_PARAMS: SahilParamsPayload = {
  ...DEFAULT_SAHIL_PARAMS,
  sl_mode: "daily_swing_low",
  swing_lookback: 5,
  sl_buffer_atr: 0.25,
  min_sl_pct: 4.0,
  max_sl_pct: 8.0,
  lot1_rr: 2.0,
  candle_tier_filter: "TIER_1_2",
  candle_confirm_mode: "high_break_stop",
  runner_trail_mode: "daily_swing_low",
  skip_last_15m_entries: true,
  skip_midday_chop: true,
  morning_only_entries: false,
  use_ranked_patterns: true,
  regime_gate_enabled: true,
  regime_gate_mode: "ema_20_50_200",
  block_opposing_divergence: true,
};

const DEFAULT_SAHIL_AUDIT_PARAMS: SahilParamsPayload = {
  ...DEFAULT_SAHIL_PARAMS,
  adx_min: 25,
  adx_max: 75,
  di_dom_min: 25,
  di_opp_max: 20,
  require_r5_candle: true,
  lot1_rr: 1.5,
  sl_mode: "atr",
  regime_gate_enabled: true,
  regime_gate_mode: "ema_50_200",
};

const DEFAULT_GFS_PARAMS: SahilParamsPayload = {
  ...DEFAULT_SAHIL_PARAMS,
  sl_mode: "daily_swing_low",
  swing_lookback: 5,
  sl_buffer_atr: 0.25,
  min_sl_pct: 4.0,
  max_sl_pct: 8.0,
  lot1_rr: 2.0,
  candle_tier_filter: "OFF",
  candle_confirm_mode: "high_break_stop",
  runner_trail_mode: "daily_swing_low",
  skip_last_15m_entries: false,
  skip_midday_chop: false,
  morning_only_entries: false,
  use_ranked_patterns: true,
  regime_gate_enabled: true,
  regime_gate_mode: "ema_50_200",
  block_opposing_divergence: false,
};

const DEFAULT_SCANNER_REGIME_PARAMS: SahilParamsPayload = {
  ...DEFAULT_SAHIL_PARAMS,
  regime_gate_enabled: true,
  regime_gate_mode: "ema_20_50_200",
  block_opposing_divergence: true,
};

const REGIME_WARNING_SCANNERS = new Set(["adx_3atr_swing", "mod_bb_pullback", "range_retest"]);

const BUILTIN_PRESETS: ReadonlyArray<BacktestSavedPreset> = [
  {
    id: "builtin-master-sl4-t12-exp",
    name: "MASTER SL4 T12 Exp (PF 2.25)",
    strategyKey: "master_mtf_custom",
    styleProfile: "positional",
    directions: ["LONG"],
    riskCapitalMode: "DEDICATED_RISK",
    sahilParams: DEFAULT_MASTER_CUSTOM_PARAMS,
  },
  {
    id: "builtin-sahil-adx25-r5",
    name: "MASTER V2.1 ADX25 R5 (PF 2.13)",
    strategyKey: "sahil_5param",
    styleProfile: "positional",
    directions: ["LONG"],
    riskCapitalMode: "DEDICATED_RISK",
    sahilParams: DEFAULT_SAHIL_AUDIT_PARAMS,
  },
  {
    id: "builtin-test-b-winner",
    name: "MASTER TestB SL3 T1 (PF 1.88, -5.1% DD)",
    strategyKey: "master_mtf_custom",
    styleProfile: "positional",
    directions: ["LONG"],
    riskCapitalMode: "DEDICATED_RISK",
    sahilParams: {
      ...DEFAULT_MASTER_CUSTOM_PARAMS,
      min_sl_pct: 3.0,
      candle_tier_filter: "TIER_1",
    },
  },
  {
    id: "builtin-gfs-advance",
    name: "GFS Advance SL4 (Q2/Q4)",
    strategyKey: "gfs_advance",
    styleProfile: "positional",
    directions: ["LONG"],
    riskCapitalMode: "DEDICATED_RISK",
    sahilParams: DEFAULT_GFS_PARAMS,
  },
  {
    id: "builtin-gfs-standard",
    name: "GFS Standard SL4 (Q3)",
    strategyKey: "gfs_standard",
    styleProfile: "positional",
    directions: ["LONG"],
    riskCapitalMode: "DEDICATED_RISK",
    sahilParams: DEFAULT_GFS_PARAMS,
  },
];

const COMBINED_TRADES_PAGE_SIZE = 50;

function tradeQuarter(utcIso?: string | null): string {
  if (!utcIso || utcIso.length < 7) return "—";
  const year = utcIso.slice(0, 4);
  const month = Number.parseInt(utcIso.slice(5, 7), 10);
  if (!Number.isFinite(month) || month < 1 || month > 12) return "—";
  return `${year}-Q${Math.floor((month - 1) / 3) + 1}`;
}

function tradeSlPct(tr: SimulatedBacktestTrade): number {
  if (!Number.isFinite(tr.entry_price) || tr.entry_price <= 0) return 0;
  return (Math.abs(tr.entry_price - tr.initial_sl) / tr.entry_price) * 100;
}

export function BacktestLab({
  api,
  exchange,
  segment,
  styleProfile,
  initialSymbol,
}: BacktestLabProps) {
  const styleMeta = getStyleMeta(styleProfile);
  const {
    savedBacktestPresets,
    saveBacktestPreset,
    deleteBacktestPreset,
    openQuickCalc,
    setStyleProfile,
  } = useQuantStore();
  const [mode, setMode] = useState<"single" | "batch">("single");
  const [batchView, setBatchView] = useState<"leaderboard" | "trades">("leaderboard");
  const [activeTab, setActiveTab] = useState<BacktestTab>("overview");
  const [symbol, setSymbol] = useState<string>(initialSymbol ?? DEFAULT_SCAN_SYMBOLS[segment][0]);
  const [initialCapitalStr, setInitialCapitalStr] = useState<string>("1000000");
  const [lotSizeStr, setLotSizeStr] = useState<string>("1");
  const [lotSizeLoading, setLotSizeLoading] = useState<boolean>(false);
  const [lotSizeEdited, setLotSizeEdited] = useState<boolean>(false);
  const [lotMeta, setLotMeta] = useState<FnoLotSizeResponse | null>(null);

  // April 1, 2026 Cost & Slippage Controls
  const [sttSellPctStr, setSttSellPctStr] = useState<string>(segment === "FNO" ? "0.05" : "0.10");
  const [brokerageStr, setBrokerageStr] = useState<string>("20");
  const [slippageMode, setSlippageMode] = useState<"ticks" | "rupees" | "percent">("percent");
  const [slippageValStr, setSlippageValStr] = useState<string>("0.05");
  const [includeDp, setIncludeDp] = useState<boolean>(segment === "CASH");
  const [mcMode, setMcMode] = useState<"bootstrap" | "permutation">("bootstrap");
  const [mcRunsStr, setMcRunsStr] = useState<string>("10000");
  const [randomSeedStr, setRandomSeedStr] = useState<string>("42");
  const [simulateRollover, setSimulateRollover] = useState<boolean>(segment === "FNO");
  const [rolloverBasisPctStr, setRolloverBasisPctStr] = useState<string>("0.55");
  const [rolloverFlatStr, setRolloverFlatStr] = useState<string>("0");
  const [immediateBreakevenOnLot1, setImmediateBreakevenOnLot1] = useState<boolean>(true);
  const [riskCapitalMode, setRiskCapitalMode] = useState<RiskCapitalMode>("CONSERVATIVE");
  const [instrumentMode, setInstrumentMode] = useState<InstrumentMode>("UNDERLYING");
  const [optStrikeTier, setOptStrikeTier] = useState<"ITM_1" | "ATM" | "OTM_1">("ATM");
  const [optMinDteStr, setOptMinDteStr] = useState<string>("10");
  const [optCutoffDteStr, setOptCutoffDteStr] = useState<string>("2");
  const [optSlippagePctStr, setOptSlippagePctStr] = useState<string>("1.0");
  const [optMinOiStr, setOptMinOiStr] = useState<string>("500");
  const [optMinVolStr, setOptMinVolStr] = useState<string>("25");
  const [optMaxIvpStr, setOptMaxIvpStr] = useState<string>("");
  const [optMaxCapPctStr, setOptMaxCapPctStr] = useState<string>("5.0");
  const [optTp1PctStr, setOptTp1PctStr] = useState<string>("100");
  const [optTrailBeAfterTp1, setOptTrailBeAfterTp1] = useState<boolean>(true);
  const [optSlPctStr, setOptSlPctStr] = useState<string>("40");
  const [optMaxHoldDaysStr, setOptMaxHoldDaysStr] = useState<string>("15");
  const [optSizingMode, setOptSizingMode] = useState<"RISK_1R" | "CAPITAL_PCT">("RISK_1R");
  const [optLot1Partial, setOptLot1Partial] = useState<boolean>(true);
  const [optTrailBe, setOptTrailBe] = useState<boolean>(true);
  const [directions, setDirections] = useState<Direction[]>(["LONG", "SHORT"]);

  function handleInstrumentModeChange(next: InstrumentMode) {
    setInstrumentMode(next);
    if (
      next === "OPTIONS_BUY" &&
      (styleProfile === "swing_core" ||
        styleProfile === "day_trading" ||
        styleProfile === "scalping")
    ) {
      setStyleProfile("positional");
    }
  }

  function buildOptionsConfig(): OptionsBacktestConfigPayload {
    const rawIvp = optMaxIvpStr.trim();
    const parsedIvp = rawIvp === "" ? null : safeNumber(rawIvp, 70, 0, 100);
    const rawTp1 = optTp1PctStr.trim();
    const parsedTp1 = rawTp1 === "" ? null : safeNumber(rawTp1, 100, 25, 500);
    const rawSl = optSlPctStr.trim();
    const parsedSl = rawSl === "" ? null : safeNumber(rawSl, 40, 15, 80);
    const rawHold = optMaxHoldDaysStr.trim();
    const parsedHold = rawHold === "" ? null : safeInt(rawHold, 15, 3, 60);
    return {
      strike_tier: optStrikeTier,
      min_entry_dte: safeInt(optMinDteStr, 10, 1, 90),
      forced_exit_dte: safeInt(optCutoffDteStr, 2, 0, 30),
      option_slippage_pct: safeNumber(optSlippagePctStr, 1.0, 0, 10),
      min_entry_oi: safeInt(optMinOiStr, 500, 0, 10_000_000),
      min_entry_volume_contracts: safeInt(optMinVolStr, 25, 0, 10_000_000),
      max_entry_ivp: parsedIvp,
      max_capital_per_trade_pct: safeNumber(optMaxCapPctStr, 5.0, 0.5, 95),
      option_tp1_pct: parsedTp1,
      trail_runner_to_be_after_tp1: optTrailBeAfterTp1,
      enable_lot1_partial_exit: optLot1Partial,
      trail_runner_option_to_be: optTrailBe,
      option_sl_pct: parsedSl,
      max_hold_days: parsedHold,
      sizing_mode: optSizingMode,
    };
  }

  function computeOptionsBudget() {
    const cap = safeNumber(initialCapitalStr, 1_000_000, 0, 1e12);
    const maxCapPct = safeNumber(optMaxCapPctStr, 5.0, 0.5, 95);
    const maxDeploy = Math.min(cap * (maxCapPct / 100), cap * 0.95);
    const oneR = riskCapitalMode === "DEDICATED_RISK" ? cap / 52 : cap / 520;
    const rawSl = optSlPctStr.trim();
    const slPct = rawSl === "" ? 50 : safeNumber(rawSl, 40, 15, 80);
    const slFrac = Math.max(0.05, slPct / 100);
    const maxLotCost =
      optSizingMode === "RISK_1R" ? Math.min(oneR / slFrac, maxDeploy) : maxDeploy;
    return { cap, maxDeploy, oneR, slPct, maxLotCost };
  }

  function applyRecommendedOptionsSizing() {
    setOptSizingMode("CAPITAL_PCT");
    setOptMaxCapPctStr("10.0");
    setRiskCapitalMode("DEDICATED_RISK");
  }

  function renderOptionsAuditBanner(audit: OptionsBacktestAudit | undefined) {
    if (!audit) return null;
    const totalSkipped =
      audit.skipped_no_data_count +
      audit.skipped_illiquid_count +
      audit.skipped_ivp_count +
      audit.skipped_capital_count;
    const optBudget = computeOptionsBudget();
    return (
      <div className="space-y-1.5">
        <div
          data-testid="options-audit-banner"
          className="tabular-mono flex flex-wrap items-center justify-between gap-2 rounded-lg border border-cyan-500/35 bg-cyan-950/20 px-3 py-1.5 text-[11px] text-cyan-100"
        >
          <div className="flex flex-wrap items-center gap-2">
            <span className="rounded bg-cyan-500/20 px-1.5 py-0.5 text-[10px] font-bold text-cyan-200">
              OPTIONS REALISM AUDIT
            </span>
            <span>
              Real Bhavcopy Exits:{" "}
              <strong className="text-emerald-300">
                {formatNum(audit.real_bhavcopy_exit_pct, 1)}%
              </strong>{" "}
              ({audit.real_bhavcopy_exit_count}/{audit.trades_executed})
            </span>
            <span>
              BS Drift Fallbacks:{" "}
              <strong className="text-amber-300">{audit.bs_drift_fallback_count}</strong>
            </span>
            <span>
              Expiry Cutoffs:{" "}
              <strong className="text-amber-200">{audit.expiry_cutoff_count}</strong>
            </span>
            {(audit.tp1_hit_count ?? 0) > 0 && (
              <span>
                TP1 Hits:{" "}
                <strong className="text-emerald-300">{audit.tp1_hit_count}</strong>
              </span>
            )}
            {(audit.option_sl_exit_count ?? 0) > 0 && (
              <span>
                SL Exits:{" "}
                <strong className="text-rose-300">{audit.option_sl_exit_count}</strong>
              </span>
            )}
            {(audit.time_stop_exit_count ?? 0) > 0 && (
              <span>
                Time Stops:{" "}
                <strong className="text-amber-200">{audit.time_stop_exit_count}</strong>
              </span>
            )}
            {(audit.split_adjusted_trades_count ?? 0) > 0 && (
              <span>
                Split Adj:{" "}
                <strong className="text-cyan-200">{audit.split_adjusted_trades_count}</strong>
              </span>
            )}
            <span>
              Avg Entry IVP:{" "}
              <strong className="text-white">
                {audit.avg_entry_ivp !== null ? `${formatNum(audit.avg_entry_ivp, 1)}%` : "—"}
              </strong>
            </span>
          </div>
          <span className="text-[10px] text-slate-300">
            Skipped ({totalSkipped}): NoData {audit.skipped_no_data_count} • Illiq{" "}
            {audit.skipped_illiquid_count} • IVP {audit.skipped_ivp_count} • Cap{" "}
            {audit.skipped_capital_count}
          </span>
        </div>
        {audit.trades_executed === 0 && audit.skipped_capital_count > 0 && (
          <div
            data-testid="opt-zero-cap-hint"
            className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-amber-500/40 bg-amber-950/30 px-3 py-1.5 text-[11px] text-amber-200"
          >
            <span>
              0 trades executed because{" "}
              <strong>{audit.skipped_capital_count}</strong> signal(s) exceeded your current
              per-lot cap (<strong>₹{Math.round(optBudget.maxLotCost).toLocaleString("en-IN")}</strong>
              ). Switch to <strong>Capital % (10%)</strong> + <strong>DEDICATED_RISK</strong> or
              raise Initial Capital.
            </span>
            <button
              type="button"
              onClick={applyRecommendedOptionsSizing}
              className="rounded border border-amber-400/50 bg-amber-500/20 px-2 py-0.5 text-[10px] font-semibold text-amber-100 hover:bg-amber-500/30"
            >
              Use Recommended Options Sizing
            </button>
          </div>
        )}
      </div>
    );
  }

  function toggleDirection(dir: Direction) {
    setDirections((prev) => {
      if (prev.includes(dir)) {
        return prev.length > 1 ? prev.filter((d) => d !== dir) : prev;
      }
      return [...prev, dir];
    });
  }

  const [strategyKey, setStrategyKey] = useState<string>("master_mtf_custom");
  const [startDate, setStartDate] = useState<string>("2020-01-01");
  const [endDate, setEndDate] = useState<string>("");
  const [cashFallbackOnOversized, setCashFallbackOnOversized] = useState<boolean>(true);
  const [sahilParams, setSahilParams] = useState<SahilParamsPayload>(
    DEFAULT_MASTER_CUSTOM_PARAMS,
  );

  const [report, setReport] = useState<BacktestReportResponse | null>(null);
  const [batchReport, setBatchReport] = useState<BatchBacktestResponse | null>(null);
  const [chartInterval, setChartInterval] = useState<ChartInterval>(
    styleMeta.execTf === "1H" ? "1H" : "1D",
  );
  const [chartCandles, setChartCandles] = useState<ChartCandlePoint[]>([]);
  const [selectedTradeId, setSelectedTradeId] = useState<number | null>(null);
  const [history, setHistory] = useState<BacktestRunHistoryItem[]>([]);
  const [isRunning, setIsRunning] = useState<boolean>(false);
  const [isBatchRunning, setIsBatchRunning] = useState<boolean>(false);
  const [batchProgress, setBatchProgress] = useState<BatchBacktestStatusResponse | null>(null);
  const [isCancellingBatch, setIsCancellingBatch] = useState<boolean>(false);
  const [isChartLoading, setIsChartLoading] = useState<boolean>(false);
  const [isExporting, setIsExporting] = useState<boolean>(false);
  const [showGlobalProps, setShowGlobalProps] = useState<boolean>(false);
  const [savingPreset, setSavingPreset] = useState<boolean>(false);
  const [presetNameInput, setPresetNameInput] = useState<string>("");
  const [tradeSearch, setTradeSearch] = useState<string>("");
  const [tradeDirFilter, setTradeDirFilter] = useState<"ALL" | Direction>("ALL");
  const [tradePatternFilter, setTradePatternFilter] = useState<string>("ALL");
  const [tradeExitFilter, setTradeExitFilter] = useState<string>("ALL");
  const [tradeQuarterFilter, setTradeQuarterFilter] = useState<string>("ALL");
  const [tradeSlFilter, setTradeSlFilter] = useState<"ALL" | "LT2" | "B2_5" | "GT5">("ALL");
  const [tradePage, setTradePage] = useState<number>(1);
  const [error, setError] = useState<string | null>(null);
  const batchPollTimerRef = useRef<number | null>(null);
  const mountedRef = useRef<boolean>(true);
  const activeJobIdRef = useRef<string | null>(null);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      if (batchPollTimerRef.current !== null) {
        window.clearTimeout(batchPollTimerRef.current);
        batchPollTimerRef.current = null;
      }
    };
  }, []);

  useEffect(() => {
    if (initialSymbol) setSymbol(initialSymbol);
  }, [initialSymbol]);

  useEffect(() => {
    setSttSellPctStr(segment === "FNO" ? "0.05" : "0.10");
    setIncludeDp(segment === "CASH");
    setSimulateRollover(segment === "FNO");
  }, [segment]);

  useEffect(() => {
    setChartInterval(styleMeta.execTf === "1H" ? "1H" : "1D");
  }, [styleMeta.execTf]);

  useEffect(() => {
    let cancelled = false;
    api
      .fetchBacktestRuns(25)
      .then((runs) => {
        if (!cancelled) setHistory(runs);
      })
      .catch(() => {});
  return () => {
      cancelled = true;
    };
  }, [api]);

  useEffect(() => {
    const cleanSym = symbol.trim().toUpperCase();
    setLotSizeEdited(false);
    if (segment !== "FNO" || !cleanSym) {
      setLotSizeStr("1");
      setLotMeta(null);
      setLotSizeLoading(false);
      return;
    }
    let cancelled = false;
    setLotSizeLoading(true);
    api
      .fetchFnoLotSize(cleanSym, "FNO")
      .then((info) => {
        if (!cancelled) {
          setLotMeta(info);
          if (info.lot_size > 0) setLotSizeStr(String(info.lot_size));
        }
      })
      .catch(() => {})
      .finally(() => {
        if (!cancelled) setLotSizeLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [api, symbol, segment]);

  async function loadChartForSymbol(
    sym: string,
    intervalOverride?: ChartInterval,
    segmentOverride?: Segment,
  ) {
    const iv: ChartInterval = intervalOverride ?? chartInterval;
    const effSeg: Segment = segmentOverride ?? segment;
    setIsChartLoading(true);
    try {
      const series = await api.fetchChartSeries({
        exchange,
        segment: effSeg,
        interval: iv,
        symbol: sym,
        limit: 5000,
        rsiPeriod: sahilParams.rsi_period,
        atrPeriod: sahilParams.atr_period,
      });
      setChartCandles(series.candles ?? []);
    } catch {
      setChartCandles([]);
    } finally {
      setIsChartLoading(false);
    }
  }

  function handleChartIntervalChange(nextInterval: ChartInterval) {
    setChartInterval(nextInterval);
    const activeSym = (report?.overview.symbol ?? symbol).trim().toUpperCase();
    const activeSeg = report?.overview.segment ?? segment;
    if (activeSym) {
      void loadChartForSymbol(activeSym, nextInterval, activeSeg);
    }
  }

  function safeNumber(raw: string, fallback: number, min: number, max: number): number {
    const n = Number.parseFloat(raw);
    if (!Number.isFinite(n)) return fallback;
    return Math.min(max, Math.max(min, n));
  }

  function safeInt(raw: string, fallback: number, min: number, max: number): number {
    const n = Number.parseInt(raw, 10);
    if (!Number.isFinite(n)) return fallback;
    return Math.min(max, Math.max(min, n));
  }

  function computeSlippageOverride(
    modeVal: "ticks" | "rupees" | "percent",
    rawVal: string,
  ): number {
    if (modeVal === "percent") {
      // Input is percent (e.g. "0.05" = 0.05%); backend expects decimal fraction (0.0005).
      return safeNumber(rawVal, 0.05, 0, 5) / 100;
    }
    return safeNumber(rawVal, modeVal === "ticks" ? 2 : 0.1, 0, 100);
  }

  function formatSlippageHint(
    modeVal: "ticks" | "rupees" | "percent",
    rawVal: string,
  ): string {
    if (modeVal === "ticks") {
      const v = safeNumber(rawVal, 2, 0, 100);
      return `${v} ticks = ₹${(v * 0.05).toFixed(2)}/sh per leg`;
    }
    if (modeVal === "rupees") {
      const v = safeNumber(rawVal, 0.1, 0, 100);
      return `₹${v.toFixed(2)}/sh per leg (NOT per order)`;
    }
    const v = safeNumber(rawVal, 0.05, 0, 5);
    return `${v}% = ${(v / 100).toFixed(4)} fraction per leg`;
  }

  function formatSlippagePill(
    modeVal: "ticks" | "rupees" | "percent",
    rawVal: string,
  ): string {
    if (modeVal === "ticks") {
      return `Slip: ${safeNumber(rawVal, 2, 0, 100)} ticks`;
    }
    if (modeVal === "rupees") {
      return `Slip: ₹${safeNumber(rawVal, 0.1, 0, 100)}/sh`;
    }
    return `Slip: ${safeNumber(rawVal, 0.05, 0, 5)}%`;
  }

  function handleSlippageModeChange(nextMode: "ticks" | "rupees" | "percent") {
    setSlippageMode(nextMode);
    setSlippageValStr(DEFAULT_SLIPPAGE_BY_MODE[nextMode]);
  }

  function sanitizeSahilParams(p: SahilParamsPayload): SahilParamsPayload {
    const clamp = (v: number, fb: number, min: number, max: number) =>
      Number.isFinite(v) ? Math.min(max, Math.max(min, v)) : fb;
    return {
      ...p,
      adx_min: clamp(p.adx_min, 25, 5, 60),
      adx_max: clamp(p.adx_max, 75, 30, 100),
      di_dom_min: clamp(p.di_dom_min, 25, 0, 60),
      di_opp_max: clamp(p.di_opp_max, 20, 0, 50),
      rsi_period: Math.round(clamp(p.rsi_period, 5, 2, 30)),
      rsi_oversold: clamp(p.rsi_oversold, 30, 5, 50),
      rsi_overbought: clamp(p.rsi_overbought, 70, 50, 95),
      reclaim_lookback: Math.round(clamp(p.reclaim_lookback, 3, 1, 10)),
      reclaim_min_rsi: clamp(p.reclaim_min_rsi, 30, 5, 50),
      reclaim_max_rsi: clamp(p.reclaim_max_rsi, 45, 20, 65),
      atr_period: Math.round(clamp(p.atr_period, 5, 2, 30)),
      lot1_rr: clamp(p.lot1_rr, strategyKey === "master_mtf_custom" ? 2.0 : 1.5, 0.5, 5.0),
      swing_lookback: Math.round(
        clamp(
          p.swing_lookback ?? (strategyKey === "master_mtf_custom" ? 5 : 7),
          strategyKey === "master_mtf_custom" ? 5 : 7,
          3,
          20,
        ),
      ),
      sl_buffer_atr: clamp(p.sl_buffer_atr ?? 0.25, 0.25, 0, 2.0),
      min_sl_pct: clamp(
        p.min_sl_pct ?? (strategyKey === "master_mtf_custom" ? 1.5 : 0.0),
        strategyKey === "master_mtf_custom" ? 1.5 : 0.0,
        0.0,
        5.0,
      ),
      max_sl_pct: clamp(p.max_sl_pct ?? 8.0, 8.0, 1.0, 25.0),
    };
  }

  async function executeSingleBacktest(symOverride?: string, segmentOverride?: Segment) {
    const cleanSym = (symOverride ?? symbol).trim().toUpperCase();
    if (!cleanSym) return;
    const effSeg: Segment = segmentOverride ?? segment;
    const fromBatchRow = Boolean(symOverride);
    setSymbol(cleanSym);
    setMode("single");
    setIsRunning(true);
    setError(null);
    if (fromBatchRow) {
      setLotSizeEdited(false);
    }

    const parsedCapital = safeNumber(initialCapitalStr, 1_000_000, 10_000, 1_000_000_000);
    const parsedLotSize = safeInt(lotSizeStr, 1, 1, 1_000_000);
    const parsedSttRatio = safeNumber(sttSellPctStr, effSeg === "FNO" ? 0.05 : 0.1, 0, 5) / 100;
    const parsedBrokerage = safeNumber(brokerageStr, 20, 0, 500);
    const parsedSlippage = computeSlippageOverride(slippageMode, slippageValStr);
    const parsedMcRuns = safeInt(mcRunsStr, 10_000, 1_000, 25_000);
    const parsedSeed = safeInt(randomSeedStr, 42, 0, 2_147_483_647);
    const safeSahil = sanitizeSahilParams(sahilParams);
    const execIv: ChartInterval = styleMeta.execTf === "1H" ? "1H" : "1D";

    try {
      const [res] = await Promise.all([
        api.runBacktest({
          symbol: cleanSym,
          exchange,
          segment: effSeg,
          strategy_key: strategyKey,
          style_profile: styleProfile,
          initial_capital: parsedCapital,
          tick_size: 0.05,
          lot_size: fromBatchRow || !lotSizeEdited ? null : parsedLotSize,
          start_date: startDate.trim() || null,
          end_date: endDate.trim() || null,
          cash_fallback_on_oversized: cashFallbackOnOversized,
          directions: directions.length > 0 ? directions : ["LONG", "SHORT"],
          random_seed: parsedSeed,
          mc_runs: parsedMcRuns,
          mc_mode: mcMode,
          sahil_params: safeSahil,
          simulate_fno_rollover: effSeg === "FNO" ? simulateRollover : false,
          rollover_basis_pct: safeNumber(rolloverBasisPctStr, 0.55, 0, 5) / 100,
          rollover_flat_inr_per_lot:
            (() => {
              const v = safeNumber(rolloverFlatStr, 0, 0, 50_000);
              return v > 0 ? v : null;
            })(),
          immediate_breakeven_on_lot1: immediateBreakevenOnLot1,
          risk_capital_mode: riskCapitalMode,
          instrument_mode: instrumentMode,
          options_config: instrumentMode === "OPTIONS_BUY" ? buildOptionsConfig() : null,
          cost_overrides: {
            stt_sell_pct: Number.isFinite(parsedSttRatio) ? parsedSttRatio : null,
            brokerage_flat: Number.isFinite(parsedBrokerage) ? parsedBrokerage : null,
            slippage_mode: slippageMode,
            slippage_value: Number.isFinite(parsedSlippage) ? parsedSlippage : null,
            include_dp_charges: includeDp,
          },
        }),
        loadChartForSymbol(cleanSym, execIv, effSeg),
      ]);
      setChartInterval(execIv);
      setReport(res);
      setSelectedTradeId(res.list_of_trades[0]?.trade_id ?? null);
      api
        .fetchBacktestRuns(25)
        .then(setHistory)
        .catch(() => {});
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Backtest execution failed");
    } finally {
      setIsRunning(false);
    }
  }

  function applyPreset(preset: BacktestSavedPreset) {
    setStrategyKey(preset.strategyKey);
    if (preset.styleProfile) {
      setStyleProfile(preset.styleProfile);
    }
    setDirections(preset.directions.length > 0 ? [...preset.directions] : ["LONG"]);
    setRiskCapitalMode(preset.riskCapitalMode);
    setSahilParams({ ...preset.sahilParams });
  }

  function handleSaveCurrentPreset() {
    const cleanName = presetNameInput.trim();
    if (!cleanName) return;
    const id = `custom-${cleanName.toLowerCase().replace(/[^a-z0-9]+/g, "-")}-${Date.now().toString(36)}`;
    saveBacktestPreset({
      id,
      name: cleanName,
      strategyKey,
      directions: directions.length > 0 ? [...directions] : ["LONG", "SHORT"],
      riskCapitalMode,
      sahilParams: sanitizeSahilParams(sahilParams),
    });
    setPresetNameInput("");
    setSavingPreset(false);
  }

  function clearBatchPollTimer() {
    if (batchPollTimerRef.current !== null) {
      window.clearTimeout(batchPollTimerRef.current);
      batchPollTimerRef.current = null;
    }
  }

  async function handleCancelBatch() {
    const jobId = activeJobIdRef.current ?? batchProgress?.job_id;
    if (!jobId) return;
    setIsCancellingBatch(true);
    try {
      await api.cancelBatchBacktest(jobId);
    } catch {
      // Polling loop will reconcile final state
    } finally {
      if (mountedRef.current) setIsCancellingBatch(false);
    }
  }

  async function executeBatchBacktest() {
    clearBatchPollTimer();
    setIsBatchRunning(true);
    setIsCancellingBatch(false);
    setBatchProgress(null);
    setError(null);
    setMode("batch");
    const parsedCapital = safeNumber(initialCapitalStr, 1_000_000, 10_000, 1_000_000_000);
    const parsedSttRatio = safeNumber(sttSellPctStr, 0.05, 0, 5) / 100;
    const parsedBrokerage = safeNumber(brokerageStr, 20, 0, 500);
    const parsedSlippage = computeSlippageOverride(slippageMode, slippageValStr);
    const safeSahil = sanitizeSahilParams(sahilParams);
    const payload: BatchBacktestPayload = {
      exchange,
      segment: "FNO",
      strategy_key: strategyKey,
      style_profile: styleProfile === "day_trading" ? "positional" : styleProfile,
      initial_capital: parsedCapital,
      start_date: startDate.trim() || null,
      end_date: endDate.trim() || null,
      directions: directions.length > 0 ? directions : ["LONG", "SHORT"],
      cash_fallback_on_oversized: cashFallbackOnOversized,
      sahil_params: safeSahil,
      simulate_fno_rollover: simulateRollover,
      rollover_basis_pct: safeNumber(rolloverBasisPctStr, 0.55, 0, 5) / 100,
      rollover_flat_inr_per_lot: (() => {
        const v = safeNumber(rolloverFlatStr, 0, 0, 50_000);
        return v > 0 ? v : null;
      })(),
      immediate_breakeven_on_lot1: immediateBreakevenOnLot1,
      risk_capital_mode: riskCapitalMode,
      instrument_mode: instrumentMode,
      options_config: instrumentMode === "OPTIONS_BUY" ? buildOptionsConfig() : null,
      cost_overrides: {
        stt_sell_pct: Number.isFinite(parsedSttRatio) ? parsedSttRatio : null,
        brokerage_flat: Number.isFinite(parsedBrokerage) ? parsedBrokerage : null,
        slippage_mode: slippageMode,
        slippage_value: Number.isFinite(parsedSlippage) ? parsedSlippage : null,
        include_dp_charges: includeDp,
      },
    };

    try {
      const started = await api.startBatchBacktest(payload);
      activeJobIdRef.current = started.job_id;
      if (mountedRef.current) {
        setBatchProgress({
          job_id: started.job_id,
          status: started.status,
          completed: 0,
          total: started.total,
          elapsed_sec: 0,
          eta_sec: null,
          signals_found: 0,
          trades_found: 0,
          error: null,
          result: null,
        });
      }

      const pollStatus = async (jobId: string): Promise<void> => {
        if (!mountedRef.current) return;
        try {
          const status = await api.fetchBatchBacktestStatus(jobId);
          if (!mountedRef.current) return;
          setBatchProgress(status);
          if (status.status === "running") {
            batchPollTimerRef.current = window.setTimeout(() => {
              void pollStatus(jobId);
            }, 600);
            return;
          }
          activeJobIdRef.current = null;
          setIsBatchRunning(false);
          if (status.status === "completed" && status.result) {
            setBatchReport(status.result);
            setTradePage(1);
          } else if (status.status === "cancelled") {
            setError("Batch backtest cancelled.");
          } else {
            setError(status.error ?? "Batch F&O backtest failed");
          }
        } catch (pollErr) {
          activeJobIdRef.current = null;
          if (!mountedRef.current) return;
          setIsBatchRunning(false);
          setError(pollErr instanceof ApiError ? pollErr.detail : "Batch status polling failed");
        }
      };

      batchPollTimerRef.current = window.setTimeout(() => {
        void pollStatus(started.job_id);
      }, 600);
    } catch (err) {
      // Compatibility fallback if running against a test/legacy mock lacking /batch/start
      if (err instanceof ApiError && err.status === 404) {
        try {
          const res = await api.runBatchBacktest(payload);
          if (mountedRef.current) {
            setBatchReport(res);
            setTradePage(1);
          }
        } catch (fbErr) {
          if (mountedRef.current) {
            setError(fbErr instanceof ApiError ? fbErr.detail : "Batch F&O backtest failed");
          }
        } finally {
          if (mountedRef.current) setIsBatchRunning(false);
        }
        return;
      }
      activeJobIdRef.current = null;
      if (mountedRef.current) {
        setError(err instanceof ApiError ? err.detail : "Batch F&O backtest failed");
        setIsBatchRunning(false);
      }
    }
  }

  async function handleExport(fmt: "xlsx" | "csv") {
    const stamp = new Date().toISOString().slice(0, 10).replace(/-/g, "");
    setIsExporting(true);
    setError(null);
    try {
      let blob: Blob;
      let filename: string;
      if (mode === "batch" && batchReport) {
        blob = await api.exportBatchBacktestBlob(batchReport, fmt);
        filename =
          fmt === "csv"
            ? (batchReport.all_trades?.length ?? 0) > 0
              ? `quantpulse_batch_fno_trades_${stamp}.csv`
              : `quantpulse_batch_fno_summary_${stamp}.csv`
            : `quantpulse_batch_fno_${stamp}.xlsx`;
      } else if (report) {
        blob = await api.exportBacktestBlob(report, fmt);
        const symSlug = report.overview.symbol.replace(/[^A-Za-z0-9_-]/g, "_");
        filename = `quantpulse_backtest_${symSlug}_${stamp}.${fmt}`;
      } else {
        return;
      }
      const url = window.URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = filename;
      document.body.appendChild(link);
      link.click();
      link.remove();
      window.URL.revokeObjectURL(url);
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Backtest export failed");
    } finally {
      setIsExporting(false);
    }
  }

  const selectedTrade =
    report?.list_of_trades.find((t) => t.trade_id === selectedTradeId) ?? null;
  const expectedStyleProfile =
    styleProfile === "day_trading" ? "positional" : styleProfile;
  const isStaleStyle =
    report !== null && report.overview.style_profile !== expectedStyleProfile;

  const combinedTrades = useMemo(() => batchReport?.all_trades ?? [], [batchReport]);
  const patternOptions = useMemo(() => {
    const s = new Set<string>();
    for (const t of combinedTrades) {
      if (t.candle_pattern) s.add(t.candle_pattern);
    }
    return Array.from(s).sort();
  }, [combinedTrades]);
  const exitOptions = useMemo(() => {
    const s = new Set<string>();
    for (const t of combinedTrades) {
      if (t.exit_reason) s.add(t.exit_reason);
    }
    return Array.from(s).sort();
  }, [combinedTrades]);
  const quarterOptions = useMemo(() => {
    const s = new Set<string>();
    for (const t of combinedTrades) {
      const q = tradeQuarter(t.entry_time_utc);
      if (q !== "—") s.add(q);
    }
    return Array.from(s).sort();
  }, [combinedTrades]);
  const filteredCombinedTrades = useMemo(() => {
    const q = tradeSearch.trim().toUpperCase();
    return combinedTrades.filter((t) => {
      if (tradeDirFilter !== "ALL" && t.direction !== tradeDirFilter) return false;
      if (tradePatternFilter !== "ALL" && (t.candle_pattern ?? "") !== tradePatternFilter) {
        return false;
      }
      if (tradeExitFilter !== "ALL" && t.exit_reason !== tradeExitFilter) return false;
      if (tradeQuarterFilter !== "ALL" && tradeQuarter(t.entry_time_utc) !== tradeQuarterFilter) {
        return false;
      }
      if (tradeSlFilter !== "ALL") {
        const slp = tradeSlPct(t);
        if (tradeSlFilter === "LT2" && slp >= 2) return false;
        if (tradeSlFilter === "B2_5" && (slp < 2 || slp > 5)) return false;
        if (tradeSlFilter === "GT5" && slp <= 5) return false;
      }
      if (q) {
        const hay = `${t.symbol} ${t.candle_pattern ?? ""} ${t.exit_reason}`.toUpperCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
  }, [
    combinedTrades,
    tradeSearch,
    tradeDirFilter,
    tradePatternFilter,
    tradeExitFilter,
    tradeQuarterFilter,
    tradeSlFilter,
  ]);
  const totalTradePages = Math.max(
    1,
    Math.ceil(filteredCombinedTrades.length / COMBINED_TRADES_PAGE_SIZE),
  );
  const safeTradePage = Math.min(tradePage, totalTradePages);
  const pagedCombinedTrades = useMemo(() => {
    const start = (safeTradePage - 1) * COMBINED_TRADES_PAGE_SIZE;
    return filteredCombinedTrades.slice(start, start + COMBINED_TRADES_PAGE_SIZE);
  }, [filteredCombinedTrades, safeTradePage]);

  function handleTradeListKeyDown(event: KeyboardEvent<HTMLTableSectionElement>) {
    if (!report || report.list_of_trades.length === 0) return;
    if (event.key !== "ArrowDown" && event.key !== "ArrowUp") return;
    event.preventDefault();
    const list = report.list_of_trades;
    const idx = list.findIndex((t) => t.trade_id === selectedTradeId);
    const nextIdx =
      event.key === "ArrowDown"
        ? Math.min(list.length - 1, (idx < 0 ? -1 : idx) + 1)
        : Math.max(0, (idx < 0 ? 1 : idx) - 1);
    setSelectedTradeId(list[nextIdx].trade_id);
  }

  const renderPropertiesPanel = () => (
    <div className="grid grid-cols-1 gap-3 lg:grid-cols-3">
      {/* Live Strategy Parameter Tuning */}
      <div className="rounded border border-[#1E2430] bg-[#0B0F17] p-3 space-y-2">
        <div className="flex items-center gap-1.5 font-semibold text-cyan-300">
          <SlidersHorizontal className="h-3.5 w-3.5" />
          <span>
            {strategyKey === "sahil_5param"
              ? "MASTER Strategy Properties"
              : strategyKey === "master_mtf_custom"
                ? "MASTER MTF (Custom) Properties"
                : `${strategyKey} Properties`}
          </span>
        </div>
        <div className="grid grid-cols-2 gap-2 tabular-mono">
          <label className="space-y-0.5">
            <span className="text-[10px] text-slate-400">ADX Min / Max</span>
            <div className="flex gap-1">
              <input type="number" value={sahilParams.adx_min} onChange={(e) => { const v = Number(e.target.value); setSahilParams((p) => ({ ...p, adx_min: Number.isFinite(v) ? v : 25 })); }} className="w-1/2 rounded border border-[#2A3142] bg-[#111827] px-1.5 py-1 text-white" />
              <input type="number" value={sahilParams.adx_max} onChange={(e) => { const v = Number(e.target.value); setSahilParams((p) => ({ ...p, adx_max: Number.isFinite(v) ? v : 75 })); }} className="w-1/2 rounded border border-[#2A3142] bg-[#111827] px-1.5 py-1 text-white" />
            </div>
          </label>
          <label className="space-y-0.5">
            <span className="text-[10px] text-slate-400">+DI &gt; / -DI &lt;</span>
            <div className="flex gap-1">
              <input type="number" value={sahilParams.di_dom_min} onChange={(e) => { const v = Number(e.target.value); setSahilParams((p) => ({ ...p, di_dom_min: Number.isFinite(v) ? v : 25 })); }} className="w-1/2 rounded border border-[#2A3142] bg-[#111827] px-1.5 py-1 text-white" />
              <input type="number" value={sahilParams.di_opp_max} onChange={(e) => { const v = Number(e.target.value); setSahilParams((p) => ({ ...p, di_opp_max: Number.isFinite(v) ? v : 20 })); }} className="w-1/2 rounded border border-[#2A3142] bg-[#111827] px-1.5 py-1 text-white" />
            </div>
          </label>
          <label className="space-y-0.5">
            <span className="text-[10px] text-slate-400">Momentum Osc</span>
            <select value={sahilParams.momentum_oscillator} onChange={(e) => setSahilParams((p) => ({ ...p, momentum_oscillator: e.target.value as SahilParamsPayload["momentum_oscillator"] }))} className="w-full rounded border border-[#2A3142] bg-[#111827] px-1.5 py-1 text-white">
              <option value="RSI5">RSI (5)</option>
              <option value="STOCH5">Stoch (5)</option>
              <option value="STOCH_RSI">StochRSI (5,5)</option>
            </select>
          </label>
          <label className="space-y-0.5">
            <span className="text-[10px] text-slate-400">ATR / Reclaim Bars</span>
            <div className="flex gap-1">
              <input type="number" value={sahilParams.atr_period} onChange={(e) => { const v = Number(e.target.value); setSahilParams((p) => ({ ...p, atr_period: Number.isFinite(v) ? v : 5 })); }} className="w-1/2 rounded border border-[#2A3142] bg-[#111827] px-1.5 py-1 text-white" />
              <input type="number" value={sahilParams.reclaim_lookback} onChange={(e) => { const v = Number(e.target.value); setSahilParams((p) => ({ ...p, reclaim_lookback: Number.isFinite(v) ? v : 3 })); }} className="w-1/2 rounded border border-[#2A3142] bg-[#111827] px-1.5 py-1 text-white" />
            </div>
          </label>
        </div>
        <div className="flex flex-wrap gap-3 pt-1 text-[11px] text-slate-300">
          <label className="inline-flex items-center gap-1.5">
            <input type="checkbox" checked={sahilParams.reclaim_enabled} onChange={(e) => setSahilParams((p) => ({ ...p, reclaim_enabled: e.target.checked }))} />
            Oversold Reclaim Hook
          </label>
          <label className="inline-flex items-center gap-1.5">
            <input type="checkbox" checked={sahilParams.require_r5_candle} onChange={(e) => setSahilParams((p) => ({ ...p, require_r5_candle: e.target.checked }))} />
            Require R5 Candle Gate
          </label>
        </div>
        {strategyKey === "master_mtf_custom" ||
        strategyKey === "gfs_standard" ||
        strategyKey === "gfs_advance" ? (
          <div
            data-testid="bt-custom-controls"
            className="mt-2 grid grid-cols-2 gap-2 border-t border-[#1E2430] pt-2 tabular-mono"
          >
            <label className="space-y-0.5">
              <span className="font-sans text-[10px] text-cyan-300">SL Mode</span>
              <select
                data-testid="bt-sl-mode"
                value={sahilParams.sl_mode ?? "daily_swing_low"}
                onChange={(e) =>
                  setSahilParams((p) => ({
                    ...p,
                    sl_mode: e.target.value as "atr" | "swing_low" | "daily_swing_low",
                  }))
                }
                className="w-full rounded border border-[#2A3142] bg-[#111827] px-1.5 py-1 font-sans text-white"
              >
                <option value="daily_swing_low">Daily Swing Low / High</option>
                <option value="swing_low">1H Swing Low / High</option>
                <option value="atr">1x ATR(5)</option>
              </select>
            </label>
            <label className="space-y-0.5">
              <span className="font-sans text-[10px] text-cyan-300">Swing Lookback / Buf</span>
              <div className="flex gap-1">
                <input
                  type="number"
                  min={3}
                  max={20}
                  value={sahilParams.swing_lookback ?? 7}
                  onChange={(e) =>
                    setSahilParams((p) => ({
                      ...p,
                      swing_lookback: Number(e.target.value) || 7,
                    }))
                  }
                  className="w-1/2 rounded border border-[#2A3142] bg-[#111827] px-1.5 py-1 text-white"
                />
                <input
                  type="number"
                  step={0.05}
                  min={0}
                  max={2}
                  value={sahilParams.sl_buffer_atr ?? 0.25}
                  onChange={(e) =>
                    setSahilParams((p) => ({
                      ...p,
                      sl_buffer_atr: Number(e.target.value),
                    }))
                  }
                  className="w-1/2 rounded border border-[#2A3142] bg-[#111827] px-1.5 py-1 text-white"
                />
              </div>
            </label>
            <label className="space-y-0.5">
              <span className="font-sans text-[10px] text-cyan-300">Min / Max SL %</span>
              <div className="flex gap-1">
                <input
                  type="number"
                  step={0.25}
                  min={0}
                  max={5}
                  data-testid="bt-min-sl-pct"
                  value={sahilParams.min_sl_pct ?? 1.5}
                  onChange={(e) =>
                    setSahilParams((p) => ({
                      ...p,
                      min_sl_pct: Number.isFinite(Number(e.target.value))
                        ? Number(e.target.value)
                        : 0,
                    }))
                  }
                  className="w-1/2 rounded border border-[#2A3142] bg-[#111827] px-1.5 py-1 text-white"
                />
                <input
                  type="number"
                  step={0.5}
                  min={1}
                  max={25}
                  value={sahilParams.max_sl_pct ?? 8}
                  onChange={(e) =>
                    setSahilParams((p) => ({ ...p, max_sl_pct: Number(e.target.value) || 8 }))
                  }
                  className="w-1/2 rounded border border-[#2A3142] bg-[#111827] px-1.5 py-1 text-white"
                />
              </div>
            </label>
            <label className="space-y-0.5">
              <span className="font-sans text-[10px] text-cyan-300">L1 R:R</span>
              <input
                type="number"
                step={0.25}
                min={0.5}
                max={5}
                data-testid="bt-lot1-rr"
                value={sahilParams.lot1_rr}
                onChange={(e) =>
                  setSahilParams((p) => ({ ...p, lot1_rr: Number(e.target.value) || 2 }))
                }
                className="w-full rounded border border-[#2A3142] bg-[#111827] px-1.5 py-1 text-white"
              />
            </label>
            <label className="space-y-0.5">
              <span className="font-sans text-[10px] text-cyan-300">Runner Trail</span>
              <select
                data-testid="bt-runner-trail-mode"
                value={sahilParams.runner_trail_mode ?? "atr_pivot"}
                onChange={(e) =>
                  setSahilParams((p) => ({
                    ...p,
                    runner_trail_mode: e.target.value as "atr_pivot" | "daily_swing_low",
                  }))
                }
                className="w-full rounded border border-[#2A3142] bg-[#111827] px-1.5 py-1 font-sans text-white"
              >
                <option value="atr_pivot">ATR(5) Pivot</option>
                <option value="daily_swing_low">5-Bar Daily Swing</option>
              </select>
            </label>
            <label className="space-y-0.5">
              <span className="font-sans text-[10px] text-cyan-300">Candle Tier</span>
              <select
                data-testid="bt-candle-tier-filter"
                value={sahilParams.candle_tier_filter ?? "TIER_1_2"}
                onChange={(e) =>
                  setSahilParams((p) => ({
                    ...p,
                    candle_tier_filter: e.target.value as SahilParamsPayload["candle_tier_filter"],
                  }))
                }
                className="w-full rounded border border-[#2A3142] bg-[#111827] px-1.5 py-1 font-sans text-white"
              >
                <option value="OFF">Off</option>
                <option value="TIER_1">Tier 1 Only</option>
                <option value="TIER_1_2">Tier 1–2</option>
                <option value="ALL">All (T1–T3)</option>
              </select>
            </label>
            <label className="space-y-0.5">
              <span className="font-sans text-[10px] text-cyan-300">Confirm Mode</span>
              <select
                data-testid="bt-candle-confirm-mode"
                value={sahilParams.candle_confirm_mode ?? "high_break_stop"}
                onChange={(e) =>
                  setSahilParams((p) => ({
                    ...p,
                    candle_confirm_mode: e.target.value as SahilParamsPayload["candle_confirm_mode"],
                  }))
                }
                className="w-full rounded border border-[#2A3142] bg-[#111827] px-1.5 py-1 font-sans text-white"
              >
                <option value="high_break_stop">High Break Stop</option>
                <option value="close_above_high">Close Above High</option>
              </select>
            </label>
            <label
              className={`col-span-2 inline-flex items-center gap-1.5 font-sans text-[11px] ${
                strategyKey === "gfs_standard" || strategyKey === "gfs_advance"
                  ? "cursor-not-allowed text-slate-500 opacity-60"
                  : "text-slate-300"
              }`}
              title={
                strategyKey === "gfs_standard" || strategyKey === "gfs_advance"
                  ? "Intraday 1H execution only"
                  : undefined
              }
            >
              <input
                type="checkbox"
                data-testid="bt-skip-last-15m"
                disabled={strategyKey === "gfs_standard" || strategyKey === "gfs_advance"}
                checked={sahilParams.skip_last_15m_entries !== false}
                onChange={(e) =>
                  setSahilParams((p) => ({ ...p, skip_last_15m_entries: e.target.checked }))
                }
              />
              Skip 15:15 IST Closing-Bar Entries
            </label>
            <label
              className={`col-span-2 inline-flex items-center gap-1.5 font-sans text-[11px] ${
                strategyKey === "gfs_standard" || strategyKey === "gfs_advance"
                  ? "cursor-not-allowed text-slate-500 opacity-60"
                  : "text-slate-300"
              }`}
              title={
                strategyKey === "gfs_standard" || strategyKey === "gfs_advance"
                  ? "Intraday 1H execution only"
                  : undefined
              }
            >
              <input
                type="checkbox"
                data-testid="bt-skip-midday-chop"
                disabled={strategyKey === "gfs_standard" || strategyKey === "gfs_advance"}
                checked={Boolean(sahilParams.skip_midday_chop)}
                onChange={(e) =>
                  setSahilParams((p) => ({ ...p, skip_midday_chop: e.target.checked }))
                }
              />
              Skip Midday Chop (11:15–13:15)
            </label>
            <label
              className={`col-span-2 inline-flex items-center gap-1.5 font-sans text-[11px] ${
                strategyKey === "gfs_standard" || strategyKey === "gfs_advance"
                  ? "cursor-not-allowed text-slate-500 opacity-60"
                  : "text-slate-300"
              }`}
              title={
                strategyKey === "gfs_standard" || strategyKey === "gfs_advance"
                  ? "Intraday 1H execution only"
                  : undefined
              }
            >
              <input
                type="checkbox"
                data-testid="bt-morning-only"
                disabled={strategyKey === "gfs_standard" || strategyKey === "gfs_advance"}
                checked={Boolean(sahilParams.morning_only_entries)}
                onChange={(e) =>
                  setSahilParams((p) => ({ ...p, morning_only_entries: e.target.checked }))
                }
              />
              Morning-Only Entries (09:15–10:15 IST)
            </label>
            <label className="col-span-2 space-y-0.5">
              <span className="font-sans text-[10px] text-cyan-300">NIFTY 50 Regime Gate</span>
              <select
                data-testid="bt-regime-gate-mode"
                value={
                  sahilParams.regime_gate_mode ??
                  (sahilParams.regime_gate_enabled ? "ema_50_200" : "off")
                }
                onChange={(e) => {
                  const nextMode = e.target.value as "off" | "ema_50_200" | "ema_20_50_200";
                  setSahilParams((p) => ({
                    ...p,
                    regime_gate_mode: nextMode,
                    regime_gate_enabled: nextMode !== "off",
                  }));
                }}
                className="w-full rounded border border-[#2A3142] bg-[#111827] px-1.5 py-1 font-sans text-white"
              >
                <option value="off">Off</option>
                <option value="ema_50_200">NIFTY &gt; 50 &amp; 200</option>
                <option value="ema_20_50_200">NIFTY &gt; 20 &gt; 50 &gt; 200 (Expansion)</option>
              </select>
            </label>
            <label className="col-span-2 inline-flex items-center gap-1.5 font-sans text-[11px] text-slate-300">
              <input
                type="checkbox"
                data-testid="bt-block-opposing-div"
                checked={Boolean(sahilParams.block_opposing_divergence)}
                onChange={(e) =>
                  setSahilParams((p) => ({ ...p, block_opposing_divergence: e.target.checked }))
                }
              />
              Block Opposing RSI(14) Divergence (1D / 1H)
            </label>
          </div>
        ) : null}
      </div>

      {/* April 2026 Cost & Capital */}
      <div className="rounded border border-[#1E2430] bg-[#0B0F17] p-3 space-y-2 tabular-mono">
        <div className="font-sans font-semibold text-amber-300">
          April 1, 2026 Cost &amp; Capital
        </div>
        <div className="grid grid-cols-2 gap-2">
          <label className="space-y-0.5">
            <span className="font-sans text-[10px] text-slate-400">Capital (INR)</span>
            <input type="number" value={initialCapitalStr} onChange={(e) => setInitialCapitalStr(e.target.value)} className="w-full rounded border border-[#2A3142] bg-[#111827] px-1.5 py-1 text-white" />
          </label>
          <label className="space-y-0.5">
            <span className="font-sans text-[10px] text-slate-400">
              Lot ({mode === "batch" ? "Auto NSE" : (lotMeta?.effective_month ?? "NSE")})
            </span>
            <input
              type="number"
              disabled={mode === "batch"}
              value={mode === "batch" ? "" : lotSizeStr}
              placeholder={mode === "batch" ? "Auto" : undefined}
              onChange={(e) => {
                setLotSizeEdited(true);
                setLotSizeStr(e.target.value);
              }}
              className="w-full rounded border border-[#2A3142] bg-[#111827] px-1.5 py-1 text-white disabled:opacity-50"
            />
          </label>
          <label className="space-y-0.5">
            <span className="font-sans text-[10px] text-slate-400">Sell STT %</span>
            <input type="number" step="0.005" value={sttSellPctStr} onChange={(e) => setSttSellPctStr(e.target.value)} className="w-full rounded border border-[#2A3142] bg-[#111827] px-1.5 py-1 text-white" />
          </label>
          <label className="space-y-0.5">
            <span className="font-sans text-[10px] text-slate-400">Brokerage / Ord</span>
            <input type="number" value={brokerageStr} onChange={(e) => setBrokerageStr(e.target.value)} className="w-full rounded border border-[#2A3142] bg-[#111827] px-1.5 py-1 text-white" />
          </label>
          <label className="space-y-0.5">
            <span className="font-sans text-[10px] text-slate-400">Slippage Mode</span>
            <select
              data-testid="slippage-mode-select"
              value={slippageMode}
              onChange={(e) =>
                handleSlippageModeChange(e.target.value as "ticks" | "rupees" | "percent")
              }
              className="w-full rounded border border-[#2A3142] bg-[#111827] px-1.5 py-1 font-sans text-white"
            >
              <option value="ticks">Ticks (× ₹0.05/sh)</option>
              <option value="rupees">INR / share</option>
              <option value="percent">% of price</option>
            </select>
          </label>
          <label className="space-y-0.5">
            <span className="font-sans text-[10px] text-slate-400">
              {slippageMode === "ticks"
                ? "Slippage (ticks)"
                : slippageMode === "rupees"
                  ? "Slippage (₹ / share)"
                  : "Slippage (% / leg)"}
            </span>
            <input
              type="number"
              data-testid="slippage-value-input"
              min="0"
              max={slippageMode === "percent" ? "5" : "100"}
              step={slippageMode === "percent" ? "0.01" : slippageMode === "rupees" ? "0.05" : "0.5"}
              value={slippageValStr}
              onChange={(e) => setSlippageValStr(e.target.value)}
              className="w-full rounded border border-[#2A3142] bg-[#111827] px-1.5 py-1 text-white"
            />
            <span
              data-testid="slippage-hint"
              className="block font-sans text-[9px] text-slate-400"
            >
              {formatSlippageHint(slippageMode, slippageValStr)}
            </span>
          </label>
          <label className="space-y-0.5">
            <span className="font-sans text-[10px] text-slate-400">MC Mode / Runs</span>
            <select value={mcMode} onChange={(e) => setMcMode(e.target.value as "bootstrap" | "permutation")} className="w-full rounded border border-[#2A3142] bg-[#111827] px-1.5 py-1 font-sans text-white">
              <option value="bootstrap">Bootstrap</option>
              <option value="permutation">Permutation</option>
            </select>
          </label>
          <label className="space-y-0.5">
            <span className="font-sans text-[10px] text-slate-400">Runs / Seed</span>
            <div className="flex gap-1">
              <input type="number" value={mcRunsStr} onChange={(e) => setMcRunsStr(e.target.value)} className="w-1/2 rounded border border-[#2A3142] bg-[#111827] px-1.5 py-1 text-white" />
              <input type="number" value={randomSeedStr} onChange={(e) => setRandomSeedStr(e.target.value)} className="w-1/2 rounded border border-[#2A3142] bg-[#111827] px-1.5 py-1 text-white" />
            </div>
          </label>
          <label className="col-span-2 space-y-0.5">
            <span className="font-sans text-[10px] text-slate-400">Risk Capital Mode (DEC-02)</span>
            <select
              data-testid="backtest-risk-capital-mode"
              value={riskCapitalMode}
              onChange={(e) => setRiskCapitalMode(e.target.value as RiskCapitalMode)}
              className="w-full rounded border border-[#2A3142] bg-[#111827] px-1.5 py-1 font-sans text-white"
            >
              <option value="CONSERVATIVE">CONSERVATIVE (1R = Capital / OAS)</option>
              <option value="DEDICATED_RISK">DEDICATED_RISK (1R = Capital × OBS)</option>
            </select>
          </label>
          <label className="col-span-2 flex items-center gap-2 pt-1 font-sans text-[11px] text-slate-300">
            <input
              type="checkbox"
              data-testid="toggle-immediate-be-lot1"
              checked={immediateBreakevenOnLot1}
              onChange={(e) => setImmediateBreakevenOnLot1(e.target.checked)}
            />
            Immediate Breakeven SL on Lot 1 Exit
          </label>
          {(segment === "FNO" || mode === "batch") && (
            <>
              <label className="col-span-2 flex items-center gap-2 pt-1 font-sans text-[11px] text-slate-300">
                <input
                  type="checkbox"
                  data-testid="toggle-fno-rollover"
                  checked={simulateRollover}
                  onChange={(e) => setSimulateRollover(e.target.checked)}
                />
                Simulate F&amp;O Expiry Rollover
              </label>
              <label className="space-y-0.5">
                <span className="font-sans text-[10px] text-slate-400">Rollover Basis %</span>
                <input
                  type="number"
                  step="0.05"
                  min="0"
                  data-testid="rollover-basis-pct"
                  disabled={!simulateRollover}
                  value={rolloverBasisPctStr}
                  onChange={(e) => setRolloverBasisPctStr(e.target.value)}
                  className="w-full rounded border border-[#2A3142] bg-[#111827] px-1.5 py-1 text-white disabled:opacity-50"
                />
              </label>
              <label className="space-y-0.5">
                <span className="font-sans text-[10px] text-slate-400">Flat ₹/Lot Override</span>
                <input
                  type="number"
                  step="100"
                  min="0"
                  data-testid="rollover-flat-inr"
                  disabled={!simulateRollover}
                  value={rolloverFlatStr}
                  placeholder="3000"
                  onChange={(e) => setRolloverFlatStr(e.target.value)}
                  className="w-full rounded border border-[#2A3142] bg-[#111827] px-1.5 py-1 text-white placeholder:text-slate-500 disabled:opacity-50"
                />
              </label>
            </>
          )}
        </div>
      </div>

      {/* Frozen Reproducibility Hash */}
      <div className="rounded border border-[#1E2430] bg-[#0B0F17] p-3 space-y-2 tabular-mono">
        <div className="font-sans font-semibold text-slate-200">
          Reproducibility Hash (BT-002)
        </div>
        {report ? (
          <>
            <div>
              <div className="font-sans text-[10px] text-slate-400">Parquet SHA-256</div>
              <div className="break-all text-[11px] text-cyan-200">{report.data_hash}</div>
            </div>
            <div className="text-[11px] text-slate-300">
              Engine v{report.engine_version} • Cost {report.cost_schedule_version} • Seed {report.random_seed}
            </div>
            <div className="text-[11px] text-slate-400">
              {String(report.properties.start_date ?? "—")} → {String(report.properties.end_date ?? "—")} • Lot {String(report.properties.lot_size ?? 1)}
            </div>
            {report.list_of_trades.some((t) => (t.rollover_count ?? 0) > 0) && (() => {
              const totRolls = report.list_of_trades.reduce((s, t) => s + (t.rollover_count ?? 0), 0);
              const totChg = report.list_of_trades.reduce((s, t) => s + (t.rollover_charges ?? 0), 0);
              const totSlip = report.list_of_trades.reduce((s, t) => s + (t.rollover_slippage ?? 0), 0);
              return (
                <div
                  data-testid="props-rollover-summary"
                  className="rounded border border-amber-500/30 bg-amber-950/20 px-2 py-1 text-[10px] text-amber-200"
                >
                  Rollovers: {totRolls} • Charges {formatInr(totChg)} • Slippage {formatInr(totSlip)}
                </div>
              );
            })()}
          </>
        ) : (
          <p className="font-sans text-[11px] text-slate-400">Run backtest to generate SHA-256 hash.</p>
        )}
      </div>
    </div>
  );

  return (
    <div className="space-y-3" data-testid="screen-backtest-lab">
      {/* Compact TradingView-Style Backtest Toolbar */}
      <div className="bento-card flex flex-wrap items-center justify-between gap-2 px-3.5 py-2.5">
        <div className="flex flex-wrap items-center gap-2">
          <div className="inline-flex rounded-md border border-[#2A3142] bg-[#0B0F17] p-0.5 text-[11px]">
            <button
              type="button"
              data-testid="bt-mode-single"
              disabled={isRunning || isBatchRunning}
              onClick={() => {
                setError(null);
                setMode("single");
              }}
              className={`rounded px-2.5 py-1 font-semibold disabled:cursor-not-allowed disabled:opacity-50 ${
                mode === "single" ? "bg-[#06B6D4] text-slate-950" : "text-slate-400 hover:text-white"
              }`}
            >
              Single Symbol
            </button>
            <button
              type="button"
              data-testid="bt-mode-batch"
              disabled={isRunning || isBatchRunning}
              onClick={() => {
                setError(null);
                setMode("batch");
              }}
              className={`inline-flex items-center gap-1 rounded px-2.5 py-1 font-semibold disabled:cursor-not-allowed disabled:opacity-50 ${
                mode === "batch" ? "bg-[#06B6D4] text-slate-950" : "text-slate-400 hover:text-white"
              }`}
            >
              <Layers className="h-3 w-3" />
              F&amp;O Batch
            </button>
          </div>

          <div
            role="group"
            aria-label="Instrument Mode"
            className="inline-flex rounded-md border border-[#2A3142] bg-[#0B0F17] p-0.5 text-[11px]"
          >
            <button
              type="button"
              data-testid="bt-inst-underlying"
              disabled={isRunning || isBatchRunning}
              onClick={() => handleInstrumentModeChange("UNDERLYING")}
              className={`rounded px-2 py-1 font-semibold disabled:opacity-50 ${
                instrumentMode === "UNDERLYING"
                  ? "bg-slate-700 text-white"
                  : "text-slate-400 hover:text-white"
              }`}
            >
              Futures / Cash
            </button>
            <button
              type="button"
              data-testid="bt-inst-options"
              disabled={isRunning || isBatchRunning}
              onClick={() => handleInstrumentModeChange("OPTIONS_BUY")}
              className={`rounded px-2 py-1 font-semibold disabled:opacity-50 ${
                instrumentMode === "OPTIONS_BUY"
                  ? "bg-emerald-500 text-slate-950"
                  : "text-slate-400 hover:text-white"
              }`}
            >
              Options Buying (CE/PE)
            </button>
          </div>

          <select
            aria-label="Backtest Strategy"
            data-testid="backtest-strategy-select"
            value={strategyKey}
            onChange={(e) => {
              const next = e.target.value;
              setStrategyKey(next);
              if (next === "master_mtf_custom") {
                setStyleProfile("positional");
                setSahilParams(DEFAULT_MASTER_CUSTOM_PARAMS);
              } else if (next === "gfs_standard" || next === "gfs_advance") {
                setStyleProfile("positional");
                setSahilParams(DEFAULT_GFS_PARAMS);
              } else if (next === "sahil_5param") {
                setStyleProfile("positional");
                setSahilParams(DEFAULT_SAHIL_AUDIT_PARAMS);
              } else if (REGIME_WARNING_SCANNERS.has(next)) {
                setStyleProfile("positional");
                setSahilParams(DEFAULT_SCANNER_REGIME_PARAMS);
              }
            }}
            className="rounded-md border border-[#2A3142] bg-[#0B0F17] px-2 py-1.5 text-xs text-slate-200"
          >
            <option value="sahil_5param">MASTER 5-Param MTF</option>
            <option value="master_mtf_custom">MASTER MTF (Custom)</option>
            <option value="gfs_standard">GFS Standard (RSI 40)</option>
            <option value="gfs_advance">GFS Advance (RSI 60)</option>
            <option value="adx_3atr_swing">ADX + 3xATR Swing</option>
            <option value="mod_bb_pullback">Mod BB (20, 1.0 SD)</option>
            <option value="range_retest">Range Breakout Retest</option>
            <option value="ema_score_leader">3-TF EMA Score (0-3)</option>
          </select>

          {mode === "single" && (
            <input
              type="text"
              aria-label="Backtest Symbol"
              data-testid="backtest-symbol-input"
              value={symbol}
              onChange={(e) => setSymbol(e.target.value.toUpperCase())}
              className="tabular-mono w-28 rounded-md border border-[#2A3142] bg-[#0B0F17] px-2 py-1.5 text-xs font-bold text-slate-100 uppercase"
            />
          )}

          <input
            type="date"
            aria-label="Backtest Start Date"
            value={startDate}
            onChange={(e) => setStartDate(e.target.value)}
            className="tabular-mono rounded-md border border-[#2A3142] bg-[#0B0F17] px-2 py-1.5 text-[11px] text-slate-200"
          />
          <input
            type="date"
            aria-label="Backtest End Date"
            value={endDate}
            onChange={(e) => setEndDate(e.target.value)}
            className="tabular-mono rounded-md border border-[#2A3142] bg-[#0B0F17] px-2 py-1.5 text-[11px] text-slate-200"
          />

          <label className="inline-flex cursor-pointer items-center gap-1 rounded-md border border-[#2A3142] bg-[#0B0F17] px-2 py-1.5 text-[11px] text-slate-300">
            <input
              type="checkbox"
              checked={cashFallbackOnOversized}
              onChange={(e) => setCashFallbackOnOversized(e.target.checked)}
            />
            Cash-Equiv Fallback
          </label>

          <div
            role="group"
            aria-label="Backtest Directions"
            className="inline-flex items-center gap-2 rounded-md border border-[#2A3142] bg-[#0B0F17] px-2 py-1.5 text-[11px]"
          >
            <label className="inline-flex cursor-pointer items-center gap-1 font-semibold text-[#10B981]">
              <input
                type="checkbox"
                data-testid="toggle-dir-long"
                checked={directions.includes("LONG")}
                onChange={() => toggleDirection("LONG")}
              />
              LONG
            </label>
            <label className="inline-flex cursor-pointer items-center gap-1 font-semibold text-[#EF4444]">
              <input
                type="checkbox"
                data-testid="toggle-dir-short"
                checked={directions.includes("SHORT")}
                onChange={() => toggleDirection("SHORT")}
              />
              SHORT
            </label>
          </div>

          <label className="inline-flex items-center gap-1 rounded-md border border-[#2A3142] bg-[#0B0F17] px-2 py-1 text-[10px] text-slate-400">
            <span>Capital ₹</span>
            <input
              id="toolbar-initial-capital"
              aria-label="Initial Capital (INR)"
              data-testid="toolbar-initial-capital"
              type="number"
              min={10000}
              step={50000}
              value={initialCapitalStr}
              onChange={(e) => setInitialCapitalStr(e.target.value)}
              className="tabular-mono w-24 bg-transparent text-xs font-semibold text-white outline-none"
            />
          </label>

          <label
            data-testid="cost-drawer"
            className="inline-flex items-center gap-1 rounded-md border border-[#2A3142] bg-[#0B0F17] px-2 py-1 text-[10px] text-slate-400"
          >
            <span>Sell STT %</span>
            <span className="rounded bg-[#06B6D4]/15 px-1 text-[9px] text-[#06B6D4]">
              Apr 1, 2026
            </span>
            <input
              id="toolbar-cost-stt-sell"
              aria-label="Sell STT (%)"
              type="number"
              step="0.005"
              value={sttSellPctStr}
              onChange={(e) => setSttSellPctStr(e.target.value)}
              className="tabular-mono w-14 bg-transparent text-xs font-semibold text-white outline-none"
            />
          </label>
          <button
            type="button"
            data-testid="toolbar-slippage-pill"
            onClick={() => setShowGlobalProps(true)}
            className="tabular-mono rounded-md border border-[#2A3142] bg-[#0B0F17] px-2 py-1 text-[10px] font-semibold text-slate-300 transition hover:border-cyan-500/40"
          >
            {formatSlippagePill(slippageMode, slippageValStr)}
          </button>
          {(segment === "FNO" || mode === "batch") && (
            <button
              type="button"
              data-testid="toolbar-rollover-pill"
              onClick={() => setShowGlobalProps(true)}
              className={`tabular-mono rounded-md border px-2 py-1 text-[10px] font-semibold transition ${
                simulateRollover
                  ? "border-amber-500/40 bg-amber-500/10 text-amber-200"
                  : "border-[#2A3142] bg-[#0B0F17] text-slate-400"
              }`}
            >
              {simulateRollover
                ? safeNumber(rolloverFlatStr, 0, 0, 50_000) > 0
                  ? `Rollover: ₹${safeNumber(rolloverFlatStr, 0, 0, 50_000)}/lot`
                  : `Rollover: ON • ${rolloverBasisPctStr || "0.55"}%`
                : "Rollover: OFF"}
            </button>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            data-testid="bt-export-csv-btn"
            title={
              mode === "batch" && batchReport?.all_trades?.length
                ? `Export ${batchReport.all_trades.length} individual trade(s) as CSV`
                : "Export trade list as CSV"
            }
            disabled={
              isExporting || (mode === "batch" ? !batchReport : !report)
            }
            onClick={() => void handleExport("csv")}
            className="inline-flex items-center gap-1 rounded-md border border-[#2A3142] bg-[#0B0F17] px-2.5 py-1.5 text-xs font-semibold text-slate-200 transition hover:border-cyan-500/40 disabled:cursor-not-allowed disabled:opacity-45"
          >
            <Download className="h-3.5 w-3.5" aria-hidden="true" />
            Export CSV
          </button>
          <button
            type="button"
            data-testid="bt-export-xlsx-btn"
            title={
              mode === "batch"
                ? `Export Summary, Per-Symbol Breakdown, and ${batchReport?.all_trades?.length ?? 0} individual trade(s) (.xlsx)`
                : "Export 3-sheet backtest report (.xlsx)"
            }
            disabled={
              isExporting || (mode === "batch" ? !batchReport : !report)
            }
            onClick={() => void handleExport("xlsx")}
            className="inline-flex items-center gap-1 rounded-md border border-emerald-500/40 bg-emerald-500/10 px-2.5 py-1.5 text-xs font-semibold text-emerald-200 transition hover:bg-emerald-500/20 disabled:cursor-not-allowed disabled:opacity-45"
          >
            <Download className="h-3.5 w-3.5" aria-hidden="true" />
            Export Excel (.xlsx)
          </button>
          <button
            type="button"
            onClick={() => setShowGlobalProps((prev) => !prev)}
            data-testid="toggle-global-properties-btn"
            aria-expanded={showGlobalProps}
            className={`inline-flex items-center gap-1.5 rounded-md border px-2.5 py-1.5 text-xs font-semibold transition ${
              showGlobalProps
                ? "border-cyan-400/60 bg-cyan-500/15 text-cyan-200"
                : "border-[#2A3142] bg-[#0B0F17] text-slate-200 hover:border-cyan-500/40"
            }`}
          >
            <SlidersHorizontal className="h-3.5 w-3.5" aria-hidden="true" />
            Properties
          </button>

          {mode === "single" ? (
            <button
              type="button"
              onClick={() => void executeSingleBacktest()}
              disabled={isRunning || lotSizeLoading}
              data-testid="run-backtest-btn"
              className="inline-flex items-center gap-1.5 rounded-md bg-[#10B981] px-3 py-1.5 text-xs font-bold text-slate-950 transition hover:bg-emerald-400 disabled:opacity-60"
            >
              {isRunning ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
              ) : (
                <Play className="h-3.5 w-3.5" aria-hidden="true" />
              )}
              {isRunning ? "Running 10k Sim…" : lotSizeLoading ? "Loading Lot…" : "Run Backtest"}
            </button>
          ) : (
            <button
              type="button"
              onClick={() => void executeBatchBacktest()}
              disabled={isBatchRunning}
              data-testid="run-batch-backtest-btn"
              className="inline-flex items-center gap-1.5 rounded-md bg-[#06B6D4] px-3 py-1.5 text-xs font-bold text-slate-950 transition hover:bg-cyan-300 disabled:opacity-60"
            >
              {isBatchRunning ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
              ) : (
                <Layers className="h-3.5 w-3.5" aria-hidden="true" />
              )}
              {isBatchRunning ? "Testing ~223 F&O…" : "Run F&O Portfolio Batch"}
            </button>
          )}
        </div>
      </div>

      {error && (
        <div role="alert" className="rounded-lg border border-red-500/40 bg-red-950/40 px-3 py-2 text-xs text-red-200">
          {error}
        </div>
      )}

      {instrumentMode === "OPTIONS_BUY" && (
        <div
          data-testid="bt-options-guardrails-bar"
          className="bento-card flex flex-wrap items-center gap-2 border-emerald-500/30 px-3.5 py-2 text-[11px]"
        >
          <span className="text-[10px] font-bold uppercase tracking-wide text-emerald-300">
            Options Guardrails (1D Positional)
          </span>
          <label className="inline-flex items-center gap-1 text-slate-400">
            Strike
            <select
              aria-label="Option Strike Tier"
              data-testid="opt-strike-tier"
              value={optStrikeTier}
              onChange={(e) => setOptStrikeTier(e.target.value as "ITM_1" | "ATM" | "OTM_1")}
              className="rounded border border-[#2A3142] bg-[#0B0F17] px-1.5 py-0.5 text-white"
            >
              <option value="ITM_1">ITM-1</option>
              <option value="ATM">ATM</option>
              <option value="OTM_1">OTM-1</option>
            </select>
          </label>
          <label className="inline-flex items-center gap-1 text-slate-400">
            Min DTE
            <input
              type="number"
              aria-label="Min Entry DTE"
              data-testid="opt-min-dte"
              min={1}
              max={90}
              value={optMinDteStr}
              onChange={(e) => setOptMinDteStr(e.target.value)}
              className="tabular-mono w-12 rounded border border-[#2A3142] bg-[#0B0F17] px-1.5 py-0.5 text-white"
            />
          </label>
          <label className="inline-flex items-center gap-1 text-slate-400">
            Cutoff DTE
            <input
              type="number"
              aria-label="Forced Exit DTE"
              data-testid="opt-cutoff-dte"
              min={0}
              max={30}
              value={optCutoffDteStr}
              onChange={(e) => setOptCutoffDteStr(e.target.value)}
              className="tabular-mono w-12 rounded border border-[#2A3142] bg-[#0B0F17] px-1.5 py-0.5 text-white"
            />
          </label>
          <label className="inline-flex items-center gap-1 text-slate-400">
            Slip %/side
            <input
              type="number"
              aria-label="Option Slippage Pct"
              data-testid="opt-slippage-pct"
              step={0.1}
              min={0}
              max={10}
              value={optSlippagePctStr}
              onChange={(e) => setOptSlippagePctStr(e.target.value)}
              className="tabular-mono w-14 rounded border border-[#2A3142] bg-[#0B0F17] px-1.5 py-0.5 text-white"
            />
          </label>
          <label className="inline-flex items-center gap-1 text-slate-400">
            Min OI
            <input
              type="number"
              aria-label="Min Entry OI"
              data-testid="opt-min-oi"
              min={0}
              value={optMinOiStr}
              onChange={(e) => setOptMinOiStr(e.target.value)}
              className="tabular-mono w-16 rounded border border-[#2A3142] bg-[#0B0F17] px-1.5 py-0.5 text-white"
            />
          </label>
          <label className="inline-flex items-center gap-1 text-slate-400">
            Min Vol
            <input
              type="number"
              aria-label="Min Entry Vol Contracts"
              data-testid="opt-min-vol"
              min={0}
              value={optMinVolStr}
              onChange={(e) => setOptMinVolStr(e.target.value)}
              className="tabular-mono w-14 rounded border border-[#2A3142] bg-[#0B0F17] px-1.5 py-0.5 text-white"
            />
          </label>
          <label className="inline-flex items-center gap-1 text-slate-400">
            Max IVP %
            <input
              type="number"
              aria-label="Max Entry IVP"
              data-testid="opt-max-ivp"
              placeholder="Off"
              min={0}
              max={100}
              value={optMaxIvpStr}
              onChange={(e) => setOptMaxIvpStr(e.target.value)}
              className="tabular-mono w-14 rounded border border-[#2A3142] bg-[#0B0F17] px-1.5 py-0.5 text-white placeholder:text-slate-500"
            />
          </label>
          <label className="inline-flex items-center gap-1 text-slate-400">
            Max Cap %
            <input
              type="number"
              aria-label="Max Capital Per Trade Pct"
              data-testid="opt-max-cap-pct"
              step={0.5}
              min={0.5}
              max={95}
              value={optMaxCapPctStr}
              onChange={(e) => setOptMaxCapPctStr(e.target.value)}
              className="tabular-mono w-14 rounded border border-[#2A3142] bg-[#0B0F17] px-1.5 py-0.5 text-white"
            />
          </label>
          <label className="inline-flex items-center gap-1 text-slate-400">
            TP1 %
            <input
              type="number"
              aria-label="Option TP1 Pct"
              data-testid="opt-tp1-pct"
              placeholder="Off"
              min={25}
              max={500}
              value={optTp1PctStr}
              onChange={(e) => setOptTp1PctStr(e.target.value)}
              className="tabular-mono w-14 rounded border border-[#2A3142] bg-[#0B0F17] px-1.5 py-0.5 text-white placeholder:text-slate-500"
            />
          </label>
          <label className="inline-flex cursor-pointer items-center gap-1 text-slate-300">
            <input
              type="checkbox"
              data-testid="opt-trail-be-tp1"
              checked={optTrailBeAfterTp1}
              onChange={(e) => setOptTrailBeAfterTp1(e.target.checked)}
            />
            BE after TP1
          </label>
          <label className="inline-flex items-center gap-1 text-slate-400">
            Prem SL %
            <input
              type="number"
              aria-label="Option Premium SL Pct"
              data-testid="opt-sl-pct"
              placeholder="Off"
              min={15}
              max={80}
              value={optSlPctStr}
              onChange={(e) => setOptSlPctStr(e.target.value)}
              className="tabular-mono w-12 rounded border border-[#2A3142] bg-[#0B0F17] px-1.5 py-0.5 text-white placeholder:text-slate-500"
            />
          </label>
          <label className="inline-flex items-center gap-1 text-slate-400">
            Max Hold (d)
            <input
              type="number"
              aria-label="Option Max Hold Days"
              data-testid="opt-max-hold-days"
              placeholder="Off"
              min={3}
              max={60}
              value={optMaxHoldDaysStr}
              onChange={(e) => setOptMaxHoldDaysStr(e.target.value)}
              className="tabular-mono w-12 rounded border border-[#2A3142] bg-[#0B0F17] px-1.5 py-0.5 text-white placeholder:text-slate-500"
            />
          </label>
          <label className="inline-flex items-center gap-1 text-slate-400">
            Size
            <select
              aria-label="Option Sizing Mode"
              data-testid="opt-sizing-mode"
              value={optSizingMode}
              onChange={(e) => setOptSizingMode(e.target.value as "RISK_1R" | "CAPITAL_PCT")}
              className="rounded border border-[#2A3142] bg-[#0B0F17] px-1.5 py-0.5 text-white"
            >
              <option value="RISK_1R">Risk 1R</option>
              <option value="CAPITAL_PCT">Cap %</option>
            </select>
          </label>
          <label className="inline-flex cursor-pointer items-center gap-1 text-slate-300">
            <input
              type="checkbox"
              data-testid="opt-lot1-partial"
              checked={optLot1Partial}
              onChange={(e) => setOptLot1Partial(e.target.checked)}
            />
            Lot-1 Partial
          </label>
          <label className="inline-flex cursor-pointer items-center gap-1 text-slate-300">
            <input
              type="checkbox"
              data-testid="opt-trail-be"
              checked={optTrailBe}
              onChange={(e) => setOptTrailBe(e.target.checked)}
            />
            Runner BE Trail
          </label>
          {(() => {
            const b = computeOptionsBudget();
            const isLow = b.maxLotCost < 15000;
            return (
              <>
                <span
                  data-testid="opt-budget-pill"
                  className={`tabular-mono rounded border px-1.5 py-0.5 text-[10px] ${
                    isLow
                      ? "border-amber-500/50 bg-amber-950/40 text-amber-200"
                      : "border-emerald-500/35 bg-emerald-950/30 text-emerald-200"
                  }`}
                >
                  Max Lot: ₹{Math.round(b.maxLotCost).toLocaleString("en-IN")} (Deploy: ₹
                  {Math.round(b.maxDeploy).toLocaleString("en-IN")})
                </span>
                {isLow && (
                  <div
                    data-testid="opt-sizing-warning"
                    className="flex w-full flex-wrap items-center justify-between gap-2 rounded border border-amber-500/45 bg-amber-950/30 px-2.5 py-1.5 text-[11px] text-amber-100"
                  >
                    <span>
                      Current settings cap 1 option lot at{" "}
                      <strong className="tabular-mono">
                        ₹{Math.round(b.maxLotCost).toLocaleString("en-IN")}
                      </strong>{" "}
                      — most NSE F&amp;O lots require ₹15,000–₹60,000 and will be skipped.
                    </span>
                    <button
                      type="button"
                      data-testid="opt-use-recommended-sizing"
                      onClick={applyRecommendedOptionsSizing}
                      className="rounded border border-amber-400/60 bg-amber-500/20 px-2 py-0.5 text-[10px] font-semibold text-amber-100 hover:bg-amber-500/30"
                    >
                      Use Recommended Options Sizing
                    </button>
                  </div>
                )}
              </>
            );
          })()}
        </div>
      )}

      {showGlobalProps && (
        <div
          data-testid="global-properties-panel"
          className="bento-card border-cyan-500/30 p-3 text-xs"
        >
          {renderPropertiesPanel()}
        </div>
      )}

      {/* 1-Click Saved Strategy Presets Strip */}
      <div
        data-testid="backtest-presets-bar"
        className="flex flex-wrap items-center gap-1.5 rounded-lg border border-[#1E2430] bg-[#0B0F17] px-3 py-1.5 text-[11px]"
      >
        <span className="mr-1 text-[10px] font-semibold uppercase tracking-wide text-slate-400">
          Presets
        </span>
        {BUILTIN_PRESETS.map((preset) => (
          <button
            key={preset.id}
            type="button"
            data-testid={`preset-btn-${preset.id}`}
            onClick={() => applyPreset(preset)}
            className={`rounded border px-2 py-0.5 font-medium transition ${
              strategyKey === preset.strategyKey &&
              (!preset.styleProfile || preset.styleProfile === styleProfile) &&
              preset.directions.join(",") === directions.join(",") &&
              preset.riskCapitalMode === riskCapitalMode &&
              preset.sahilParams.min_sl_pct === sahilParams.min_sl_pct &&
              preset.sahilParams.candle_tier_filter === sahilParams.candle_tier_filter
                ? "border-cyan-400/60 bg-cyan-500/15 text-cyan-200"
                : "border-[#2A3142] bg-[#111827] text-slate-300 hover:border-cyan-500/40 hover:text-white"
            }`}
          >
            {preset.name}
          </button>
        ))}
        {REGIME_WARNING_SCANNERS.has(strategyKey) && (
          <span
            data-testid="scanner-regime-warning-badge"
            className="rounded border border-amber-500/50 bg-amber-500/15 px-2 py-0.5 text-[10px] font-semibold text-amber-200"
          >
            ⚠ Regime-Gate Required — Un-gated 2024–2026 Drawdown Warning
          </span>
        )}
        {savedBacktestPresets.map((preset) => (
          <span
            key={preset.id}
            className="inline-flex items-center gap-1 rounded border border-emerald-500/35 bg-emerald-500/10 px-2 py-0.5 text-emerald-200"
          >
            <button
              type="button"
              data-testid={`preset-btn-${preset.id}`}
              onClick={() => applyPreset(preset)}
              className="font-medium hover:text-white"
            >
              {preset.name}
            </button>
            <button
              type="button"
              aria-label={`Delete preset ${preset.name}`}
              onClick={() => deleteBacktestPreset(preset.id)}
              className="text-emerald-300/70 hover:text-red-300"
            >
              <X className="h-3 w-3" />
            </button>
          </span>
        ))}
        {savingPreset ? (
          <span className="inline-flex items-center gap-1">
            <input
              type="text"
              data-testid="preset-name-input"
              value={presetNameInput}
              onChange={(e) => setPresetNameInput(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter") handleSaveCurrentPreset();
                if (e.key === "Escape") setSavingPreset(false);
              }}
              placeholder="Preset name…"
              className="w-36 rounded border border-cyan-500/50 bg-[#111827] px-2 py-0.5 text-[11px] text-white outline-none"
            />
            <button
              type="button"
              data-testid="preset-save-confirm-btn"
              onClick={handleSaveCurrentPreset}
              className="rounded bg-cyan-500 px-2 py-0.5 text-[10px] font-bold text-slate-950"
            >
              Save
            </button>
            <button
              type="button"
              onClick={() => setSavingPreset(false)}
              className="rounded border border-[#2A3142] px-1.5 py-0.5 text-[10px] text-slate-400"
            >
              Cancel
            </button>
          </span>
        ) : (
          <button
            type="button"
            data-testid="save-preset-btn"
            onClick={() => setSavingPreset(true)}
            className="ml-auto inline-flex items-center gap-1 rounded border border-[#2A3142] bg-[#111827] px-2 py-0.5 text-[10px] font-semibold text-slate-300 hover:border-cyan-500/40 hover:text-white"
          >
            <BookmarkPlus className="h-3 w-3" aria-hidden="true" />
            Save Current
          </button>
        )}
      </div>

      {mode === "batch" ? (
        <div className="bento-card p-4 space-y-3" data-testid="batch-backtest-panel">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <h2 className="text-sm font-semibold text-white">
                F&amp;O Portfolio Batch Backtest — Expectancy Leaderboard
              </h2>
              <p className="text-[11px] text-slate-400">
                Click any ticker to open its interactive trade chart &amp; 10,000-run Monte Carlo.
              </p>
            </div>
            {batchReport && (
              <div className="flex flex-wrap items-center gap-1.5">
                <div className="mr-1 inline-flex rounded-md border border-[#2A3142] bg-[#0B0F17] p-0.5 text-[11px]">
                  <button
                    type="button"
                    data-testid="batch-view-leaderboard"
                    onClick={() => setBatchView("leaderboard")}
                    className={`rounded px-2 py-0.5 font-semibold ${
                      batchView === "leaderboard"
                        ? "bg-cyan-500 text-slate-950"
                        : "text-slate-400 hover:text-white"
                    }`}
                  >
                    Leaderboard ({batchReport.results.length})
                  </button>
                  <button
                    type="button"
                    data-testid="batch-view-trades"
                    onClick={() => {
                      setBatchView("trades");
                      setTradePage(1);
                    }}
                    className={`rounded px-2 py-0.5 font-semibold ${
                      batchView === "trades"
                        ? "bg-cyan-500 text-slate-950"
                        : "text-slate-400 hover:text-white"
                    }`}
                  >
                    All Trades Combined ({combinedTrades.length})
                  </button>
                </div>
                <span
                  data-testid="batch-style-badge"
                  className="rounded border border-cyan-500/40 bg-cyan-500/15 px-2 py-1 text-[11px] font-bold text-cyan-200"
                >
                  {batchReport.style_profile.toUpperCase()}
                </span>
                <span className="tabular-mono rounded bg-[#161F30] px-2 py-1 text-xs text-cyan-300">
                  {batchReport.symbols_tested} tested • {batchReport.total_trades} trades •{" "}
                  {batchReport.symbols_failed} failed
                </span>
                {batchReport.diagnostics && (
                  <span
                    data-testid="batch-diagnostics-summary"
                    className="tabular-mono rounded border border-amber-500/30 bg-amber-950/25 px-2 py-1 text-[10px] text-amber-200"
                  >
                    {batchReport.diagnostics.signals_fired} signals •{" "}
                    {batchReport.diagnostics.pending_expired} expired •{" "}
                    {batchReport.diagnostics.blocked_by_capital_sizing} sized-out •{" "}
                    {batchReport.diagnostics.regime_gate_blocked ?? 0} regime-blk •{" "}
                    {batchReport.diagnostics.opposing_divergence_blocked ?? 0} div-blk •{" "}
                    {batchReport.diagnostics.sl_too_tight ?? 0} tight-sl •{" "}
                    {batchReport.diagnostics.midday_chop_skipped ?? 0} chop-skip •{" "}
                    {(batchReport.diagnostics.afternoon_skipped ?? 0) > 0
                      ? `${batchReport.diagnostics.afternoon_skipped} pm-skip • `
                      : ""}
                    {batchReport.diagnostics.open_mtm_count} open MTM
                  </span>
                )}
                {batchReport.cost_schedule_applied && (
                  <span
                    data-testid="batch-cost-schedule-badge"
                    className="tabular-mono rounded border border-slate-600/50 bg-[#0B0F17] px-2 py-1 text-[10px] text-slate-300"
                  >
                    {batchReport.cost_schedule_applied}
                  </span>
                )}
              </div>
            )}
          </div>
          {renderOptionsAuditBanner(batchReport?.options_audit)}
          <div className="relative" aria-busy={isBatchRunning}>
            <div
              className={
                isBatchRunning
                  ? "pointer-events-none select-none opacity-35 transition-opacity"
                  : "transition-opacity"
              }
            >
              {!batchReport ? (
                <p className="text-xs text-slate-400 py-8 text-center">
                  Click <strong>Run F&amp;O Portfolio Batch</strong> to rank all active NSE F&amp;O stocks by expectancy.
                </p>
              ) : batchView === "leaderboard" ? (
                <div className="overflow-x-auto max-h-[520px]">
                  <table className="w-full text-left text-xs">
                    <thead className="sticky top-0 bg-[#0B0F17] border-b border-[#1E2430] text-[11px] uppercase text-slate-400">
                      <tr>
                        <th className="py-2 px-2">Symbol</th>
                        <th className="py-2 px-2">Trades</th>
                        <th className="py-2 px-2">Signals</th>
                        <th className="py-2 px-2">Win %</th>
                        <th className="py-2 px-2">PF</th>
                        <th className="py-2 px-2">Net P&amp;L %</th>
                        <th className="py-2 px-2">Max DD %</th>
                        <th className="py-2 px-2">Expectancy R</th>
                        <th className="py-2 px-2">Skew</th>
                        <th className="py-2 px-2">Coverage</th>
                        <th className="py-2 px-2">Mode</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-[#1E2430]/60 tabular-mono">
                      {batchReport.results.map((r) => (
                        <tr
                          key={r.symbol}
                          onClick={() => {
                            if (!isBatchRunning) void executeSingleBacktest(r.symbol, "FNO");
                          }}
                          className="cursor-pointer hover:bg-[#161F30]/70"
                        >
                          <td className="py-1.5 px-2 font-sans font-bold text-cyan-300">
                            {r.symbol}
                            {r.has_open_mtm && (
                              <span className="ml-1 rounded bg-amber-500/20 px-1 text-[9px] font-semibold text-amber-300">
                                MTM
                              </span>
                            )}
                          </td>
                          <td className="py-1.5 px-2">{r.total_trades}</td>
                          <td className="py-1.5 px-2 text-slate-400">{r.signals_fired ?? "—"}</td>
                          <td className="py-1.5 px-2">{formatNum(r.win_rate_pct, 1)}%</td>
                          <td className="py-1.5 px-2">{formatNum(r.profit_factor, 2)}</td>
                          <td
                            className={`py-1.5 px-2 font-semibold ${
                              r.net_profit_pct >= 0 ? "text-[#10B981]" : "text-[#EF4444]"
                            }`}
                          >
                            {r.net_profit_pct >= 0 ? "+" : ""}
                            {formatNum(r.net_profit_pct, 2)}%
                          </td>
                          <td className="py-1.5 px-2 text-[#EF4444]">-{formatNum(r.max_drawdown_pct, 2)}%</td>
                          <td
                            className={`py-1.5 px-2 font-bold ${
                              r.expectancy_r >= 0 ? "text-[#10B981]" : "text-[#EF4444]"
                            }`}
                          >
                            {formatNum(r.expectancy_r, 3)}R
                          </td>
                          <td className="py-1.5 px-2">{formatNum(r.skewness, 2)}</td>
                          <td className="py-1.5 px-2 whitespace-nowrap text-[10px] text-slate-400">
                            {r.data_start && r.data_end
                              ? `${r.data_start.slice(0, 7)} → ${r.data_end.slice(0, 7)}`
                              : "—"}
                          </td>
                          <td className="py-1.5 px-2 font-sans text-[10px] text-slate-400">{r.data_mode}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              ) : (
                <div className="space-y-2" data-testid="batch-combined-trades-panel">
                  <div className="flex flex-wrap items-center gap-2 text-[11px]">
                    <input
                      type="text"
                      data-testid="combined-trade-search"
                      value={tradeSearch}
                      onChange={(e) => {
                        setTradeSearch(e.target.value);
                        setTradePage(1);
                      }}
                      placeholder="Search symbol / pattern / exit…"
                      className="w-52 rounded border border-[#2A3142] bg-[#0B0F17] px-2 py-1 text-white placeholder:text-slate-500"
                    />
                    <div className="inline-flex rounded border border-[#2A3142] bg-[#0B0F17] p-0.5">
                      {(["ALL", "LONG", "SHORT"] as const).map((d) => (
                        <button
                          key={d}
                          type="button"
                          onClick={() => {
                            setTradeDirFilter(d);
                            setTradePage(1);
                          }}
                          className={`rounded px-2 py-0.5 text-[10px] font-semibold ${
                            tradeDirFilter === d
                              ? "bg-cyan-500 text-slate-950"
                              : "text-slate-400 hover:text-white"
                          }`}
                        >
                          {d}
                        </button>
                      ))}
                    </div>
                    <select
                      aria-label="Filter by candle pattern"
                      value={tradePatternFilter}
                      onChange={(e) => {
                        setTradePatternFilter(e.target.value);
                        setTradePage(1);
                      }}
                      className="rounded border border-[#2A3142] bg-[#0B0F17] px-2 py-1 text-[10px] text-slate-200"
                    >
                      <option value="ALL">Pattern: All</option>
                      {patternOptions.map((pat) => (
                        <option key={pat} value={pat}>
                          {pat}
                        </option>
                      ))}
                    </select>
                    <select
                      aria-label="Filter by exit reason"
                      value={tradeExitFilter}
                      onChange={(e) => {
                        setTradeExitFilter(e.target.value);
                        setTradePage(1);
                      }}
                      className="rounded border border-[#2A3142] bg-[#0B0F17] px-2 py-1 text-[10px] text-slate-200"
                    >
                      <option value="ALL">Exit: All</option>
                      {exitOptions.map((ex) => (
                        <option key={ex} value={ex}>
                          {ex}
                        </option>
                      ))}
                    </select>
                    <select
                      aria-label="Filter by quarter"
                      value={tradeQuarterFilter}
                      onChange={(e) => {
                        setTradeQuarterFilter(e.target.value);
                        setTradePage(1);
                      }}
                      className="rounded border border-[#2A3142] bg-[#0B0F17] px-2 py-1 text-[10px] text-slate-200"
                    >
                      <option value="ALL">Quarter: All</option>
                      {quarterOptions.map((qtr) => (
                        <option key={qtr} value={qtr}>
                          {qtr}
                        </option>
                      ))}
                    </select>
                    <select
                      aria-label="Filter by SL percentage"
                      value={tradeSlFilter}
                      onChange={(e) => {
                        setTradeSlFilter(e.target.value as "ALL" | "LT2" | "B2_5" | "GT5");
                        setTradePage(1);
                      }}
                      className="rounded border border-[#2A3142] bg-[#0B0F17] px-2 py-1 text-[10px] text-slate-200"
                    >
                      <option value="ALL">SL %: All</option>
                      <option value="LT2">SL &lt; 2%</option>
                      <option value="B2_5">SL 2–5%</option>
                      <option value="GT5">SL &gt; 5%</option>
                    </select>
                    <span className="tabular-mono ml-auto text-[10px] text-slate-400">
                      Showing {pagedCombinedTrades.length} of {filteredCombinedTrades.length} trade(s)
                    </span>
                  </div>
                  <div className="overflow-x-auto max-h-[460px]">
                    <table className="w-full text-left text-xs">
                      <thead className="sticky top-0 border-b border-[#1E2430] bg-[#0B0F17] text-[10px] uppercase text-slate-400">
                        <tr>
                          <th className="px-2 py-2">Symbol</th>
                          <th className="px-2 py-2">Dir</th>
                          <th className="px-2 py-2">Entry (IST)</th>
                          <th className="px-2 py-2">Entry → Exit</th>
                          <th className="px-2 py-2">SL %</th>
                          <th className="px-2 py-2">Pattern</th>
                          <th className="px-2 py-2">Net P&amp;L</th>
                          <th className="px-2 py-2">R</th>
                          <th className="px-2 py-2">Calc</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-[#1E2430]/60 tabular-mono">
                        {pagedCombinedTrades.map((tr) => (
                          <tr
                            key={`${tr.symbol}-${tr.trade_id}-${tr.entry_time_utc}`}
                            onClick={() => {
                              if (!isBatchRunning) void executeSingleBacktest(tr.symbol, "FNO");
                            }}
                            className="cursor-pointer hover:bg-[#161F30]/60"
                          >
                            <td className="px-2 py-1.5 font-sans font-bold text-cyan-300">
                              {tr.symbol}
                            </td>
                            <td
                              className={`px-2 py-1.5 font-bold ${
                                tr.direction === "LONG" ? "text-[#10B981]" : "text-[#EF4444]"
                              }`}
                            >
                              {tr.direction}
                            </td>
                            <td className="whitespace-nowrap px-2 py-1.5 text-[10px] text-slate-300">
                              {formatIstDateTime(tr.entry_time_utc)}
                            </td>
                            <td className="px-2 py-1.5 text-[11px] text-slate-200">
                              {tr.contract_name ? (
                                <div>
                                  <div className="font-semibold text-cyan-200">
                                    {tr.contract_name}
                                  </div>
                                  <div className="text-[10px]">
                                    ₹{formatNum(tr.entry_premium ?? tr.entry_price)} → ₹
                                    {formatNum(tr.exit_premium ?? tr.lot2_exit_price)} •{" "}
                                    <span
                                      className={
                                        tr.exit_pricing_source === "BHAVCOPY_REAL"
                                          ? "text-emerald-300"
                                          : "text-amber-200"
                                      }
                                    >
                                      {tr.exit_pricing_source ?? "BHAVCOPY_REAL"}
                                    </span>
                                  </div>
                                </div>
                              ) : (
                                <div>
                                  {formatNum(tr.entry_price)} → {formatNum(tr.lot2_exit_price)}
                                </div>
                              )}
                              <div className="text-[9px] text-slate-400">{tr.exit_reason}</div>
                            </td>
                            <td className="px-2 py-1.5 text-[10px] text-slate-300">
                              {formatNum(tradeSlPct(tr), 2)}%
                            </td>
                            <td className="px-2 py-1.5 font-sans text-[10px] text-emerald-200">
                              {tr.candle_pattern || "—"}
                            </td>
                            <td
                              className={`px-2 py-1.5 font-semibold ${
                                tr.net_pnl >= 0 ? "text-[#10B981]" : "text-[#EF4444]"
                              }`}
                            >
                              {formatInr(tr.net_pnl)}
                            </td>
                            <td className="px-2 py-1.5 text-slate-200">
                              {formatNum(tr.realized_r)}R
                            </td>
                            <td className="px-2 py-1.5">
                              <button
                                type="button"
                                aria-label={`Calculate size for ${tr.symbol}`}
                                onClick={(e) => {
                                  e.stopPropagation();
                                  openQuickCalc({
                                    symbol: tr.symbol,
                                    segment: "FNO",
                                    direction: tr.direction === "SHORT" ? "SHORT" : "LONG",
                                    entryPrice: tr.entry_price,
                                    stopLoss: tr.initial_sl,
                                    entryTimeIst: formatIstDateTime(tr.entry_time_utc),
                                  });
                                }}
                                className="rounded border border-[#2A3142] bg-[#0B0F17] p-1 text-cyan-300 hover:border-cyan-400"
                              >
                                <Calculator className="h-3 w-3" />
                              </button>
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                  <div className="flex items-center justify-between pt-1 text-[11px] text-slate-400">
                    <span className="tabular-mono">
                      Page {safeTradePage} / {totalTradePages}
                    </span>
                    <div className="flex items-center gap-1.5">
                      <button
                        type="button"
                        data-testid="combined-trades-prev"
                        disabled={safeTradePage <= 1}
                        onClick={() => setTradePage((p) => Math.max(1, p - 1))}
                        className="rounded border border-[#2A3142] bg-[#0B0F17] px-2.5 py-0.5 text-slate-200 disabled:opacity-40"
                      >
                        Prev
                      </button>
                      <button
                        type="button"
                        data-testid="combined-trades-next"
                        disabled={safeTradePage >= totalTradePages}
                        onClick={() => setTradePage((p) => Math.min(totalTradePages, p + 1))}
                        className="rounded border border-[#2A3142] bg-[#0B0F17] px-2.5 py-0.5 text-slate-200 disabled:opacity-40"
                      >
                        Next
                      </button>
                    </div>
                  </div>
                </div>
              )}
            </div>
            {isBatchRunning && (
              <div
                data-testid="batch-loading-overlay"
                role="status"
                aria-live="polite"
                className="absolute inset-0 z-20 flex items-center justify-center rounded-lg bg-[#0B0F17]/65 backdrop-blur-[1px]"
              >
                <div className="mx-4 w-full max-w-md rounded-xl border border-cyan-500/35 bg-[#111827]/95 p-4 text-center shadow-xl">
                  <Loader2 className="mx-auto h-5 w-5 animate-spin text-cyan-400" aria-hidden="true" />
                  <div className="mt-2 text-xs font-semibold text-white">
                    Running F&amp;O Portfolio Batch…
                  </div>
                  <div className="mt-1 text-[11px] text-slate-400">
                    {strategyKey} • {expectedStyleProfile.toUpperCase()}
                    {batchProgress
                      ? ` — ${batchProgress.completed} / ${batchProgress.total} symbols`
                      : " — testing active NSE F&O universe…"}
                  </div>
                  <div className="mt-3 h-2 w-full overflow-hidden rounded-full bg-[#1E2430]">
                    <div
                      data-testid="batch-progress-bar"
                      style={{
                        width:
                          batchProgress && batchProgress.total > 0
                            ? `${Math.min(100, Math.round((batchProgress.completed / batchProgress.total) * 100))}%`
                            : "20%",
                      }}
                      className="h-full rounded-full bg-gradient-to-r from-cyan-500 to-emerald-400 transition-all duration-300"
                    />
                  </div>
                  {batchProgress && (
                    <div
                      data-testid="batch-progress-stats"
                      className="tabular-mono mt-2 flex flex-wrap items-center justify-center gap-x-3 gap-y-1 text-[10px] text-slate-300"
                    >
                      <span>Elapsed {formatNum(batchProgress.elapsed_sec, 1)}s</span>
                      <span>
                        ETA{" "}
                        {batchProgress.eta_sec !== null
                          ? `${formatNum(batchProgress.eta_sec, 1)}s`
                          : "—"}
                      </span>
                      <span className="text-cyan-300">
                        {batchProgress.signals_found} signals
                      </span>
                      <span className="text-emerald-300">
                        {batchProgress.trades_found} trades
                      </span>
                    </div>
                  )}
                  <button
                    type="button"
                    data-testid="cancel-batch-btn"
                    disabled={isCancellingBatch}
                    onClick={() => void handleCancelBatch()}
                    className="mt-3 rounded border border-red-500/50 bg-red-950/50 px-3 py-1 text-[11px] font-semibold text-red-200 hover:bg-red-900/60 disabled:opacity-50"
                  >
                    {isCancellingBatch ? "Cancelling…" : "Cancel Batch"}
                  </button>
                </div>
              </div>
            )}
          </div>
        </div>
      ) : (
        /* Resizable Split Workspace: Top Interactive Trade Chart / Bottom 5-Tab Strategy Tester */
        <Group orientation="vertical" className="min-h-[760px] rounded-xl border border-[#1E2430] bg-[#0B0F17]">
          <Panel defaultSize="54%" minSize="32%" className="p-2">
            <BacktestTradeChart
              symbol={report?.overview.symbol ?? symbol}
              interval={chartInterval}
              candles={chartCandles}
              trades={report?.list_of_trades ?? []}
              selectedTrade={selectedTrade}
              height={370}
              isLoading={isChartLoading || isRunning}
              onIntervalChange={handleChartIntervalChange}
            />
          </Panel>

          <Separator className="h-1.5 cursor-row-resize bg-[#1E2430] hover:bg-cyan-500/50 transition-colors" />

          <Panel defaultSize="46%" minSize="28%" className="flex flex-col overflow-hidden bg-[#0E131D]">
            {/* 5-Tab Strategy Tester Bar */}
            <div
              role="tablist"
              aria-label="Backtest Report Tabs"
              className="flex flex-wrap items-center justify-between gap-2 border-b border-[#1E2430] bg-[#111827] px-3 py-1.5"
            >
              <div className="flex flex-wrap items-center gap-1">
                {(
                  [
                    { id: "overview", label: "Overview" },
                    { id: "summary", label: "Performance Summary" },
                    { id: "trades", label: "List of Trades" },
                    { id: "monte_carlo", label: "Risk & Monte Carlo" },
                    { id: "properties", label: "Properties" },
                  ] as const
                ).map((tab) => (
                  <button
                    key={tab.id}
                    type="button"
                    role="tab"
                    disabled={isRunning && tab.id !== "properties"}
                    aria-selected={activeTab === tab.id}
                    onClick={() => setActiveTab(tab.id)}
                    className={`rounded-md px-3 py-1 text-xs font-semibold transition disabled:cursor-not-allowed disabled:opacity-50 ${
                      activeTab === tab.id
                        ? "bg-[#06B6D4] text-slate-950"
                        : "text-slate-400 hover:text-white"
                    }`}
                  >
                    {tab.label}
                  </button>
                ))}
              </div>
              <div className="flex flex-wrap items-center gap-1.5">
                {isStaleStyle && report && (
                  <span
                    data-testid="stale-style-badge"
                    className="rounded border border-amber-500/40 bg-amber-950/35 px-2 py-0.5 text-[10px] font-medium text-amber-200"
                  >
                    Results from {report.overview.style_profile} — click Run Backtest to refresh
                  </span>
                )}
                {report?.overview.diagnostic && (
                  <span
                    data-testid="backtest-diagnostic-banner"
                    className="rounded border border-cyan-500/30 bg-cyan-500/10 px-2 py-0.5 text-[10px] text-cyan-200"
                  >
                    <strong className="mr-1.5 text-cyan-100">
                      {report.overview.style_profile.toUpperCase()} •{" "}
                      {report.overview.exec_tf ?? (report.overview.data_mode === "POSITIONAL_EOD_FALLBACK" ? "1D" : "—")}
                    </strong>
                    {report.overview.diagnostic.summary_note}
                    {report.overview.diagnostic.cash_fallback_used_count > 0
                      ? " • Cash-Equivalent Sizing"
                      : ""}
                    {(report.overview.diagnostic.regime_gate_blocked ?? 0) > 0
                      ? ` • Regime blk: ${report.overview.diagnostic.regime_gate_blocked}`
                      : ""}
                    {(report.overview.diagnostic.opposing_divergence_blocked ?? 0) > 0
                      ? ` • Div blk: ${report.overview.diagnostic.opposing_divergence_blocked}`
                      : ""}
                    {(report.overview.diagnostic.sl_too_tight ?? 0) > 0
                      ? ` • Tight SL: ${report.overview.diagnostic.sl_too_tight}`
                      : ""}
                    {(report.overview.diagnostic.midday_chop_skipped ?? 0) > 0
                      ? ` • Chop skip: ${report.overview.diagnostic.midday_chop_skipped}`
                      : ""}
                    {(report.overview.diagnostic.afternoon_skipped ?? 0) > 0
                      ? ` • PM skip: ${report.overview.diagnostic.afternoon_skipped}`
                      : ""}
                    {report.overview.data_mode === "POSITIONAL_EOD_FALLBACK"
                      ? " • POSITIONAL_EOD_FALLBACK (1W/1D/1D)"
                      : ""}
                    {report.properties.cost_schedule_applied
                      ? ` • ${String(report.properties.cost_schedule_applied)}`
                      : ""}
                  </span>
                )}
              </div>
            </div>

            <div
              className="relative flex-1 overflow-y-auto p-3 text-xs"
              data-testid="backtest-results-body"
              aria-busy={isRunning && activeTab !== "properties"}
            >
              <div
                className={
                  isRunning && activeTab !== "properties"
                    ? "pointer-events-none select-none opacity-35 transition-opacity"
                    : "transition-opacity"
                }
              >
              {activeTab === "overview" && (
                report ? (
                  <div className="space-y-3">
                    {renderOptionsAuditBanner(
                      report.options_audit ?? report.overview.options_audit,
                    )}
                    {report.open_position_mtm && (
                      <div
                        data-testid="open-position-mtm-banner"
                        className="tabular-mono rounded-lg border border-amber-500/40 bg-amber-950/25 px-3 py-2 text-[11px] text-amber-200"
                      >
                        <strong>OPEN MTM (Excluded from Closed Stats &amp; MC):</strong>{" "}
                        {report.open_position_mtm.direction} #{report.open_position_mtm.trade_id}{" "}
                        @ {formatNum(report.open_position_mtm.entry_price)} →{" "}
                        {formatNum(report.open_position_mtm.lot2_exit_price)} •{" "}
                        {formatInr(report.open_position_mtm.net_pnl)} (
                        {formatNum(report.open_position_mtm.realized_r)}R)
                      </div>
                    )}
                    <div className="grid grid-cols-2 gap-2 md:grid-cols-6">
                      <div className="rounded border border-[#1E2430] bg-[#0B0F17] p-2.5">
                        <div className="text-[10px] text-slate-400">Net Profit</div>
                        <div className={`tabular-mono mt-0.5 font-bold ${report.overview.net_profit >= 0 ? "text-[#10B981]" : "text-[#EF4444]"}`}>
                          {formatInr(report.overview.net_profit, 0)} ({formatNum(report.overview.net_profit_pct, 2)}%)
                        </div>
                      </div>
                      <div className="rounded border border-[#1E2430] bg-[#0B0F17] p-2.5">
                        <div className="text-[10px] text-slate-400">Win Rate</div>
                        <div className="tabular-mono mt-0.5 font-bold text-slate-100">
                          {formatNum(report.overview.win_rate_pct, 1)}% ({report.overview.total_trades})
                        </div>
                      </div>
                      <div className="rounded border border-[#1E2430] bg-[#0B0F17] p-2.5">
                        <div className="text-[10px] text-slate-400">Profit Factor</div>
                        <div className="tabular-mono mt-0.5 font-bold text-cyan-300">
                          {formatNum(report.overview.profit_factor, 2)}
                        </div>
                      </div>
                      <div className="rounded border border-[#1E2430] bg-[#0B0F17] p-2.5">
                        <div className="text-[10px] text-slate-400">Max Drawdown</div>
                        <div className="tabular-mono mt-0.5 font-bold text-[#EF4444]">
                          -{formatNum(report.overview.max_drawdown_pct, 2)}%
                        </div>
                      </div>
                      <div className="rounded border border-[#1E2430] bg-[#0B0F17] p-2.5">
                        <div className="text-[10px] text-slate-400">Skewness</div>
                        <div className="tabular-mono mt-0.5 font-bold text-[#10B981]">
                          {formatNum(report.overview.skewness, 3)}
                        </div>
                      </div>
                      <div className="rounded border border-[#1E2430] bg-[#0B0F17] p-2.5">
                        <div className="text-[10px] text-slate-400">Expense Ratio</div>
                        <div className="tabular-mono mt-0.5 font-bold text-[#F59E0B]">
                          {report.overview.expense_ratio_gross_pct !== null
                            ? `${formatNum(report.overview.expense_ratio_gross_pct, 2)}%`
                            : "—"}
                        </div>
                      </div>
                    </div>
                    <EquityCurveSvg
                      equityCurve={report.overview.equity_curve}
                      initialCapital={report.overview.initial_capital}
                    />
                    <div
                      data-testid="mc-quit-streak-callout"
                      className="tabular-mono flex flex-wrap items-center justify-between gap-2 rounded-lg border border-amber-500/35 bg-amber-950/20 px-3 py-2 text-[11px] text-amber-100"
                    >
                      <span>
                        <strong>Sim. P(Quit Streak): {formatNum(report.monte_carlo.sim_p_quit_streak * 100, 2)}%</strong>{" "}
                        • P95 Max DD: -{formatNum(report.monte_carlo.max_drawdown_p95_pct, 2)}%
                      </span>
                      <span className="text-slate-300">
                        MC P50 Terminal: {formatInr(report.monte_carlo.terminal_p50, 0)} ({report.monte_carlo.n_runs} runs)
                      </span>
                    </div>
                  </div>
                ) : (
                  <div data-testid="empty-backtest-cta" className="py-10 text-center text-slate-400">
                    Click <strong>Run Backtest</strong> to run {strategyKey} on {symbol} ({startDate} → today) with April 2026 Indian costs.
                    {history.length > 0 && (
                      <div className="mt-2 text-[11px] text-slate-500">
                        Recent SQLite runs: {history.length} saved.
                      </div>
                    )}
                  </div>
                )
              )}

              {activeTab === "summary" && report && (
                <div className="overflow-x-auto">
                  <h2 className="mb-2 text-xs font-semibold text-slate-100">
                    12-Metric MASTER P&amp;L Audit (All / Long / Short)
                  </h2>
                  <table className="w-full border-collapse text-left text-xs">
                    <thead>
                      <tr className="border-b border-[#1E2430] text-[11px] uppercase text-slate-400">
                        <th className="py-1.5 pr-4">Metric</th>
                        <th className="py-1.5 pr-4">All Trades</th>
                        <th className="py-1.5 pr-4">Long Only</th>
                        <th className="py-1.5">Short Only</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-[#1E2430]/70">
                      {AUDIT_METRICS.map((metric) => (
                        <tr key={metric.key}>
                          <td className="py-1.5 pr-4 font-medium text-slate-300">{metric.label}</td>
                          <td className="tabular-mono py-1.5 pr-4 text-slate-100">
                            {report.performance_summary.all ? metric.format(report.performance_summary.all) : "—"}
                          </td>
                          <td className="tabular-mono py-1.5 pr-4 text-[#10B981]">
                            {report.performance_summary.long ? metric.format(report.performance_summary.long) : "—"}
                          </td>
                          <td className="tabular-mono py-1.5 text-[#F59E0B]">
                            {report.performance_summary.short ? metric.format(report.performance_summary.short) : "—"}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}

              {activeTab === "trades" && (
                !report || report.list_of_trades.length === 0 ? (
                  <p className="py-6 text-center text-slate-400">No trades executed in this window.</p>
                ) : (
                  <div className="overflow-x-auto">
                    <table className="w-full border-collapse text-left text-xs">
                      <thead>
                        <tr className="border-b border-[#1E2430] text-[10px] uppercase text-slate-400">
                          <th className="py-2 pr-2">#</th>
                          <th className="py-2 pr-2">Dir</th>
                          <th className="py-2 pr-2">Entry Date (IST)</th>
                          <th className="py-2 pr-2">Exit Date (IST)</th>
                          <th className="py-2 pr-2">Duration</th>
                          <th className="py-2 pr-2">Entry → Exit</th>
                          <th className="py-2 pr-2">Trigger / Grade</th>
                          <th className="py-2 pr-2">Candle / Div</th>
                          <th className="py-2 pr-2">Qty (L1/L2)</th>
                          <th className="py-2 pr-2">Trail</th>
                          <th className="py-2 pr-2">Charges</th>
                          <th className="py-2 pr-2">Net P&amp;L</th>
                          <th className="py-2">R</th>
                        </tr>
                      </thead>
                      <tbody
                        tabIndex={0}
                        onKeyDown={handleTradeListKeyDown}
                        className="divide-y divide-[#1E2430]/70 outline-none"
                      >
                        {report.list_of_trades.map((tr) => {
                          const active = tr.trade_id === selectedTradeId;
  return (
                            <tr
                              key={tr.trade_id}
                              data-testid={`bt-trade-row-${tr.trade_id}`}
                              onClick={() => setSelectedTradeId(tr.trade_id)}
                              className={`cursor-pointer transition-colors ${
                                active ? "bg-cyan-500/15" : "hover:bg-[#161F30]/60"
                              }`}
                            >
                              <td className="tabular-mono py-1.5 pr-2 text-slate-400">#{tr.trade_id}</td>
                              <td className={`py-2 pr-2 font-bold ${tr.direction === "LONG" ? "text-[#10B981]" : "text-[#EF4444]"}`}>
                                {tr.direction}
                              </td>
                              <td className="tabular-mono whitespace-nowrap py-2 pr-2 text-[11px] text-slate-200">
                                {formatIstDateTime(tr.entry_time_utc)}
                              </td>
                              <td className="tabular-mono whitespace-nowrap py-2 pr-2 text-[11px] text-slate-200">
                                <div>{formatIstDateTime(tr.exit_time_utc)}</div>
                                {tr.lot1_exit_price !== null && tr.lot1_exit_time_utc && (
                                  <div className="text-[9px] text-cyan-300">
                                    L1: {formatIstDateTime(tr.lot1_exit_time_utc)}
                                  </div>
                                )}
                              </td>
                              <td className="tabular-mono whitespace-nowrap py-2 pr-2 text-[11px] text-amber-200">
                                {formatHoldingDuration(tr.entry_time_utc, tr.exit_time_utc)}
                              </td>
                              <td className="tabular-mono py-2 pr-2 text-slate-200">
                                {tr.contract_name ? (
                                  <div className="space-y-0.5">
                                    <div className="font-semibold text-cyan-200">
                                      {tr.contract_name}{" "}
                                      <span className="text-[10px] text-slate-400">
                                        ({tr.option_lots ?? 0} lot × {tr.lot_size ?? 1})
                                      </span>
                                    </div>
                                    <div>
                                      ₹{formatNum(tr.entry_premium ?? tr.entry_price)} → ₹
                                      {formatNum(tr.exit_premium ?? tr.lot2_exit_price)}
                                    </div>
                                    <div className="flex flex-wrap items-center gap-1 text-[9px]">
                                      <span
                                        className={`rounded border px-1 py-0.5 font-semibold ${
                                          tr.exit_pricing_source === "BHAVCOPY_REAL"
                                            ? "border-emerald-500/40 bg-emerald-500/15 text-emerald-300"
                                            : "border-amber-500/40 bg-amber-500/15 text-amber-200"
                                        }`}
                                      >
                                        {tr.exit_pricing_source ?? "BHAVCOPY_REAL"}
                                      </span>
                                      {tr.entry_ivp !== undefined && tr.entry_ivp !== null && (
                                        <span className="rounded bg-slate-800 px-1 py-0.5 text-slate-300">
                                          IVP {formatNum(tr.entry_ivp, 0)}%
                                        </span>
                                      )}
                                    </div>
                                  </div>
                                ) : tr.lot1_exit_price !== null ? (
                                  <div>
                                    {formatNum(tr.entry_price)} → L1:{formatNum(tr.lot1_exit_price)} / L2:{formatNum(tr.lot2_exit_price)}
                                  </div>
                                ) : (
                                  <div>
                                    {formatNum(tr.entry_price)} → {formatNum(tr.lot2_exit_price)}
                                  </div>
                                )}
                                <div className="flex flex-wrap items-center gap-1.5 text-[10px] text-slate-400">
                                  <span>{tr.exit_reason}</span>
                                  {(tr.rollover_count ?? 0) > 0 && (
                                    <span className="rounded bg-amber-500/15 px-1 text-amber-300">
                                      Rolls: {tr.rollover_count} ({formatInr(tr.rollover_charges ?? 0)} + {formatInr(tr.rollover_slippage ?? 0)} slip)
                                    </span>
                                  )}
                                </div>
                              </td>
                              <td className="py-1.5 pr-2 text-[10px]">
                                <span className="rounded bg-[#161F30] px-1 py-0.5 text-cyan-200">
                                  {tr.r2_trigger_tag ?? "DIRECT"}
                                </span>{" "}
                                <span className="rounded bg-amber-500/15 px-1 py-0.5 text-amber-300">
                                  R5:{tr.r5_confluence_grade ?? "C"}
                                </span>
                              </td>
                              <td className="py-1.5 pr-2 text-[10px]">
                                <div className="space-y-0.5">
                                  <div className="text-emerald-200">
                                    {tr.candle_pattern || "—"}
                                  </div>
                                  {tr.rsi_div_tag && tr.rsi_div_tag !== "NONE" && (
                                    <span
                                      title={tr.divergence_note || tr.divergence_suggestion || undefined}
                                      className={`rounded border px-1 py-0.5 text-[9px] font-semibold ${
                                        (tr.divergence_priority ?? 0) >= 2
                                          ? "border-emerald-500/50 bg-emerald-500/15 text-emerald-300"
                                          : (tr.divergence_priority ?? 0) === 1
                                            ? "border-teal-500/45 bg-teal-500/15 text-teal-200"
                                            : (tr.divergence_priority ?? 0) < 0
                                              ? "border-amber-500/45 bg-amber-500/15 text-amber-200"
                                              : "border-cyan-500/40 bg-cyan-500/15 text-cyan-200"
                                      }`}
                                    >
                                      {tr.rsi_div_tag}
                                      {(tr.divergence_priority ?? 0) !== 0
                                        ? ` (${(tr.divergence_priority ?? 0) > 0 ? "+" : ""}${tr.divergence_priority})`
                                        : ""}
                                    </span>
                                  )}
                                </div>
                              </td>
                              <td className="tabular-mono py-1.5 pr-2 text-slate-300">
                                {tr.total_qty} ({tr.lot1_qty}/{tr.lot2_qty})
                              </td>
                              <td className="py-1.5 pr-2">
                                {tr.breakeven_trailed ? (
                                  <span className="rounded bg-[#06B6D4]/20 px-1.5 py-0.5 text-[10px] font-semibold text-[#06B6D4]">
                                    Breakeven-Trailed
                                  </span>
                                ) : (
                                  <span className="text-[10px] text-slate-400">Initial Stop</span>
                                )}
                              </td>
                              <td className="tabular-mono py-1.5 pr-2 text-[#F59E0B]">
                                {formatInr(tr.total_charges)}
                              </td>
                              <td
                                data-testid={`bt-trade-net-${tr.trade_id}`}
                                title={`Price Gross (${formatInr(tr.gross_pnl + (tr.rollover_slippage ?? 0))}) - Rollover Slip (${formatInr(tr.rollover_slippage ?? 0)}) - Total Charges (${formatInr(tr.total_charges)}) = Net P&L (${formatInr(tr.net_pnl)})`}
                                className={`tabular-mono py-1.5 pr-2 font-semibold ${tr.net_pnl >= 0 ? "text-[#10B981]" : "text-[#EF4444]"}`}
                              >
                                <div>{formatInr(tr.net_pnl)}</div>
                                <div className="text-[9px] font-normal text-slate-400">
                                  Gross {formatInr(tr.gross_pnl)}
                                </div>
                              </td>
                              <td className="tabular-mono py-1.5 text-slate-100">
                                <div title="Portfolio R (Net P&L / Capital ÷ OAS)">
                                  {formatNum(tr.realized_r)}R
                                </div>
                                {tr.trade_r !== undefined && tr.trade_r !== 0 && (
                                  <div
                                    title={`Trade R (Net P&L / Actual Risk ${formatInr(tr.actual_risk_rupees ?? 0)})`}
                                    className="text-[9px] text-cyan-300"
                                  >
                                    TR {formatNum(tr.trade_r)}R
                                  </div>
                                )}
                              </td>
                            </tr>
                          );
                        })}
                      </tbody>
                    </table>
                  </div>
                )
              )}

              {activeTab === "monte_carlo" && report && (
                <div className="space-y-3">
                  <MonteCarloFanSvg mc={report.monte_carlo} />
                  <div className="grid grid-cols-2 gap-2 md:grid-cols-4 text-[11px] tabular-mono">
                    <div className="rounded border border-[#1E2430] bg-[#0B0F17] p-2">
                      <span className="text-slate-400">P50 Terminal:</span>{" "}
                      <strong className="text-white">{formatInr(report.monte_carlo.terminal_p50, 0)}</strong>
                    </div>
                    <div className="rounded border border-[#1E2430] bg-[#0B0F17] p-2">
                      <span className="text-slate-400">P95 Max DD:</span>{" "}
                      <strong className="text-[#EF4444]">-{formatNum(report.monte_carlo.max_drawdown_p95_pct, 2)}%</strong>
                    </div>
                    <div className="rounded border border-[#1E2430] bg-[#0B0F17] p-2">
                      <span className="text-slate-400">P(Quit Streak):</span>{" "}
                      <strong className="text-amber-300">{formatNum(report.monte_carlo.sim_p_quit_streak * 100, 2)}%</strong>
                    </div>
                    <div className="rounded border border-[#1E2430] bg-[#0B0F17] p-2">
                      <span className="text-slate-400">13-Tier Locked:</span>{" "}
                      <strong className="text-cyan-300">21% (OAS=520)</strong>
                    </div>
                  </div>
                </div>
              )}

              {activeTab === "properties" && renderPropertiesPanel()}
              </div>
              {isRunning && activeTab !== "properties" && (
                <div
                  data-testid="backtest-loading-overlay"
                  role="status"
                  aria-live="polite"
                  className="absolute inset-0 z-20 flex items-center justify-center bg-[#0B0F17]/65 backdrop-blur-[1px]"
                >
                  <div className="mx-4 w-full max-w-md rounded-xl border border-cyan-500/35 bg-[#111827]/95 p-4 text-center shadow-xl">
                    <Loader2 className="mx-auto h-5 w-5 animate-spin text-cyan-400" aria-hidden="true" />
                    <div className="mt-2 text-xs font-semibold text-white">
                      Running {strategyKey} on {symbol.trim().toUpperCase()}…
                    </div>
                    <div className="mt-1 text-[11px] text-slate-400">
                      {expectedStyleProfile.toUpperCase()} • {mcRunsStr} Monte Carlo runs • April 1, 2026 Indian costs.
                      Previous results are disabled until this run completes.
                    </div>
                    <div className="mt-3 h-1 w-full overflow-hidden rounded-full bg-[#1E2430]">
                      <div className="h-full w-2/3 animate-pulse rounded-full bg-gradient-to-r from-cyan-500/40 via-emerald-400 to-cyan-400/60" />
                    </div>
                  </div>
                </div>
              )}
            </div>
          </Panel>
        </Group>
      )}
    </div>
  );
}
