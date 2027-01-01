import { Fragment, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { flexRender, type SortingState } from "@tanstack/react-table";
import {
  getCoreRowModel,
  getSortedRowModel,
  useLegacyTable,
  type LegacyColumnDef,
} from "@tanstack/react-table/legacy";
import {
  ArrowDownUp,
  Calculator,
  Calendar,
  ChevronDown,
  ChevronRight,
  Compass,
  LineChart,
  Maximize2,
  PanelRightClose,
  PanelRightOpen,
  Plus,
  RefreshCw,
  Search,
  SlidersHorizontal,
} from "lucide-react";
import { Group, Panel, Separator } from "react-resizable-panels";

import type { QuantPulseApiClient } from "../api/client";
import { ApiError } from "../api/client";
import {
  DEFAULT_SCAN_SYMBOLS,
  formatNum,
  formatTriggerDateMeta,
  getStyleMeta,
} from "../constants/styles";
import { useSafeShortcuts } from "../hooks/useSafeShortcuts";
import { useQuantStore } from "../store/useQuantStore";
import type {
  ChartCandlePoint,
  CircuitState,
  ConfluenceMatchSummary,
  Direction,
  Exchange,
  LiveTickItem,
  NiftyRegimeStatus,
  PaperTradeRow,
  RankAuditItem,
  ScreenerSignalRow,
  Segment,
  StyleProfile,
  SyncStatusResponse,
  UniversePreset,
  WatchlistRecord,
} from "../types/api";
import { LightweightChartPanel } from "./LightweightChartPanel";
import { PaperTradeTicket } from "./PaperTradeTicket";

interface ScreenerDashboardProps {
  api: QuantPulseApiClient;
  exchange: Exchange;
  segment: Segment;
  styleProfile: StyleProfile;
  isFeedStale: boolean;
  brokerConnected?: boolean;
  circuitState: CircuitState | null;
  latestTicks: Record<string, LiveTickItem>;
  onSelectStyle: (style: StyleProfile) => void;
  onInspectSymbol: (symbol: string, row?: ScreenerSignalRow) => void;
  onOptionsAlertChange?: (alert: ScreenerSignalRow["options_regime_alert"]) => void;
  onDataSynced?: () => void;
}

const STRATEGY_LABELS: Record<string, string> = {
  ALL_STRATEGIES: "ALL-Strategies (Default Presets)",
  sahil_5param: "MASTER 5-Param MTF",
  master_mtf_custom: "MASTER MTF (Custom)",
  gfs_standard: "GFS Standard (RSI 40)",
  gfs_advance: "GFS Advance (RSI 60)",
  adx_3atr_swing: "ADX + 3xATR Swing",
  mod_bb_pullback: "Mod BB (20, 1.0 SD)",
  range_retest: "Range Breakout Retest",
  ema_score_leader: "3-TF EMA Score (0-3)",
};

function auditTierBadgeClass(tier: string): string {
  switch (tier) {
    case "TIER_S":
      return "border-emerald-500/50 bg-emerald-500/20 text-emerald-200";
    case "TIER_A":
      return "border-cyan-500/50 bg-cyan-500/20 text-cyan-200";
    case "TIER_B":
      return "border-amber-500/50 bg-amber-500/20 text-amber-200";
    case "TIER_F":
      return "border-rose-500/50 bg-rose-500/20 text-rose-200";
    default:
      return "border-slate-500/40 bg-slate-500/15 text-slate-300";
  }
}

function verdictBadgeClass(verdict: string): string {
  if (verdict === "BUY_NOW") return "border-emerald-500/50 bg-emerald-500/20 text-emerald-200";
  if (verdict === "WAIT_BREAKOUT") return "border-amber-500/50 bg-amber-500/20 text-amber-200";
  return "border-cyan-500/40 bg-cyan-500/15 text-cyan-200";
}

function fallbackTimeframePair(strategyKey: string, styleProfile: string): [string, string] {
  if (
    strategyKey === "gfs_standard" ||
    strategyKey === "gfs_advance" ||
    strategyKey === "ema_score_leader"
  ) {
    return ["1D", "1M → 1W → 1D"];
  }
  if (styleProfile === "swing_core") return ["1H", "1D → 1H → 1H"];
  if (styleProfile === "trend_invest") return ["1D", "1M → 1W → 1D"];
  if (styleProfile === "positional") return ["1D", "1W → 1D → 1D"];
  if (styleProfile === "day_trading") return ["3m", "1H → 15m → 3m"];
  if (styleProfile === "scalping") return ["1m", "15m → 5m → 1m"];
  return ["1D", "1M → 1W → 1D"];
}

function resolveConfluenceMatches(
  row: ScreenerSignalRow | null,
  allSignals: ScreenerSignalRow[],
): ConfluenceMatchSummary[] {
  if (!row) return [];
  if (row.confluence_matches && row.confluence_matches.length > 0) {
    return row.confluence_matches;
  }
  const byKey = new Map<string, ConfluenceMatchSummary>();
  for (const s of allSignals) {
    if (s.symbol !== row.symbol || s.direction !== row.direction) continue;
    const sk = s.strategy_key ?? "";
    if (!sk || byKey.has(sk)) continue;
    const [execTf, tfStack] = fallbackTimeframePair(sk, String(s.style_profile ?? ""));
    byKey.set(sk, {
      strategy_key: sk,
      strategy_label: s.strategy_label ?? STRATEGY_LABELS[sk] ?? sk,
      preset_name: s.preset_name ?? "Audit Default",
      audit_tier: s.audit_tier ?? "",
      style_profile: String(s.style_profile ?? ""),
      exec_tf: execTf,
      timeframe_stack: tfStack,
      direction: s.direction,
      suitability_verdict:
        s.suitability_verdict ?? (s.status === "SIGNAL_FIRED" ? "BUY_NOW" : "WATCHLIST"),
      entry_price: s.entry_price,
      stop_loss: s.stop_loss,
      tp1_price: s.tp1_price ?? s.lot1_target,
      rr_ratio: s.rr_ratio ?? null,
    });
  }
  return Array.from(byKey.values());
}

function formatConfluenceTooltip(matches: ConfluenceMatchSummary[], direction: string): string {
  if (matches.length === 0) return "";
  const list = matches.map((m) => `${m.strategy_label} [${m.exec_tf}]`).join(", ");
  return `${matches.length}× ${direction}: ${list}`;
}

function renderRsiDivBadge(tag?: string) {
  if (!tag || tag === "NONE") return null;
  const map: Record<string, { label: string; tip: string; cls: string }> = {
    BULL_DIV: {
      label: "BULL DIV",
      tip: "Regular Bullish RSI(14) Divergence: Price LL, RSI HL (reversal support)",
      cls: "border-emerald-500/50 bg-emerald-500/15 text-emerald-300",
    },
    BEAR_DIV: {
      label: "BEAR DIV",
      tip: "Regular Bearish RSI(14) Divergence: Price HH, RSI LH (reversal caution)",
      cls: "border-rose-500/50 bg-rose-500/15 text-rose-300",
    },
    HID_BULL: {
      label: "H.BULL",
      tip: "Hidden Bullish RSI(14) Divergence: Price HL, RSI LL (trend continuation)",
      cls: "border-cyan-500/50 bg-cyan-500/15 text-cyan-200",
    },
    HID_BEAR: {
      label: "H.BEAR",
      tip: "Hidden Bearish RSI(14) Divergence: Price LH, RSI HH (downtrend continuation)",
      cls: "border-amber-500/50 bg-amber-500/15 text-amber-200",
    },
  };
  const info = map[tag];
  if (!info) return null;
  return (
    <span
      title={info.tip}
      data-testid={`rsi-div-badge-${tag}`}
      className={`rounded border px-1.5 py-0.5 text-[9px] font-bold ${info.cls}`}
    >
      {info.label}
    </span>
  );
}

function renderDivPriorityBadge(item: ScreenerSignalRow) {
  const prio = item.divergence_priority ?? 0;
  const dTag = item.rsi_div_daily ?? "NONE";
  const hTag = item.rsi_div_hourly ?? "NONE";
  const wTag = item.rsi_div_weekly ?? "NONE";
  const note =
    item.divergence_note ||
    `RSI(14) Divergence — 1W: ${wTag} | 1D: ${dTag} | 1H: ${hTag} (Priority ${prio >= 0 ? "+" : ""}${prio})`;
  if (prio === 0) {
    return (
      <span
        data-testid={`div-priority-badge-${item.symbol}`}
        title={note}
        className="text-[10px] text-slate-500"
      >
        —
      </span>
    );
  }
  const alignedSet =
    item.direction === "SHORT"
      ? new Set(["BEAR_DIV", "HID_BEAR"])
      : new Set(["BULL_DIV", "HID_BULL"]);
  const hasW = alignedSet.has(wTag);
  const hasD = alignedSet.has(dTag);
  const hasH = alignedSet.has(hTag);
  let label: string;
  let cls: string;
  if (prio >= 2) {
    label = hasD && hasH ? "DIV 1D+1H" : hasW && hasD ? "DIV 1W+1D" : "+2 Dual Div";
    cls = "border-emerald-400/70 bg-emerald-500/20 text-emerald-200";
  } else if (prio === 1) {
    label = hasD ? "DIV 1D" : hasH ? "DIV 1H" : hasW ? "DIV 1W" : "+1 Div";
    cls = "border-teal-400/60 bg-teal-500/15 text-teal-200";
  } else if (prio === -1) {
    label = "-1 Caution";
    cls = "border-amber-400/60 bg-amber-500/15 text-amber-200";
  } else {
    label = "-2 Caution";
    cls = "border-rose-400/60 bg-rose-500/15 text-rose-200";
  }
  return (
    <span
      data-testid={`div-priority-badge-${item.symbol}`}
      title={note}
      className={`rounded border px-1.5 py-0.5 text-[9px] font-bold ${cls}`}
    >
      {label}
    </span>
  );
}

function renderNiftyRegimePill(regime: NiftyRegimeStatus | null) {
  if (!regime || regime.status === "UNAVAILABLE") {
    return (
      <span
        data-testid="nifty-regime-pill"
        className="rounded border border-slate-600/50 bg-slate-800/70 px-1.5 py-0.5 text-[10px] font-semibold text-slate-300"
      >
        NIFTY: UNAVAILABLE
      </span>
    );
  }
  const tip = `NIFTY 50 Close ${regime.close ?? "—"} | EMA20 ${regime.ema20 ?? "—"} | EMA50 ${regime.ema50 ?? "—"} | EMA200 ${regime.ema200 ?? "—"} (${regime.as_of_date ?? "—"})`;
  if (regime.status === "BULL" && regime.expansion_bull) {
    return (
      <span
        data-testid="nifty-regime-pill"
        title={tip}
        className="rounded border border-emerald-500/50 bg-emerald-500/15 px-1.5 py-0.5 text-[10px] font-bold text-emerald-300"
      >
        NIFTY: EXPANSION (&gt;20/50/200)
      </span>
    );
  }
  if (regime.status === "BULL") {
    return (
      <span
        data-testid="nifty-regime-pill"
        title={tip}
        className="rounded border border-amber-500/50 bg-amber-500/15 px-1.5 py-0.5 text-[10px] font-bold text-amber-200"
      >
        NIFTY: DRIFT (&gt;50/200, &lt;20)
      </span>
    );
  }
  if (regime.status === "BEAR") {
    return (
      <span
        data-testid="nifty-regime-pill"
        title={tip}
        className="rounded border border-rose-500/50 bg-rose-500/15 px-1.5 py-0.5 text-[10px] font-bold text-rose-300"
      >
        NIFTY: BEAR
      </span>
    );
  }
  return (
    <span
      data-testid="nifty-regime-pill"
      title={tip}
      className="rounded border border-amber-500/50 bg-amber-500/15 px-1.5 py-0.5 text-[10px] font-bold text-amber-200"
    >
      NIFTY: NEUTRAL
    </span>
  );
}

const UNIVERSE_LABELS: Record<UniversePreset, string> = {
  ACTIVE_FNO: "NSE F&O Universe",
  ALL_FNO: "All F&O + History",
  NIFTY_50: "Nifty 50",
  NIFTY_100: "Nifty 100",
  CASH: "All Cash EQ",
};

function renderStatusBadge(status: string) {
  switch (status) {
    case "SIGNAL_FIRED":
      return (
        <span className="rounded bg-[#10B981]/20 px-2 py-0.5 text-[11px] font-bold text-[#10B981]">
          SIGNAL FIRED (PASS)
        </span>
      );
    case "PULLBACK_READY":
      return (
        <span className="rounded bg-[#06B6D4]/20 px-2 py-0.5 text-[11px] font-bold text-[#06B6D4]">
          PULLBACK READY
        </span>
      );
    case "PROVISIONAL_WAIT":
      return (
        <span className="rounded bg-[#F59E0B]/20 px-2 py-0.5 text-[11px] font-bold text-[#F59E0B]">
          PROVISIONAL
        </span>
      );
    case "REJECTED":
      return (
        <span className="rounded bg-slate-800 px-2 py-0.5 text-[11px] font-medium text-slate-400">
          REJECTED
        </span>
      );
    default:
      return (
        <span className="rounded bg-slate-800 px-2 py-0.5 text-[11px] font-medium text-slate-300">
          {status}
        </span>
      );
  }
}

function buildFallbackRankAudit(row: ScreenerSignalRow): RankAuditItem[] {
  if (row.rank_audit && row.rank_audit.length > 0) return row.rank_audit;
  return [
    {
      rank: "R1",
      label: "Trend",
      passed: row.adx_14 !== null && row.adx_14 > 25,
      detail: row.adx_14 !== null ? `ADX=${row.adx_14.toFixed(1)}` : "N/A",
    },
    {
      rank: "R2",
      label: "Momentum",
      passed: row.rsi_5 !== null && (row.rsi_5 < 35 || row.rsi_5 > 65),
      detail: row.rsi_5 !== null ? `RSI=${row.rsi_5.toFixed(1)}` : "N/A",
    },
    {
      rank: "R3",
      label: "ATR Levels",
      passed: row.entry_price !== null && row.stop_loss !== null,
      detail: row.atr_value !== null ? `ATR=${row.atr_value.toFixed(2)}` : "N/A",
    },
    {
      rank: "R4",
      label: "OBV",
      passed: row.obv_status.startsWith("PASS"),
      detail: row.obv_status,
    },
    {
      rank: "R5",
      label: "Price Action",
      passed: row.status === "SIGNAL_FIRED",
      detail: row.price_action_tag,
    },
  ];
}

export function ScreenerDashboard({
  api,
  exchange,
  segment,
  styleProfile,
  isFeedStale,
  brokerConnected = false,
  circuitState,
  latestTicks,
  onSelectStyle,
  onInspectSymbol,
  onOptionsAlertChange,
  onDataSynced,
}: ScreenerDashboardProps) {
  const styleMeta = getStyleMeta(styleProfile);

  const {
    strategyKey,
    setStrategyKey,
    universePreset,
    setUniversePreset,
    universeSymbols,
    setUniverseSymbols,
    activeWatchlist,
    setActiveWatchlist,
    screenerSignals,
    setScreenerSignals,
    screenerSelectedSymbol,
    setScreenerSelectedSymbol,
    screenerSearch,
    setScreenerSearch,
    screenerRoutingFilter,
    setScreenerRoutingFilter,
    screenerScrollTop,
    setScreenerScrollTop,
    screenerSplitOpen,
    setScreenerSplitOpen,
    expandedAuditKey,
    setExpandedAuditKey,
    openQuickCalc,
    openSetupAdvisor,
    lastScanTimestamp,
    chartFx,
    updateChartFx,
    setFxDrawerOpen,
  } = useQuantStore();

  const [watchlists, setWatchlists] = useState<WatchlistRecord[]>([]);
  const [isLoadingSignals, setIsLoadingSignals] = useState<boolean>(screenerSignals.length === 0);
  const [isScanning, setIsScanning] = useState<boolean>(false);
  const [isSyncingCandles, setIsSyncingCandles] = useState<boolean>(false);
  const [isSyncingEod, setIsSyncingEod] = useState<boolean>(false);
  const [eodSource, setEodSource] = useState<"NSE" | "GROWW">("NSE");
  const [syncMessage, setSyncMessage] = useState<string | null>(null);
  const [scanError, setScanError] = useState<string | null>(null);
  const [showCreateWatchlist, setShowCreateWatchlist] = useState<boolean>(false);
  const [newWatchlistName, setNewWatchlistName] = useState<string>("");
  const [sorting, setSorting] = useState<SortingState>([]);
  const [customSlMode, setCustomSlMode] = useState<"atr" | "swing_low" | "daily_swing_low">("daily_swing_low");
  const [customTierFilter, setCustomTierFilter] = useState<"OFF" | "TIER_1" | "TIER_1_2" | "ALL">("TIER_1_2");
  const [customConfirmMode, setCustomConfirmMode] = useState<"high_break_stop" | "close_above_high">("high_break_stop");
  const [customSwingLb, setCustomSwingLb] = useState<number>(5);
  const [customMinSlPct, setCustomMinSlPct] = useState<number>(1.5);
  const [customLot1Rr, setCustomLot1Rr] = useState<number>(2.0);
  const [customRunnerTrailMode, setCustomRunnerTrailMode] = useState<"atr_pivot" | "daily_swing_low">("atr_pivot");
  const [customRegimeGateMode, setCustomRegimeGateMode] = useState<"off" | "ema_50_200" | "ema_20_50_200">("ema_20_50_200");
  const [customSkipMiddayChop, setCustomSkipMiddayChop] = useState<boolean>(false);
  const [customBlockOpposingDiv, setCustomBlockOpposingDiv] = useState<boolean>(true);
  const [niftyRegime, setNiftyRegime] = useState<NiftyRegimeStatus | null>(null);
  const [syncStatus, setSyncStatus] = useState<SyncStatusResponse | null>(null);
  const isAllStrategies = strategyKey === "ALL_STRATEGIES";

  const [miniCandles, setMiniCandles] = useState<ChartCandlePoint[]>([]);
  const [miniLoading, setMiniLoading] = useState<boolean>(false);
  const [ticketDirectionOverride, setTicketDirectionOverride] = useState<Direction | null>(null);
  const [selectedRowKey, setSelectedRowKey] = useState<string | null>(null);
  const [activePaperBySymbol, setActivePaperBySymbol] = useState<Record<string, PaperTradeRow>>(
    {},
  );

  const searchInputRef = useRef<HTMLInputElement | null>(null);
  const ticketDrawerRef = useRef<HTMLDivElement | null>(null);
  const confluenceCardRef = useRef<HTMLDivElement | null>(null);
  const tableScrollRef = useRef<HTMLDivElement | null>(null);
  const scanAbortRef = useRef<AbortController | null>(null);

  useEffect(() => {
    return () => {
      scanAbortRef.current?.abort();
    };
  }, []);

  const selectedSourceValue = activeWatchlist || `universe:${universePreset}`;

  const refreshActivePaperTrades = useCallback(() => {
    return api
      .fetchPaperTrades(200)
      .then((res) => {
        const map: Record<string, PaperTradeRow> = {};
        for (const t of res.trades) {
          if (t.status === "PENDING" || t.status === "OPEN" || t.status === "PARTIAL") {
            map[t.symbol.toUpperCase()] = t;
          }
        }
        setActivePaperBySymbol(map);
      })
      .catch(() => {});
  }, [api]);

  // Load watchlists & initial signals only when no preserved scan exists in session store
  useEffect(() => {
    let cancelled = false;
    api
      .fetchWatchlists()
      .then((list) => {
        if (!cancelled) setWatchlists(list);
      })
      .catch(() => {});

    void refreshActivePaperTrades();

    if (screenerSignals.length === 0 && lastScanTimestamp === null) {
      setIsLoadingSignals(true);
      api
        .fetchRecentSignals(100)
        .then((rows) => {
          if (!cancelled) {
            setScreenerSignals(rows, rows.length > 0 ? new Date().toISOString() : null);
            const optRow = rows.find((r) => r.options_regime_alert !== undefined);
            if (optRow && onOptionsAlertChange) {
              onOptionsAlertChange(optRow.options_regime_alert ?? null);
            }
          }
        })
        .catch(() => {
          // Leave clean empty CTA on failure
        })
        .finally(() => {
          if (!cancelled) setIsLoadingSignals(false);
        });
    } else {
      setIsLoadingSignals(false);
    }

    return () => {
      cancelled = true;
    };
  }, [api, lastScanTimestamp, onOptionsAlertChange, screenerSignals.length, setScreenerSignals, styleProfile]);

  // Restore exact scroll offset on mount when returning from full Chart Terminal
  useEffect(() => {
    if (typeof api.fetchSyncStatus !== "function") return;
    let cancelled = false;
    api
      .fetchSyncStatus()
      .then((res) => {
        if (!cancelled && res && ("latest_checkpoint_cm" in res || "latest_checkpoint_fo" in res)) {
          setSyncStatus(res);
        }
      })
      .catch(() => {
        // Ignore when running against older stubs/offline startup
      });
    return () => {
      cancelled = true;
    };
  }, [api]);

  useEffect(() => {
    const el = tableScrollRef.current;
    if (el && screenerScrollTop > 0) {
      el.scrollTop = screenerScrollTop;
    }
  }, [screenerScrollTop]);

  // Dynamically load active universe symbols (defaults to NSE F&O Universe)
  useEffect(() => {
    if (activeWatchlist) return;
    let cancelled = false;
    api
      .fetchScreenerUniverse({
        exchange,
        segment: universePreset === "CASH" ? "CASH" : segment,
        interval: "1D",
        preset: universePreset,
        limit: 500,
      })
      .then((res) => {
        if (!cancelled) {
          setUniverseSymbols(res.symbols);
        }
      })
      .catch(() => {
        if (!cancelled) setUniverseSymbols([]);
      });
    return () => {
      cancelled = true;
    };
  }, [activeWatchlist, api, exchange, segment, setUniverseSymbols, universePreset]);

  const activeScanSymbols = useMemo(() => {
    if (activeWatchlist === "default") {
      return DEFAULT_SCAN_SYMBOLS[segment];
    }
    if (activeWatchlist) {
      const found = watchlists.find((w) => String(w.id) === activeWatchlist);
      return found ? found.symbols : [];
    }
    return universeSymbols.length > 0 ? universeSymbols : DEFAULT_SCAN_SYMBOLS[segment];
  }, [activeWatchlist, segment, universeSymbols, watchlists]);

  const [alignedDivOnly, setAlignedDivOnly] = useState<boolean>(false);
  const filteredSignals = useMemo(() => {
    const q = screenerSearch.trim().toUpperCase();
    return screenerSignals.filter((row) => {
      if (q && !row.symbol.toUpperCase().includes(q)) return false;
      if (alignedDivOnly && (row.divergence_priority ?? 0) < 1) return false;
      if (screenerRoutingFilter === "FNO_AND_CASH") {
        return row.routing_bucket === "FNO_AND_CASH" || row.tf_score === 3;
      }
      if (screenerRoutingFilter === "CASH_ONLY") {
        return (
          row.routing_bucket === "CASH_ONLY" || (row.tf_score >= 1 && row.tf_score <= 2)
        );
      }
      if (screenerRoutingFilter === "SIGNALS_ONLY") {
        return row.status === "SIGNAL_FIRED" || row.status === "PULLBACK_READY";
      }
      return true;
    });
  }, [alignedDivOnly, screenerRoutingFilter, screenerSearch, screenerSignals]);

  const selectedIndex = useMemo(() => {
    if (filteredSignals.length === 0) return 0;
    if (selectedRowKey) {
      const keyIdx = filteredSignals.findIndex(
        (r) => `${r.symbol}|${r.strategy_key ?? strategyKey}|${r.direction}` === selectedRowKey,
      );
      if (keyIdx >= 0) return keyIdx;
    }
    const idx = filteredSignals.findIndex((r) => r.symbol === screenerSelectedSymbol);
    return idx >= 0 ? idx : 0;
  }, [filteredSignals, screenerSelectedSymbol, selectedRowKey, strategyKey]);

  const selectedRow = filteredSignals[selectedIndex] ?? null;

  useEffect(() => {
    setTicketDirectionOverride(null);
  }, [selectedRow?.symbol, selectedRow?.direction]);

  // Fetch split-pane chart data for selected row
  useEffect(() => {
    if (!screenerSplitOpen) return;
    const targetSym = selectedRow?.symbol ?? DEFAULT_SCAN_SYMBOLS[segment][0];
    if (!targetSym) return;
    const controller = new AbortController();
    setMiniLoading(true);
    api
      .fetchChartSeries(
        {
          exchange,
          segment: selectedRow?.segment ?? segment,
          interval: styleMeta.execTf,
          symbol: targetSym,
          limit: 120,
          emaFast: chartFx.emaFastPeriod,
          emaSlow: chartFx.emaSlowPeriod,
          smaPeriod: chartFx.smaPeriod,
          bbPeriod: chartFx.bbPeriod,
          bbStd: chartFx.bbStd,
          rsiPeriod: chartFx.rsiPeriod,
          rsiMaPeriod: chartFx.rsiMaPeriod ?? 14,
          divRsiSource: chartFx.divRsiSource ?? "active",
          adxPeriod: chartFx.adxPeriod,
        },
        controller.signal,
      )
      .then((res) => {
        if (!controller.signal.aborted) setMiniCandles(res.candles);
      })
      .catch((err) => {
        if (controller.signal.aborted) return;
        if (err instanceof Error && err.name === "AbortError") return;
        setMiniCandles([]);
      })
      .finally(() => {
        if (!controller.signal.aborted) setMiniLoading(false);
      });
    return () => {
      controller.abort();
    };
  }, [
    api,
    chartFx.adxPeriod,
    chartFx.bbPeriod,
    chartFx.bbStd,
    chartFx.divRsiSource,
    chartFx.emaFastPeriod,
    chartFx.emaSlowPeriod,
    chartFx.rsiMaPeriod,
    chartFx.rsiPeriod,
    chartFx.smaPeriod,
    exchange,
    screenerSplitOpen,
    segment,
    selectedRow?.segment,
    selectedRow?.symbol,
    styleMeta.execTf,
  ]);

  const handleRunScan = useCallback(async (opts?: { preserveSyncMessage?: boolean }) => {
    const cleanQuery = screenerSearch.trim().toUpperCase();
    const scanSymbols =
      activeScanSymbols.length > 0
        ? activeScanSymbols
        : cleanQuery
          ? [cleanQuery]
          : DEFAULT_SCAN_SYMBOLS[segment];
    if (scanSymbols.length === 0) return;

    scanAbortRef.current?.abort();
    const controller = new AbortController();
    scanAbortRef.current = controller;

    setIsScanning(true);
    setScanError(null);
    if (!opts?.preserveSyncMessage) {
      setSyncMessage(null);
    }
    try {
      const scanSegment: Segment = universePreset === "CASH" && !activeWatchlist ? "CASH" : segment;
      const result = await api.scanScreener(
        {
          symbols: scanSymbols,
          exchange,
          segment: scanSegment,
          strategy_key: strategyKey,
          style_profile: styleProfile,
          directions: ["LONG", "SHORT"],
          persist: strategyKey !== "ALL_STRATEGIES",
          ...(strategyKey === "master_mtf_custom"
            ? {
                sl_mode: customSlMode,
                candle_tier_filter: customTierFilter,
                candle_confirm_mode: customConfirmMode,
                swing_lookback: customSwingLb,
                min_sl_pct: customMinSlPct,
                lot1_rr: customLot1Rr,
                runner_trail_mode: customRunnerTrailMode,
                regime_gate_mode: customRegimeGateMode,
                regime_gate_enabled: customRegimeGateMode !== "off",
                skip_midday_chop: customSkipMiddayChop,
                block_opposing_divergence: customBlockOpposingDiv,
              }
            : {}),
        },
        controller.signal,
      );
      if (controller.signal.aborted) return;
      setScreenerSignals(result.signals, new Date().toISOString());
      if (result.nifty_regime) {
        setNiftyRegime(result.nifty_regime);
      }
      setExpandedAuditKey(null);
      const timingNote =
        typeof result.scan_duration_ms === "number"
          ? ` in ${(result.scan_duration_ms / 1000).toFixed(1)}s`
          : "";
      const scanSummary = `Scanned ${scanSymbols.length} ${scanSegment} symbol(s) with ${STRATEGY_LABELS[strategyKey] ?? strategyKey}${timingNote} -> ${result.count} rows.`;
      if (opts?.preserveSyncMessage) {
        setSyncMessage((prev) => (prev ? `${prev} ${scanSummary}` : scanSummary));
      } else {
        setSyncMessage(scanSummary);
      }
      const alertRow = result.signals.find((s) => s.options_regime_alert != null);
      if (onOptionsAlertChange) {
        onOptionsAlertChange(alertRow?.options_regime_alert ?? null);
      }
    } catch (err) {
      if (
        controller.signal.aborted ||
        (err instanceof DOMException && err.name === "AbortError") ||
        (err instanceof Error && err.name === "AbortError")
      ) {
        return;
      }
      setScanError(err instanceof ApiError ? err.detail : "Screener scan failed");
    } finally {
      if (scanAbortRef.current === controller) {
        scanAbortRef.current = null;
        setIsScanning(false);
      }
    }
  }, [
    activeScanSymbols,
    activeWatchlist,
    api,
    customBlockOpposingDiv,
    customConfirmMode,
    customLot1Rr,
    customMinSlPct,
    customRegimeGateMode,
    customRunnerTrailMode,
    customSkipMiddayChop,
    customSlMode,
    customSwingLb,
    customTierFilter,
    exchange,
    onOptionsAlertChange,
    screenerSearch,
    segment,
    setExpandedAuditKey,
    setScreenerSignals,
    strategyKey,
    styleProfile,
    universePreset,
  ]);

  const handleSyncBhavcopyEod = useCallback(async () => {
    setIsSyncingEod(true);
    setScanError(null);
    setSyncMessage(null);
    try {
      const cleanQuery = screenerSearch.trim().toUpperCase();
      const targetSymbols =
        eodSource === "GROWW"
          ? activeScanSymbols.length > 0
            ? activeScanSymbols.slice(0, 20)
            : cleanQuery
              ? [cleanQuery]
              : DEFAULT_SCAN_SYMBOLS[segment]
          : undefined;
      const res = await api.syncBhavcopyEod({
        days_back: 5,
        segment: "BOTH",
        source: eodSource,
        symbols: targetSymbols,
        rebuild_htf: true,
        auto_catchup: true,
      });
      if (
        res.latest_checkpoint_cm !== undefined ||
        res.latest_checkpoint_fo !== undefined ||
        res.latest_checkpoint_options !== undefined
      ) {
        setSyncStatus((prev) => ({
          latest_checkpoint_cm: res.latest_checkpoint_cm ?? prev?.latest_checkpoint_cm ?? null,
          latest_checkpoint_fo: res.latest_checkpoint_fo ?? prev?.latest_checkpoint_fo ?? null,
          latest_checkpoint_options:
            res.latest_checkpoint_options ?? prev?.latest_checkpoint_options ?? null,
          options_snapshot_date: res.options_snapshot_date ?? prev?.options_snapshot_date ?? null,
          last_reconcile: prev?.last_reconcile ?? null,
        }));
      }
      const rowsOpt = res.rows_written_options ?? 0;
      const wroteAny = res.rows_written_cm > 0 || res.rows_written_fo > 0 || rowsOpt > 0;
      const unpublished = res.unpublished_dates ?? [];
      const ps = res.paper_simulation;
      const simNote = ps
        ? ` · Paper Book updated: ${ps.triggered_count} triggered, ${ps.lot1_hit_count} L1 hit, ${ps.closed_count} closed`
        : "";
      const simErr = res.paper_simulation_error
        ? ` · Paper Book sim warning: ${res.paper_simulation_error}`
        : "";
      const srcLabel = (res.source ?? eodSource) === "GROWW" ? "Groww" : "NSE Bhavcopy";
      const unpubNote =
        unpublished.length > 0
          ? ` · Not yet published by NSE (404): ${unpublished.join(", ")}`
          : "";
      const optNote = rowsOpt > 0 ? `, +${rowsOpt} OPT` : "";
      if (wroteAny) {
        setSyncMessage(
          `${srcLabel} EOD synced (+${res.rows_written_cm} CM, +${res.rows_written_fo} FO${optNote} rows)${unpubNote}${simNote}${simErr}.`,
        );
      } else if (unpublished.length > 0) {
        setSyncMessage(
          `${srcLabel} checked (${res.rows_written_cm} CM, ${res.rows_written_fo} FO rows)${unpubNote} — CM: ${res.latest_checkpoint_cm ?? "—"}, FO: ${res.latest_checkpoint_fo ?? "—"}, OPT: ${res.latest_checkpoint_options ?? "—"}${simNote}${simErr}.`,
        );
      } else {
        setSyncMessage(
          `${srcLabel} EOD already up to date (${res.rows_written_cm} CM, ${res.rows_written_fo} FO rows · CM: ${res.latest_checkpoint_cm ?? "—"}, FO: ${res.latest_checkpoint_fo ?? "—"}, OPT: ${res.latest_checkpoint_options ?? "—"})${simNote}${simErr}.`,
        );
      }
      void refreshActivePaperTrades();
      onDataSynced?.();
      if (wroteAny && screenerSignals.length > 0) {
        void handleRunScan({ preserveSyncMessage: true });
      }
    } catch (err) {
      setScanError(err instanceof ApiError ? err.detail : "EOD sync failed");
    } finally {
      setIsSyncingEod(false);
    }
  }, [
    activeScanSymbols,
    api,
    eodSource,
    handleRunScan,
    onDataSynced,
    refreshActivePaperTrades,
    screenerSearch,
    screenerSignals.length,
    segment,
  ]);

  const handleSyncGrowwCandles = useCallback(async () => {
    const cleanQuery = screenerSearch.trim().toUpperCase();
    const targetSymbols =
      activeScanSymbols.length > 0
        ? activeScanSymbols.slice(0, 20)
        : cleanQuery
          ? [cleanQuery]
          : DEFAULT_SCAN_SYMBOLS[segment];
    setIsSyncingCandles(true);
    setScanError(null);
    setSyncMessage(null);
    try {
      const res = await api.backfillCandles({
        symbols: targetSymbols,
        exchange,
        segment,
      });
      const ps = res.paper_simulation;
      const simNote = ps
        ? ` · Paper Book: ${ps.triggered_count} triggered, ${ps.closed_count} closed`
        : "";
      const simErr = res.paper_simulation_error
        ? ` · Paper Book sim warning: ${res.paper_simulation_error}`
        : "";
      const doneMsg = `Synced ${res.total_bars_saved} Groww candles (${res.broker_mode})${simNote}${simErr}.`;
      await handleRunScan();
      void refreshActivePaperTrades();
      setSyncMessage(doneMsg);
    } catch (err) {
      setScanError(err instanceof ApiError ? err.detail : "Groww candle sync failed");
    } finally {
      setIsSyncingCandles(false);
    }
  }, [activeScanSymbols, api, exchange, handleRunScan, refreshActivePaperTrades, screenerSearch, segment]);

  async function handleCreateDefaultWatchlist() {
    const name = newWatchlistName.trim() || `NSE ${segment} Core`;
    try {
      const created = await api.createWatchlist({
        name,
        segment,
        symbols: DEFAULT_SCAN_SYMBOLS[segment],
      });
      const updated = await api.fetchWatchlists();
      setWatchlists(updated);
      setActiveWatchlist(String(created.id));
      setNewWatchlistName("");
      setShowCreateWatchlist(false);
    } catch (err) {
      setScanError(err instanceof ApiError ? err.detail : "Failed to save watchlist");
    }
  }

  const handleSelectIndex = useCallback(
    (nextIdx: number) => {
      const next = filteredSignals[nextIdx];
      if (next) setScreenerSelectedSymbol(next.symbol);
    },
    [filteredSignals, setScreenerSelectedSymbol],
  );

  useSafeShortcuts({
    enabled: true,
    rowCount: filteredSignals.length,
    selectedIndex,
    onSelectIndex: handleSelectIndex,
    onSelectStyle,
    onToggleTicket: () => {
      ticketDrawerRef.current?.focus();
    },
    searchInputRef,
  });

  const handleSourceChange = (val: string) => {
    if (val.startsWith("universe:")) {
      const nextPreset = val.replace("universe:", "") as UniversePreset;
      setActiveWatchlist("");
      setUniversePreset(nextPreset);
    } else {
      setActiveWatchlist(val);
    }
  };

  const columns = useMemo<LegacyColumnDef<ScreenerSignalRow>[]>(
    () => [
      {
        id: "symbol",
        accessorKey: "symbol",
        header: "Stock / Bias",
        cell: ({ row }) => {
          const item = row.original;
          const rowKey = `${item.symbol}-${item.direction}`;
          const isExpanded = expandedAuditKey === rowKey;
          const audit = buildFallbackRankAudit(item);
          const passedRanks = audit.filter((a) => a.passed).length;
          return (
            <div className="space-y-0.5">
              <div className="flex flex-wrap items-center gap-1.5">
                <span className="font-bold text-slate-100">{item.symbol}</span>
                <span
                  className={`rounded px-1.5 py-0.5 text-[10px] font-bold ${
                    item.direction === "LONG"
                      ? "bg-[#10B981]/20 text-[#10B981]"
                      : "bg-[#EF4444]/20 text-[#EF4444]"
                  }`}
                >
                  {item.direction}
                </span>
                {item.data_mode === "EOD_FALLBACK" && (
                  <span
                    title="Intraday candles unavailable; evaluated using 1D EOD bars"
                    className="rounded border border-cyan-500/40 bg-cyan-500/10 px-1 py-0.5 text-[9px] font-semibold text-cyan-300"
                  >
                    1D EOD
                  </span>
                )}
                {item.corporate_action_warning && (
                  <span
                    title={item.corporate_action_warning.message}
                    className="rounded border border-amber-500/50 bg-amber-500/15 px-1 py-0.5 text-[9px] font-bold text-amber-300"
                  >
                    SPLIT CHECK
                  </span>
                )}
                {activePaperBySymbol[item.symbol.toUpperCase()] && (
                  <span
                    data-testid={`in-paper-badge-${item.symbol}`}
                    className="rounded border border-cyan-500/50 bg-cyan-500/15 px-1.5 py-0.5 text-[9px] font-bold text-cyan-200"
                  >
                    In Paper Book: {activePaperBySymbol[item.symbol.toUpperCase()].status}
                  </span>
                )}
                <button
                  type="button"
                  onClick={(e) => {
                    e.stopPropagation();
                    setExpandedAuditKey(isExpanded ? null : rowKey);
                  }}
                  aria-label={`Toggle 5-Rank Audit for ${item.symbol}`}
                  className="inline-flex items-center gap-0.5 rounded border border-[#2A3142] bg-[#0B0F17] px-1.5 py-0.5 text-[10px] tabular-mono text-slate-300 hover:border-cyan-400"
                >
                  {isExpanded ? (
                    <ChevronDown className="h-3 w-3 text-cyan-400" />
                  ) : (
                    <ChevronRight className="h-3 w-3 text-slate-400" />
                  )}
                  {passedRanks}/5
                </button>
              </div>
              <div className="flex flex-wrap items-center gap-1.5 text-[10px]">
                <span
                  data-testid={`candle-pattern-badge-${item.symbol}`}
                  className={
                    item.pattern_badge
                      ? "rounded border border-emerald-500/35 bg-emerald-500/10 px-1.5 py-0.5 font-semibold text-emerald-200"
                      : "text-slate-400"
                  }
                >
                  {item.pattern_badge || item.price_action_tag}
                </span>
                {renderDivPriorityBadge(item)}
                {renderRsiDivBadge(item.rsi_div_tag)}
              </div>
            </div>
          );
        },
      },
      {
        id: "status",
        accessorKey: "status",
        header: "Signal",
        cell: ({ row }) => {
          const item = row.original;
          return (
            <div className="space-y-0.5">
              {renderStatusBadge(item.status)}
              {item.rejection_reason && (
                <div className="text-[10px] text-slate-400">{item.rejection_reason}</div>
              )}
            </div>
          );
        },
      },
      {
        id: "trigger_date_ist",
        accessorFn: (r) => r.trigger_date_ist ?? r.bar_close_time_utc ?? "",
        header: "Trade Trigger Date",
        cell: ({ row }) => {
          const item = row.original;
          const meta = formatTriggerDateMeta({
            barCloseUtc: item.bar_close_time_utc,
            triggerDateIst: item.trigger_date_ist,
            triggerTimeIst: item.trigger_time_ist,
            entryWindowLabel: item.entry_window_label,
          });
          if (!meta) return <span className="text-slate-500">—</span>;
          return (
            <div className="space-y-0.5 whitespace-nowrap" data-testid={`trigger-date-${item.symbol}`}>
              <div className="tabular-mono font-semibold text-slate-100">
                {meta.dateLabel}{" "}
                <span className="text-[10px] font-normal text-slate-400">{meta.timeLabel}</span>
              </div>
              <div className="tabular-mono text-[10px] text-cyan-300">{meta.nextSessionLabel}</div>
            </div>
          );
        },
      },
      {
        id: "tf_score",
        accessorKey: "tf_score",
        header: "Score (M/W/D)",
        cell: ({ row }) => (
          <span className="tabular-mono rounded border border-[#2A3142] bg-[#0B0F17] px-1.5 py-0.5 font-semibold text-slate-100">
            {row.original.tf_score}/3
          </span>
        ),
      },
      {
        id: "adx_14",
        accessorFn: (r) => r.adx_14 ?? -1,
        header: `ADX(14) [${styleMeta.trendTf}]`,
        cell: ({ row }) => (
          <span className="tabular-mono text-slate-200">{formatNum(row.original.adx_14, 1)}</span>
        ),
      },
      {
        id: "rsi_5",
        accessorFn: (r) => r.rsi_5 ?? -1,
        header: `RSI(5) [${styleMeta.momentumTf}]`,
        cell: ({ row }) => (
          <span className="tabular-mono text-slate-200">{formatNum(row.original.rsi_5, 1)}</span>
        ),
      },
      {
        id: "entry_price",
        accessorFn: (r) => r.entry_price ?? 0,
        header: `Entry [${styleMeta.execTf}]`,
        cell: ({ row }) => (
          <span className="tabular-mono font-semibold text-[#06B6D4]">
            {formatNum(row.original.entry_price)}
          </span>
        ),
      },
      {
        id: "stop_loss",
        accessorFn: (r) => r.stop_loss ?? 0,
        header: `SL [${styleMeta.execTf}]`,
        cell: ({ row }) => (
          <span className="tabular-mono text-[#EF4444]">{formatNum(row.original.stop_loss)}</span>
        ),
      },
      {
        id: "obv_status",
        accessorKey: "obv_status",
        header: `OBV [${styleMeta.execTf}]`,
        cell: ({ row }) => {
          const ok = row.original.obv_status.startsWith("PASS");
          return (
            <span
              className={`text-[10px] font-semibold ${ok ? "text-[#10B981]" : "text-slate-400"}`}
            >
              {row.original.obv_status}
            </span>
          );
        },
      },
      {
        id: "actions",
        enableSorting: false,
        header: "",
        cell: ({ row }) => {
          const item = row.original;
          return (
            <div className="inline-flex items-center gap-1">
              <button
                type="button"
                aria-label={`Analyze ${item.symbol} setup`}
                data-testid={`analyze-setup-btn-${item.symbol}`}
                onClick={(e) => {
                  e.stopPropagation();
                  openSetupAdvisor({
                    symbol: item.symbol,
                    segment: item.routing_bucket === "FNO_AND_CASH" ? "FNO" : segment,
                    strategyKey,
                    styleProfile,
                    direction: item.direction,
                  });
                }}
                className="inline-flex items-center rounded-md border border-[#2A3142] bg-[#0B0F17] p-1 text-emerald-300 hover:border-emerald-500/50"
                title="Analyze Setup in Decision Advisor"
              >
                <Compass className="h-3.5 w-3.5" aria-hidden="true" />
              </button>
              <button
                type="button"
                aria-label={`Calculate risk size for ${item.symbol}`}
                onClick={(e) => {
                  e.stopPropagation();
                  openQuickCalc({
                    symbol: item.symbol,
                    segment: item.routing_bucket === "FNO_AND_CASH" ? "FNO" : "CASH",
                    direction: item.direction,
                    entryPrice: item.entry_price,
                    stopLoss: item.stop_loss,
                    lotSize: item.lot_size,
                    entryTimeIst: item.trigger_time_ist ?? item.trigger_date_ist ?? null,
                  });
                }}
                className="inline-flex items-center rounded-md border border-[#2A3142] bg-[#0B0F17] p-1 text-slate-300 hover:border-cyan-500/50 hover:text-cyan-300"
              >
                <Calculator className="h-3.5 w-3.5" aria-hidden="true" />
              </button>
              <button
                type="button"
                aria-label={`Inspect ${item.symbol} MTF chart`}
                onClick={(e) => {
                  e.stopPropagation();
                  onInspectSymbol(item.symbol, item);
                }}
                className="inline-flex items-center gap-1 rounded-md border border-[#2A3142] bg-[#0B0F17] px-2 py-1 text-[11px] font-semibold text-cyan-300 hover:border-cyan-500/50"
              >
                <LineChart className="h-3.5 w-3.5" aria-hidden="true" />
                Inspect
              </button>
            </div>
          );
        },
      },
    ],
    [activePaperBySymbol, expandedAuditKey, onInspectSymbol, openQuickCalc, openSetupAdvisor, segment, setExpandedAuditKey, strategyKey, styleMeta.execTf, styleMeta.momentumTf, styleMeta.trendTf, styleProfile],
  );

  const table = useLegacyTable({
    data: filteredSignals,
    columns,
    state: { sorting },
    onSortingChange: setSorting,
    getCoreRowModel: getCoreRowModel(),
    getSortedRowModel: getSortedRowModel(),
  });

  const isEmptyWatchlist =
    activeWatchlist !== "" && activeWatchlist !== "default" && activeScanSymbols.length === 0;
  const activeStrategyLabel = STRATEGY_LABELS[strategyKey] ?? strategyKey;
  const activeUniverseLabel = activeWatchlist
    ? watchlists.find((w) => String(w.id) === activeWatchlist)?.name ?? "Custom Watchlist"
    : UNIVERSE_LABELS[universePreset];

  const screenerTablePane = (
    <section className="bento-card flex h-full flex-col justify-between p-4">
      <div className="flex flex-col min-h-0">
        {/* Top Toolbar */}
        <div className="flex flex-wrap items-center justify-between gap-2.5 border-b border-[#1E2430] pb-3">
          <div>
            <h1 className="text-base font-semibold text-slate-100">MTF F&amp;O Screener</h1>
            <p className="text-[11px] text-slate-400">
              <span className="tabular-mono text-slate-300">↑/↓</span> step chart,{" "}
              <span className="tabular-mono text-slate-300">1-5</span> style,{" "}
              <span className="tabular-mono text-slate-300">/</span> filter,{" "}
              <span className="tabular-mono text-slate-300">T</span> ticket
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <div className="relative">
              <Search
                className="pointer-events-none absolute top-2 left-2.5 h-3.5 w-3.5 text-slate-400"
                aria-hidden="true"
              />
              <input
                ref={searchInputRef}
                type="search"
                aria-label="Filter screener symbols"
                placeholder="Filter symbol… (/)"
                value={screenerSearch}
                onChange={(e) => setScreenerSearch(e.target.value)}
                className="w-36 rounded-lg border border-[#2A3142] bg-[#0B0F17] py-1.5 pr-2.5 pl-8 text-xs text-slate-100 placeholder:text-slate-500"
              />
            </div>

            <select
              aria-label="Select watchlist"
              data-testid="universe-select"
              value={selectedSourceValue}
              onChange={(e) => handleSourceChange(e.target.value)}
              className="rounded-lg border border-[#2A3142] bg-[#0B0F17] px-2.5 py-1.5 text-xs text-slate-200"
            >
              <option value="universe:ACTIVE_FNO">
                NSE F&amp;O Universe (
                {universePreset === "ACTIVE_FNO" && universeSymbols.length > 0
                  ? universeSymbols.length
                  : "Active F&O"}
                )
              </option>
              <option value="universe:NIFTY_50">Nifty 50 (F&amp;O)</option>
              <option value="universe:NIFTY_100">Nifty 100 (F&amp;O)</option>
              <option value="universe:ALL_FNO">All F&amp;O + History</option>
              <option value="universe:CASH">All Cash EQ</option>
              <option value="default">
                Core {segment} Seed ({DEFAULT_SCAN_SYMBOLS[segment].length})
              </option>
              {watchlists.map((wl) => (
                <option key={wl.id} value={String(wl.id)}>
                  {wl.name} ({wl.symbols.length})
                </option>
              ))}
            </select>

            <select
              aria-label="Scanner strategy"
              data-testid="scanner-strategy-select"
              value={strategyKey}
              onChange={(e) => setStrategyKey(e.target.value)}
              className="rounded-lg border border-[#2A3142] bg-[#0B0F17] px-2.5 py-1.5 text-xs text-slate-200"
            >
              <option value="ALL_STRATEGIES">ALL-Strategies (4-Primary Presets)</option>
              <option value="master_mtf_custom">MASTER MTF (Custom)</option>
              <option value="sahil_5param">MASTER 5-Param MTF</option>
              <option value="gfs_standard">GFS Standard (RSI 40)</option>
              <option value="gfs_advance">GFS Advance (RSI 60)</option>
            </select>

            <button
              type="button"
              aria-label="Create watchlist"
              onClick={() => setShowCreateWatchlist((prev) => !prev)}
              className="rounded-lg border border-[#2A3142] bg-[#0B0F17] p-1.5 text-slate-300 hover:border-cyan-500/40 hover:text-cyan-300"
            >
              <Plus className="h-4 w-4" aria-hidden="true" />
            </button>

            <select
              aria-label="EOD backfill source"
              data-testid="eod-source-select"
              value={eodSource}
              onChange={(e) => setEodSource(e.target.value as "NSE" | "GROWW")}
              className="rounded-lg border border-[#2A3142] bg-[#0B0F17] px-2 py-1.5 text-xs font-semibold text-amber-200 focus:border-amber-500/60 focus:outline-none"
            >
              <option value="NSE">NSE (Default)</option>
              <option value="GROWW">Groww</option>
            </select>

            <button
              type="button"
              onClick={handleSyncBhavcopyEod}
              disabled={isSyncingEod}
              data-testid="sync-bhavcopy-btn"
              className="inline-flex items-center gap-1 rounded-lg border border-amber-500/40 bg-amber-500/10 px-2.5 py-1.5 text-xs font-semibold text-amber-300 transition hover:bg-amber-500/20 disabled:opacity-60"
            >
              {isSyncingEod
                ? `Syncing ${eodSource}…`
                : `Sync EOD (${eodSource === "NSE" ? "NSE" : "Groww"})`}
            </button>

            <button
              type="button"
              onClick={handleSyncGrowwCandles}
              disabled={isSyncingCandles}
              data-testid="sync-candles-btn"
              className="inline-flex items-center gap-1 rounded-lg border border-[#2A3142] bg-[#0B0F17] px-2.5 py-1.5 text-xs font-semibold text-emerald-300 transition hover:border-emerald-500/40 disabled:opacity-60"
            >
              {isSyncingCandles ? "Syncing…" : "Sync Candles"}
            </button>

            <button
              type="button"
              onClick={() => void handleRunScan()}
              disabled={isScanning}
              data-testid="run-scan-btn"
              className="inline-flex items-center gap-1.5 rounded-lg bg-[#06B6D4] px-3 py-1.5 text-xs font-bold text-slate-950 transition hover:bg-cyan-400 disabled:opacity-60"
            >
              <RefreshCw
                className={`h-3.5 w-3.5 ${isScanning ? "animate-spin" : ""}`}
                aria-hidden="true"
              />
              {isScanning ? "Scanning…" : "Scan MTF"}
            </button>

            <button
              type="button"
              onClick={() => setScreenerSplitOpen(!screenerSplitOpen)}
              aria-label={screenerSplitOpen ? "Collapse split chart" : "Expand split chart"}
              title="Toggle Split-Pane Chart Inspector"
              className="rounded-lg border border-[#2A3142] bg-[#0B0F17] p-1.5 text-slate-300 hover:border-cyan-500/40 hover:text-cyan-300"
            >
              {screenerSplitOpen ? (
                <PanelRightClose className="h-4 w-4" aria-hidden="true" />
              ) : (
                <PanelRightOpen className="h-4 w-4" aria-hidden="true" />
              )}
            </button>
          </div>
        </div>

        {/* Unmistakable Active Scan Context Strip (Pillar 2 #2) */}
        <div
          data-testid="active-scan-context-strip"
          className="mt-2.5 flex flex-wrap items-center justify-between gap-2 rounded-lg border border-[#2A3142] bg-[#0B0F17] px-3 py-1.5 text-[11px] text-slate-300"
        >
          <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
            <span>
              Strategy: <strong className="text-cyan-300">{activeStrategyLabel}</strong>
            </span>
            <span className="text-slate-600">•</span>
            <span>
              Mode: <strong className="text-white">{styleMeta.label}</strong>
            </span>
            <span className="text-slate-600">•</span>
            <span className="tabular-mono">
              Trend: <strong className="text-emerald-300">{styleMeta.trendTf}</strong> → Momentum:{" "}
              <strong className="text-amber-300">{styleMeta.momentumTf}</strong> → Execution:{" "}
              <strong className="text-cyan-300">{styleMeta.execTf}</strong>
            </span>
            <span className="text-slate-600">•</span>
            <span className="tabular-mono">
              Universe:{" "}
              <strong className="text-white">
                {activeUniverseLabel} ({activeScanSymbols.length})
              </strong>
            </span>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            {renderNiftyRegimePill(niftyRegime)}
            {syncStatus &&
              (syncStatus.latest_checkpoint_cm ||
                syncStatus.latest_checkpoint_fo ||
                syncStatus.latest_checkpoint_options) && (
                <span
                  data-testid="data-freshness-pill"
                  title={`Latest Bhavcopy checkpoints — Spot/CM: ${syncStatus.latest_checkpoint_cm ?? "—"} | F&O Futures: ${syncStatus.latest_checkpoint_fo ?? "—"} | Options History: ${syncStatus.latest_checkpoint_options ?? "—"} | Snapshot: ${syncStatus.options_snapshot_date ?? "—"}`}
                  className={`tabular-mono rounded border px-1.5 py-0.5 text-[10px] font-semibold ${
                    syncStatus.latest_checkpoint_cm &&
                    syncStatus.latest_checkpoint_fo &&
                    syncStatus.latest_checkpoint_fo < syncStatus.latest_checkpoint_cm
                      ? "border-amber-500/50 bg-amber-500/15 text-amber-200"
                      : "border-emerald-500/40 bg-emerald-500/10 text-emerald-300"
                  }`}
                >
                  CM {syncStatus.latest_checkpoint_cm ?? "—"} · FO{" "}
                  {syncStatus.latest_checkpoint_fo ?? "—"} · OPT{" "}
                  {syncStatus.latest_checkpoint_options ?? "—"}
                </span>
              )}
            <span className="tabular-mono text-[10px] text-slate-400">
              Feed:{" "}
              <strong
                className={
                  brokerConnected && !isFeedStale ? "text-emerald-300" : "text-amber-300"
                }
              >
                {brokerConnected && !isFeedStale ? "Live Groww" : "Parquet Cache / Free EOD"}
              </strong>
            </span>
          </div>
        </div>

        {isAllStrategies && (
          <div
            data-testid="all-strategies-banner"
            className="mt-2 flex flex-wrap items-center justify-between gap-2 rounded-lg border border-emerald-500/35 bg-emerald-950/20 px-3 py-1.5 text-[11px] text-emerald-100"
          >
            <span>
              Scanning entire universe against the <strong>4 active primary strategies</strong>{" "}
              (2020–2026 audit-winning default presets, single-pass Parquet read).
            </span>
          </div>
        )}

        {strategyKey === "master_mtf_custom" && (
          <div
            data-testid="screener-custom-controls"
            className="mt-2 flex flex-wrap items-center gap-2 rounded-lg border border-cyan-500/30 bg-cyan-950/15 px-3 py-1.5 text-[11px]"
          >
            <span className="font-semibold text-cyan-300">Custom V2.2a:</span>
            <label className="inline-flex items-center gap-1 text-slate-300">
              SL
              <select
                aria-label="Stop Loss Mode"
                data-testid="screener-sl-mode"
                value={customSlMode}
                onChange={(e) =>
                  setCustomSlMode(
                    e.target.value as "atr" | "swing_low" | "daily_swing_low",
                  )
                }
                className="rounded border border-[#2A3142] bg-[#0B0F17] px-1.5 py-0.5 text-[11px] text-white"
              >
                <option value="daily_swing_low">Daily Swing</option>
                <option value="swing_low">1H Swing</option>
                <option value="atr">ATR</option>
              </select>
            </label>
            <label className="inline-flex items-center gap-1 text-slate-300">
              Tier
              <select
                aria-label="Candle Tier Filter"
                data-testid="screener-tier-filter"
                value={customTierFilter}
                onChange={(e) =>
                  setCustomTierFilter(e.target.value as "OFF" | "TIER_1" | "TIER_1_2" | "ALL")
                }
                className="rounded border border-[#2A3142] bg-[#0B0F17] px-1.5 py-0.5 text-[11px] text-white"
              >
                <option value="OFF">Off</option>
                <option value="TIER_1">Tier 1 Only</option>
                <option value="TIER_1_2">Tier 1–2 (Default)</option>
                <option value="ALL">All (T1–T3)</option>
              </select>
            </label>
            <label className="inline-flex items-center gap-1 text-slate-300">
              Confirm
              <select
                aria-label="Candle Confirmation Mode"
                data-testid="screener-confirm-mode"
                value={customConfirmMode}
                onChange={(e) =>
                  setCustomConfirmMode(
                    e.target.value as "high_break_stop" | "close_above_high",
                  )
                }
                className="rounded border border-[#2A3142] bg-[#0B0F17] px-1.5 py-0.5 text-[11px] text-white"
              >
                <option value="high_break_stop">High Break Stop (+1 tick)</option>
                <option value="close_above_high">Close Above High</option>
              </select>
            </label>
            <label className="inline-flex items-center gap-1 text-slate-300">
              Swing SL
              <input
                type="number"
                min={3}
                max={20}
                value={customSwingLb}
                onChange={(e) =>
                  setCustomSwingLb(Math.max(3, Math.min(20, Number(e.target.value) || 7)))
                }
                className="tabular-mono w-12 rounded border border-[#2A3142] bg-[#0B0F17] px-1.5 py-0.5 text-[11px] text-white"
              />
            </label>
            <label className="inline-flex items-center gap-1 text-slate-300">
              Min SL %
              <input
                type="number"
                data-testid="screener-min-sl-pct"
                min={0}
                max={5}
                step={0.25}
                value={customMinSlPct}
                onChange={(e) =>
                  setCustomMinSlPct(Math.max(0, Math.min(5, Number(e.target.value) || 0)))
                }
                className="tabular-mono w-12 rounded border border-[#2A3142] bg-[#0B0F17] px-1.5 py-0.5 text-[11px] text-white"
              />
            </label>
            <label className="inline-flex items-center gap-1 text-slate-300">
              L1 R:R
              <input
                type="number"
                min={0.5}
                max={5}
                step={0.25}
                value={customLot1Rr}
                onChange={(e) =>
                  setCustomLot1Rr(Math.max(0.5, Math.min(5, Number(e.target.value) || 2.0)))
                }
                className="tabular-mono w-12 rounded border border-[#2A3142] bg-[#0B0F17] px-1.5 py-0.5 text-[11px] text-white"
              />
            </label>
            <label className="inline-flex items-center gap-1 text-slate-300">
              Runner
              <select
                aria-label="Runner Trail Mode"
                data-testid="screener-runner-trail-mode"
                value={customRunnerTrailMode}
                onChange={(e) =>
                  setCustomRunnerTrailMode(e.target.value as "atr_pivot" | "daily_swing_low")
                }
                className="rounded border border-[#2A3142] bg-[#0B0F17] px-1.5 py-0.5 text-[11px] text-white"
              >
                <option value="atr_pivot">ATR Pivot</option>
                <option value="daily_swing_low">Daily Swing</option>
              </select>
            </label>
            <label className="inline-flex items-center gap-1 text-slate-200">
              Regime
              <select
                aria-label="NIFTY 50 Regime Gate Mode"
                data-testid="screener-regime-gate-mode"
                value={customRegimeGateMode}
                onChange={(e) =>
                  setCustomRegimeGateMode(
                    e.target.value as "off" | "ema_50_200" | "ema_20_50_200",
                  )
                }
                className="rounded border border-[#2A3142] bg-[#0B0F17] px-1.5 py-0.5 text-[11px] text-white"
              >
                <option value="off">Off</option>
                <option value="ema_50_200">NIFTY &gt; 50 &amp; 200</option>
                <option value="ema_20_50_200">NIFTY &gt; 20 &gt; 50 &gt; 200 (Expansion)</option>
              </select>
            </label>
            <label className="inline-flex items-center gap-1 text-slate-200">
              <input
                type="checkbox"
                data-testid="screener-skip-midday-chop"
                checked={customSkipMiddayChop}
                onChange={(e) => setCustomSkipMiddayChop(e.target.checked)}
              />
              Skip Midday Chop (11:15–13:15)
            </label>
            <label className="inline-flex items-center gap-1 text-slate-200">
              <input
                type="checkbox"
                data-testid="screener-block-opposing-div"
                checked={customBlockOpposingDiv}
                onChange={(e) => setCustomBlockOpposingDiv(e.target.checked)}
              />
              Block Bear Div
            </label>
          </div>
        )}

        {syncMessage && (
          <div
            role="status"
            className="mt-2.5 rounded-lg border border-[#10B981]/40 bg-[#10B981]/12 px-3 py-1.5 text-xs text-emerald-100"
          >
            {syncMessage}
          </div>
        )}

        {/* Routing filter tabs */}
        <div className="mt-2.5 flex flex-wrap items-center justify-between gap-2 text-[11px]">
          <div className="flex flex-wrap items-center gap-1.5">
            {(
              [
                ["ALL", `All Ranked (${screenerSignals.length})`],
                ["SIGNALS_ONLY", "Signals Only"],
                ["FNO_AND_CASH", "F&O + Cash (Score 3)"],
                ["CASH_ONLY", "Cash Only (Score 1–2)"],
              ] as const
            ).map(([key, label]) => (
              <button
                key={key}
                type="button"
                onClick={() => setScreenerRoutingFilter(key)}
                className={`rounded px-2 py-0.5 font-semibold transition ${
                  screenerRoutingFilter === key
                    ? "bg-[#06B6D4]/20 text-[#06B6D4] ring-1 ring-[#06B6D4]/40"
                    : "bg-[#0B0F17] text-slate-400 hover:text-slate-200"
                }`}
              >
                {label}
              </button>
            ))}
            <button
              type="button"
              data-testid="filter-aligned-div-only"
              onClick={() => setAlignedDivOnly((prev) => !prev)}
              className={`rounded border px-2 py-0.5 font-semibold transition ${
                alignedDivOnly
                  ? "border-emerald-400/60 bg-emerald-500/20 text-emerald-200"
                  : "border-[#2A3142] bg-[#0B0F17] text-slate-400 hover:text-emerald-200"
              }`}
            >
              Aligned RSI Div Only
            </button>
          </div>
          {filteredSignals.length > 0 && (
            <span className="tabular-mono text-[10px] text-slate-400">
              Showing {filteredSignals.length} row(s) • Click column headers to sort
            </span>
          )}
        </div>

        {showCreateWatchlist && (
          <div className="mt-2.5 flex flex-wrap items-center gap-2 rounded-lg border border-[#1E2430] bg-[#0B0F17] p-2.5">
            <input
              type="text"
              aria-label="New watchlist name"
              placeholder={`New ${segment} Watchlist Name`}
              value={newWatchlistName}
              onChange={(e) => setNewWatchlistName(e.target.value)}
              className="rounded border border-[#2A3142] bg-[#111827] px-2.5 py-1 text-xs text-slate-100"
            />
            <button
              type="button"
              onClick={handleCreateDefaultWatchlist}
              className="rounded bg-[#10B981] px-3 py-1 text-xs font-bold text-slate-950"
            >
              Save Seeded Watchlist
            </button>
          </div>
        )}

        {scanError && (
          <div
            role="alert"
            className="mt-2.5 rounded-lg border border-red-500/40 bg-red-950/40 px-3 py-2 text-xs text-red-200"
          >
            {scanError}
          </div>
        )}

        {/* Loading / Empty / TanStack Table */}
        {isLoadingSignals || isScanning ? (
          <div className="mt-4 space-y-2" aria-busy="true" data-testid="screener-skeleton">
            {Array.from({ length: 6 }).map((_, idx) => (
              <div
                key={idx}
                className="h-10 animate-pulse rounded-md border border-[#1E2430] bg-[#0B0F17]"
              />
            ))}
          </div>
        ) : isEmptyWatchlist || filteredSignals.length === 0 ? (
          <div
            data-testid="empty-screener-cta"
            className="mt-6 flex flex-col items-center justify-center rounded-xl border border-dashed border-[#2A3142] bg-[#0B0F17] p-8 text-center"
          >
            <p className="text-sm font-semibold text-slate-100">
              {isEmptyWatchlist
                ? "This watchlist has no symbols configured."
                : "No screener scan rows loaded yet."}
            </p>
            <p className="mt-1 max-w-md text-xs text-slate-400">
              Scan {activeUniverseLabel} ({activeScanSymbols.length} symbols) with{" "}
              {activeStrategyLabel} ({styleMeta.label}) to shortlist LONG &amp; SHORT setups.
            </p>
            <div className="mt-4 flex flex-wrap justify-center gap-2">
              <button
                type="button"
                onClick={() => void handleRunScan()}
                className="rounded-lg bg-[#10B981] px-4 py-2 text-xs font-bold text-slate-950 hover:bg-emerald-400"
              >
                Run {activeStrategyLabel} Scan
              </button>
              <button
                type="button"
                onClick={() => setShowCreateWatchlist(true)}
                className="rounded-lg border border-[#2A3142] px-4 py-2 text-xs font-medium text-slate-200 hover:border-cyan-500/40"
              >
                Create Custom Watchlist
              </button>
            </div>
          </div>
        ) : isAllStrategies ? (
          <div
            ref={tableScrollRef}
            onScroll={(e) => setScreenerScrollTop(e.currentTarget.scrollTop)}
            data-testid="all-strategies-table"
            className="mt-3 max-h-[620px] overflow-auto rounded-lg border border-[#1E2430]"
          >
            <table className="w-full border-collapse text-left text-xs">
              <thead className="sticky top-0 z-10 bg-[#0B0F17]">
                <tr className="border-b border-[#1E2430] text-[10px] font-semibold uppercase tracking-wide text-slate-400">
                  <th className="px-2.5 py-2 whitespace-nowrap">Symbol</th>
                  <th className="px-2.5 py-2 whitespace-nowrap">Strategy (Preset)</th>
                  <th className="px-2.5 py-2 whitespace-nowrap">Style</th>
                  <th className="px-2.5 py-2 whitespace-nowrap">Verdict</th>
                  <th className="px-2.5 py-2 whitespace-nowrap">Entry (₹)</th>
                  <th className="px-2.5 py-2 whitespace-nowrap">SL (₹ / %)</th>
                  <th className="px-2.5 py-2 whitespace-nowrap">TP1 (₹)</th>
                  <th className="px-2.5 py-2 whitespace-nowrap">TP2 (₹)</th>
                  <th className="px-2.5 py-2 whitespace-nowrap">R:R</th>
                  <th className="px-2.5 py-2 whitespace-nowrap">Div / Pattern</th>
                  <th className="px-2.5 py-2 whitespace-nowrap">Action</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[#1E2430]/80">
                {filteredSignals.map((item) => {
                  const rowKey = `${item.symbol}|${item.strategy_key ?? strategyKey}|${item.direction}`;
                  const isSelected =
                    selectedRow?.symbol === item.symbol &&
                    selectedRow?.direction === item.direction &&
                    selectedRow?.strategy_key === item.strategy_key;
                  const verdict = item.suitability_verdict ?? (item.status === "SIGNAL_FIRED" ? "BUY_NOW" : "WATCHLIST");
                  const verdictCls =
                    verdict === "BUY_NOW"
                      ? "border-emerald-500/50 bg-emerald-500/20 text-emerald-200"
                      : verdict === "WAIT_BREAKOUT"
                        ? "border-amber-500/50 bg-amber-500/20 text-amber-200"
                        : "border-cyan-500/40 bg-cyan-500/15 text-cyan-200";
                  const confCount = item.multi_strategy_confluence_count ?? 1;
                  const rowConfMatches =
                    confCount >= 2 ? resolveConfluenceMatches(item, screenerSignals) : [];
                  const confTooltip =
                    rowConfMatches.length >= 2
                      ? formatConfluenceTooltip(rowConfMatches, item.direction)
                      : `Matches ${confCount} strategies in the same direction`;
                  const tp1 = item.tp1_price ?? item.lot1_target;
                  const tp2 = item.tp2_price ?? null;
                  return (
                    <tr
                      key={rowKey}
                      data-testid={`all-strat-row-${item.symbol}-${item.strategy_key ?? ""}`}
                      onClick={() => {
                        setSelectedRowKey(rowKey);
                        setScreenerSelectedSymbol(item.symbol);
                        onInspectSymbol(item.symbol, item);
                      }}
                      className={`cursor-pointer transition ${
                        isSelected
                          ? "bg-[#161F30] ring-1 ring-inset ring-[#06B6D4]/40"
                          : "hover:bg-[#0B0F17]/80"
                      }`}
                    >
                      <td className="px-2.5 py-2 whitespace-nowrap">
                        <div className="flex items-center gap-1.5">
                          <span className="font-bold text-white">{item.symbol}</span>
                          <span
                            className={`rounded px-1 py-0.5 text-[9px] font-bold ${
                              item.direction === "LONG"
                                ? "bg-emerald-500/15 text-emerald-300"
                                : "bg-rose-500/15 text-rose-300"
                            }`}
                          >
                            {item.direction}
                          </span>
                          {confCount >= 2 && (
                            <button
                              type="button"
                              data-testid={`confluence-badge-${item.symbol}-${item.direction}`}
                              title={confTooltip}
                              onClick={(e) => {
                                e.stopPropagation();
                                setSelectedRowKey(rowKey);
                                setScreenerSelectedSymbol(item.symbol);
                                setTicketDirectionOverride(null);
                                confluenceCardRef.current?.scrollIntoView?.({
                                  behavior: "smooth",
                                  block: "nearest",
                                });
                              }}
                              className="rounded border border-purple-400/50 bg-purple-500/20 px-1 py-0.5 text-[9px] font-bold text-purple-200 transition hover:border-purple-300 hover:bg-purple-500/35"
                            >
                              {confCount}×
                            </button>
                          )}
                        </div>
                      </td>
                      <td className="px-2.5 py-2">
                        <div className="font-medium text-slate-100">
                          {item.strategy_label ?? STRATEGY_LABELS[item.strategy_key ?? ""] ?? item.strategy_key}
                        </div>
                        <div className="text-[10px] text-slate-400">
                          {item.preset_name ?? "Audit Default"}
                          {item.audit_tier && (
                            <span className="ml-1 text-cyan-300">[{item.audit_tier.replace("_", " ")}]</span>
                          )}
                        </div>
                      </td>
                      <td className="px-2.5 py-2 tabular-mono text-[11px] text-slate-300 whitespace-nowrap">
                        {item.style_profile}
                      </td>
                      <td className="px-2.5 py-2 whitespace-nowrap">
                        <span className={`rounded border px-1.5 py-0.5 text-[10px] font-bold ${verdictCls}`}>
                          {verdict}
                        </span>
                      </td>
                      <td className="px-2.5 py-2 tabular-mono text-slate-100 whitespace-nowrap">
                        {item.entry_price !== null ? `₹${formatNum(item.entry_price)}` : "—"}
                      </td>
                      <td className="px-2.5 py-2 tabular-mono text-rose-300 whitespace-nowrap">
                        {item.stop_loss !== null ? `₹${formatNum(item.stop_loss)}` : "—"}
                        {item.sl_pct != null && (
                          <span className="ml-1 text-[10px] text-slate-400">
                            ({item.sl_pct.toFixed(1)}%)
                          </span>
                        )}
                      </td>
                      <td className="px-2.5 py-2 tabular-mono text-emerald-300 whitespace-nowrap">
                        {tp1 !== null && tp1 !== undefined ? `₹${formatNum(tp1)}` : "—"}
                      </td>
                      <td className="px-2.5 py-2 tabular-mono text-cyan-300 whitespace-nowrap">
                        {tp2 !== null ? `₹${formatNum(tp2)}` : "—"}
                      </td>
                      <td className="px-2.5 py-2 tabular-mono text-slate-200 whitespace-nowrap">
                        {item.rr_ratio != null ? `${item.rr_ratio.toFixed(2)}R` : "—"}
                      </td>
                      <td className="px-2.5 py-2">
                        <div className="flex flex-wrap items-center gap-1">
                          {renderDivPriorityBadge(item)}
                          <span className="max-w-[160px] truncate text-[10px] text-slate-300" title={item.candle_pattern ?? item.price_action_tag}>
                            {item.candle_pattern ?? item.price_action_tag}
                          </span>
                        </div>
                      </td>
                      <td className="px-2.5 py-2 whitespace-nowrap">
                        <div className="inline-flex items-center gap-1">
                          <button
                            type="button"
                            data-testid={`all-strat-inspect-${item.symbol}-${item.strategy_key ?? ""}`}
                            onClick={(e) => {
                              e.stopPropagation();
                              setSelectedRowKey(rowKey);
                              setScreenerSelectedSymbol(item.symbol);
                              onInspectSymbol(item.symbol, item);
                            }}
                            className="rounded border border-[#2A3142] bg-[#0B0F17] px-2 py-0.5 text-[10px] font-semibold text-cyan-300 hover:border-cyan-400"
                          >
                            Inspect
                          </button>
                          <button
                            type="button"
                            data-testid={`all-strat-stage-${item.symbol}-${item.strategy_key ?? ""}`}
                            onClick={(e) => {
                              e.stopPropagation();
                              setSelectedRowKey(rowKey);
                              setScreenerSelectedSymbol(item.symbol);
                              setTicketDirectionOverride(item.direction);
                              ticketDrawerRef.current?.scrollIntoView?.({ behavior: "smooth", block: "nearest" });
                            }}
                            className="rounded border border-emerald-500/40 bg-emerald-500/15 px-2 py-0.5 text-[10px] font-semibold text-emerald-200 hover:bg-emerald-500/25"
                          >
                            Stage Paper
                          </button>
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        ) : (
          <div
            ref={tableScrollRef}
            onScroll={(e) => setScreenerScrollTop(e.currentTarget.scrollTop)}
            className="mt-3 max-h-[620px] overflow-auto rounded-lg border border-[#1E2430]"
          >
            <table className="w-full border-collapse text-left text-xs">
              <thead className="sticky top-0 z-10 bg-[#0B0F17]">
                {table.getHeaderGroups().map((headerGroup) => (
                  <tr
                    key={headerGroup.id}
                    className="border-b border-[#1E2430] text-[11px] font-semibold uppercase tracking-wide text-slate-400"
                  >
                    {headerGroup.headers.map((header) => {
                      const canSort = header.column.getCanSort();
                      return (
                        <th
                          key={header.id}
                          scope="col"
                          className="px-2.5 py-2 whitespace-nowrap select-none"
                        >
                          {header.isPlaceholder ? null : canSort ? (
                            <button
                              type="button"
                              onClick={header.column.getToggleSortingHandler()}
                              className="inline-flex items-center gap-1 hover:text-slate-200"
                            >
                              {flexRender(header.column.columnDef.header, header.getContext())}
                              <ArrowDownUp className="h-3 w-3 text-slate-500" aria-hidden="true" />
                            </button>
                          ) : (
                            flexRender(header.column.columnDef.header, header.getContext())
                          )}
                        </th>
                      );
                    })}
                  </tr>
                ))}
              </thead>
              <tbody className="divide-y divide-[#1E2430]/80">
                {table.getRowModel().rows.map((row) => {
                  const item = row.original;
                  const rowKey = `${item.symbol}-${item.direction}`;
                  const isSelected = selectedRow?.symbol === item.symbol && selectedRow?.direction === item.direction;
                  const isExpanded = expandedAuditKey === rowKey;
                  const audit = buildFallbackRankAudit(item);
                  return (
                    <Fragment key={rowKey}>
                      <tr
                        onClick={() => setScreenerSelectedSymbol(item.symbol)}
                        data-selected={isSelected ? "true" : "false"}
                        className={`cursor-pointer transition ${
                          isSelected
                            ? "bg-[#161F30] ring-1 ring-inset ring-[#06B6D4]/40"
                            : "hover:bg-[#0B0F17]/80"
                        }`}
                      >
                        {row.getVisibleCells().map((cell) => (
                          <td key={cell.id} className="px-2.5 py-2 align-middle">
                            {flexRender(cell.column.columnDef.cell, cell.getContext())}
                          </td>
                        ))}
                      </tr>
                      {isExpanded && (
                        <tr data-testid={`rank-audit-row-${item.symbol}-${item.direction}`}>
                          <td colSpan={columns.length} className="bg-[#0B0F17] px-3 py-2.5">
                            <div className="grid grid-cols-1 gap-2 sm:grid-cols-5">
                              {audit.map((r) => (
                                <div
                                  key={r.rank}
                                  className={`rounded border px-2 py-1.5 text-[11px] ${
                                    r.passed
                                      ? "border-[#10B981]/40 bg-[#10B981]/10"
                                      : "border-[#2A3142] bg-[#111827]"
                                  }`}
                                >
                                  <div className="flex items-center justify-between font-semibold">
                                    <span className="text-slate-200">
                                      {r.rank} {r.label}
                                    </span>
                                    <span className={r.passed ? "text-[#10B981]" : "text-rose-400"}>
                                      {r.passed ? "✓" : "✗"}
                                    </span>
                                  </div>
                                  <div className="mt-0.5 truncate tabular-mono text-[10px] text-slate-400">
                                    {r.detail}
                                  </div>
                                </div>
                              ))}
                            </div>
                          </td>
                        </tr>
                      )}
                    </Fragment>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </section>
  );

  const splitTriggerMeta = selectedRow
    ? formatTriggerDateMeta({
        barCloseUtc: selectedRow.bar_close_time_utc,
        triggerDateIst: selectedRow.trigger_date_ist,
        triggerTimeIst: selectedRow.trigger_time_ist,
        entryWindowLabel: selectedRow.entry_window_label,
      })
    : formatTriggerDateMeta({
        epochSec: miniCandles[miniCandles.length - 1]?.time ?? null,
        barCloseUtc: miniCandles[miniCandles.length - 1]?.bar_close_time_utc ?? null,
        triggerDateIst: miniCandles[miniCandles.length - 1]?.trigger_date_ist ?? null,
        triggerTimeIst: miniCandles[miniCandles.length - 1]?.trigger_time_ist ?? null,
      });

  const activeConfluenceMatches = useMemo(
    () => (isAllStrategies ? resolveConfluenceMatches(selectedRow, screenerSignals) : []),
    [isAllStrategies, selectedRow, screenerSignals],
  );
  const activeOpposingMatches = useMemo(
    () => (isAllStrategies ? (selectedRow?.opposing_strategy_matches ?? []) : []),
    [isAllStrategies, selectedRow],
  );
  const showConfluenceCard =
    isAllStrategies &&
    selectedRow !== null &&
    (activeConfluenceMatches.length >= 2 || activeOpposingMatches.length > 0);
  const tier1ConfluenceCount = useMemo(
    () =>
      activeConfluenceMatches.filter(
        (m) => m.audit_tier === "TIER_S" || m.audit_tier === "TIER_A",
      ).length,
    [activeConfluenceMatches],
  );

  const splitChartPane = (
    <aside className="flex h-full flex-col gap-3">
      <div className="bento-card p-3">
        <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
          <div>
            <h2 className="text-xs font-semibold text-slate-100">
              {selectedRow?.symbol ?? DEFAULT_SCAN_SYMBOLS[segment][0]} •{" "}
              <span className="tabular-mono text-cyan-300">{styleMeta.execTf}</span> Split Inspector
            </h2>
            <p className="text-[11px] text-slate-400">
              LTP{" "}
              <span className="tabular-mono text-slate-100">
                {latestTicks[selectedRow?.symbol ?? ""]
                  ? formatNum(latestTicks[selectedRow?.symbol ?? ""].ltp)
                  : formatNum(miniCandles[miniCandles.length - 1]?.close ?? null)}
              </span>
            </p>
          </div>
          <div className="flex items-center gap-1.5">
            <button
              type="button"
              onClick={() => setFxDrawerOpen(true)}
              aria-label="Open fx indicators drawer"
              className="inline-flex items-center gap-1 rounded border border-[#2A3142] bg-[#0B0F17] px-2 py-1 text-[11px] text-cyan-300 hover:border-cyan-400"
            >
              <SlidersHorizontal className="h-3 w-3" />
              fx
            </button>
            {selectedRow && (
              <>
                <button
                  type="button"
                  aria-label="Open Quick Risk Calculator for selected symbol"
                  onClick={() =>
                    openQuickCalc({
                      symbol: selectedRow.symbol,
                      segment: selectedRow.routing_bucket === "FNO_AND_CASH" ? "FNO" : "CASH",
                      direction: selectedRow.direction,
                      entryPrice: selectedRow.entry_price,
                      stopLoss: selectedRow.stop_loss,
                      lotSize: selectedRow.lot_size,
                      entryTimeIst: selectedRow.trigger_time_ist ?? selectedRow.trigger_date_ist ?? null,
                    })
                  }
                  className="inline-flex items-center gap-1 rounded border border-[#2A3142] bg-[#0B0F17] px-2 py-1 text-[11px] text-cyan-300 hover:border-cyan-400"
                >
                  <Calculator className="h-3 w-3" />
                  Calc
                </button>
                <button
                  type="button"
                  onClick={() => onInspectSymbol(selectedRow.symbol, selectedRow)}
                  className="inline-flex items-center gap-1 rounded border border-[#2A3142] bg-[#0B0F17] px-2 py-1 text-[11px] font-medium text-slate-200 hover:border-cyan-400"
                >
                  <Maximize2 className="h-3 w-3" />
                  Full Chart
                </button>
              </>
            )}
          </div>
        </div>
        {splitTriggerMeta && (
          <div
            data-testid="split-chart-trigger-date"
            className="mb-2 flex flex-wrap items-center justify-between gap-1.5 rounded border border-[#1E2430] bg-[#0B0F17] px-2.5 py-1 text-[11px]"
          >
            <span className="inline-flex items-center gap-1.5 text-slate-300">
              <Calendar className="h-3 w-3 text-cyan-400" aria-hidden="true" />
              Trigger Date:{" "}
              <strong className="tabular-mono text-white">
                {splitTriggerMeta.dateLabel} ({splitTriggerMeta.timeLabel})
              </strong>
            </span>
            <span className="tabular-mono font-medium text-emerald-300">
              {splitTriggerMeta.nextSessionLabel}
            </span>
          </div>
        )}
        {showConfluenceCard && selectedRow && (
          <div
            ref={confluenceCardRef}
            data-testid="confluence-breakdown-card"
            className="mb-2 rounded-lg border border-purple-500/35 bg-[#0B0F17] p-2.5 text-[11px]"
          >
            <div className="mb-1.5 flex flex-wrap items-center justify-between gap-1.5">
              <span className="font-semibold text-purple-100">
                {selectedRow.symbol} • {activeConfluenceMatches.length}× {selectedRow.direction}{" "}
                Confluence
              </span>
              <span
                className={`rounded border px-1.5 py-0.5 text-[9px] font-bold ${
                  tier1ConfluenceCount > 0
                    ? "border-emerald-500/50 bg-emerald-500/15 text-emerald-200"
                    : "border-amber-500/50 bg-amber-500/15 text-amber-200"
                }`}
              >
                {tier1ConfluenceCount > 0
                  ? `${tier1ConfluenceCount} Tier-S/A`
                  : "Secondary Only"}
              </span>
            </div>
            {activeConfluenceMatches.length >= 2 && (
              <div className="space-y-1">
                {activeConfluenceMatches.map((m) => {
                  const isActiveMatch =
                    m.strategy_key === selectedRow.strategy_key &&
                    m.direction === selectedRow.direction;
                  const matchKey = `${selectedRow.symbol}|${m.strategy_key}|${m.direction}`;
                  return (
                    <button
                      key={matchKey}
                      type="button"
                      data-testid={`confluence-row-${m.strategy_key}`}
                      onClick={() => {
                        setSelectedRowKey(matchKey);
                        setScreenerSelectedSymbol(selectedRow.symbol);
                        setTicketDirectionOverride(null);
                      }}
                      className={`flex w-full flex-col gap-1 rounded border px-2 py-1.5 text-left transition ${
                        isActiveMatch
                          ? "border-cyan-400/60 bg-cyan-500/10 ring-1 ring-cyan-400/30"
                          : "border-[#1E2430] bg-[#111827]/70 hover:border-purple-400/50"
                      }`}
                    >
                      <div className="flex flex-wrap items-center justify-between gap-1">
                        <span className="flex flex-wrap items-center gap-1.5 font-medium text-slate-100">
                          <span>{m.strategy_label}</span>
                          {m.audit_tier && (
                            <span
                              className={`rounded border px-1 py-0.5 text-[9px] font-bold ${auditTierBadgeClass(m.audit_tier)}`}
                            >
                              {m.audit_tier.replace("_", " ")}
                            </span>
                          )}
                          <span className="tabular-mono rounded border border-slate-600/50 bg-slate-800/70 px-1 py-0.5 text-[9px] text-cyan-200">
                            {m.exec_tf} • {m.timeframe_stack.replace(/\s*→\s*/g, "→")}
                          </span>
                        </span>
                        <span
                          className={`rounded border px-1 py-0.5 text-[9px] font-bold ${verdictBadgeClass(m.suitability_verdict)}`}
                        >
                          {m.suitability_verdict}
                        </span>
                      </div>
                      <div className="tabular-mono flex flex-wrap items-center gap-x-2.5 gap-y-0.5 text-[10px] text-slate-300">
                        <span>
                          E:{" "}
                          <strong className="text-white">
                            {m.entry_price !== null ? `₹${formatNum(m.entry_price)}` : "—"}
                          </strong>
                        </span>
                        <span>
                          SL:{" "}
                          <strong className="text-rose-300">
                            {m.stop_loss !== null ? `₹${formatNum(m.stop_loss)}` : "—"}
                          </strong>
                        </span>
                        <span>
                          TP1:{" "}
                          <strong className="text-emerald-300">
                            {m.tp1_price !== null ? `₹${formatNum(m.tp1_price)}` : "—"}
                          </strong>
                        </span>
                        <span>
                          R:R:{" "}
                          <strong className="text-cyan-300">
                            {m.rr_ratio != null ? `${m.rr_ratio.toFixed(2)}R` : "—"}
                          </strong>
                        </span>
                      </div>
                    </button>
                  );
                })}
              </div>
            )}
            {activeOpposingMatches.length > 0 && (
              <div
                data-testid="opposing-confluence-warning"
                className="mt-1.5 rounded border border-amber-500/40 bg-amber-950/35 px-2 py-1 text-[10px] text-amber-200"
              >
                Opposing signal:{" "}
                {activeOpposingMatches
                  .map((op) => `${op.strategy_label} (${op.direction} [${op.exec_tf}])`)
                  .join(", ")}
              </div>
            )}
          </div>
        )}
        <LightweightChartPanel
          candles={miniCandles}
          multiPane={false}
          height={250}
          isLoading={miniLoading}
          fxConfig={chartFx}
          onUpdateFx={updateChartFx}
          levels={{
            direction: selectedRow?.direction ?? "LONG",
            entryPrice: selectedRow?.entry_price ?? null,
            stopLoss: selectedRow?.stop_loss ?? null,
            lot1Target: selectedRow?.lot1_target ?? null,
          }}
        />
      </div>

      <PaperTradeTicket
        api={api}
        symbol={selectedRow?.symbol ?? DEFAULT_SCAN_SYMBOLS[segment][0]}
        segment={selectedRow?.segment ?? segment}
        strategyKey={selectedRow?.strategy_key ?? strategyKey}
        styleProfile={
          selectedRow?.style_profile === "trend_invest" ||
          selectedRow?.style_profile === "positional" ||
          selectedRow?.style_profile === "swing_core" ||
          selectedRow?.style_profile === "day_trading" ||
          selectedRow?.style_profile === "scalping"
            ? selectedRow.style_profile
            : styleProfile
        }
        direction={ticketDirectionOverride ?? selectedRow?.direction ?? "LONG"}
        entryPrice={selectedRow?.entry_price ?? null}
        stopLoss={selectedRow?.stop_loss ?? null}
        lot1Target={selectedRow?.lot1_target ?? null}
        lotSize={selectedRow?.lot_size ?? null}
        nextLotSize={selectedRow?.next_lot_size ?? null}
        barState={selectedRow?.bar_state ?? "CONFIRMED"}
        isFeedStale={isFeedStale}
        circuitState={circuitState}
        runnerTrailMode={
          selectedRow?.runner_trail_mode === "daily_swing_low" ||
          (strategyKey === "master_mtf_custom" && customRunnerTrailMode === "daily_swing_low")
            ? "daily_swing_low"
            : "atr_pivot"
        }
        slMode={
          selectedRow?.sl_mode === "daily_swing_low" ||
          selectedRow?.sl_mode === "swing_low" ||
          selectedRow?.sl_mode === "atr"
            ? selectedRow.sl_mode
            : strategyKey === "master_mtf_custom"
              ? customSlMode
              : "atr"
        }
        rsiDivDaily={selectedRow?.rsi_div_daily ?? "NONE"}
        rsiDivHourly={selectedRow?.rsi_div_hourly ?? "NONE"}
        divergencePriority={selectedRow?.divergence_priority ?? 0}
        drawerRef={ticketDrawerRef}
        onDirectionChange={setTicketDirectionOverride}
        onTradeStaged={() => void refreshActivePaperTrades()}
      />
    </aside>
  );

  return (
    <div data-testid="screen-screener">
      {screenerSplitOpen ? (
        <Group orientation="horizontal" className="min-h-[680px]">
          <Panel defaultSize="69%" minSize="40%" className="pr-2">
            {screenerTablePane}
          </Panel>
          <Separator className="w-1.5 rounded bg-[#1E2430] transition-colors hover:bg-cyan-500/60" />
          <Panel defaultSize="31%" minSize="24%" className="pl-2">
            {splitChartPane}
          </Panel>
        </Group>
      ) : (
        <div className="space-y-4">{screenerTablePane}</div>
      )}
    </div>
  );
}
