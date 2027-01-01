import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  ArrowLeft,
  Calendar,
  Camera,
  CheckCircle2,
  ChevronLeft,
  ChevronRight,
  Clock,
  HelpCircle,
  LayoutGrid,
  Pause,
  Play,
  Rewind,
  SlidersHorizontal,
  XCircle,
} from "lucide-react";

import type { QuantPulseApiClient } from "../api/client";
import { ApiError } from "../api/client";
import {
  formatInr,
  formatIstDateTime,
  formatNum,
  formatTriggerDateMeta,
  getStyleMeta,
} from "../constants/styles";
import { useQuantStore } from "../store/useQuantStore";
import type {
  ChartCandlePoint,
  ChartDrawingRecord,
  ChartInterval,
  ChartLayoutPreset,
  ChartLayoutState,
  ChartSeriesResponse,
  ChartSyncSettings,
  CircuitState,
  Direction,
  DrawingToolId,
  Exchange,
  LiveTickItem,
  PaperTradeRow,
  ScreenerSignalRow,
  Segment,
  StyleProfile,
} from "../types/api";
import { ChartDrawingRail } from "./ChartDrawingRail";
import { ChartPaneBox } from "./ChartPaneBox";
import { PaperTradeTicket } from "./PaperTradeTicket";
import {
  INDICATOR_READY_SETS,
  LAYOUT_PRESETS,
  commitDrawingState,
  createDrawingHistory,
  defaultPanesForPreset,
  drawingStorageKey,
  loadPersistedDrawings,
  loadPersistedLayout,
  redoDrawingHistory,
  savePersistedDrawings,
  savePersistedLayout,
  undoDrawingHistory,
  type DrawingHistoryState,
} from "./chartDrawingsModel";

const REPLAY_SPEEDS: readonly number[] = [1, 3, 5, 10];

interface ChartInspectorProps {
  api: QuantPulseApiClient;
  symbol: string;
  exchange: Exchange;
  segment: Segment;
  styleProfile: StyleProfile;
  selectedSignal: ScreenerSignalRow | null;
  isFeedStale: boolean;
  circuitState: CircuitState | null;
  totalCapital?: number | null;
  latestTick?: LiveTickItem;
  preservedCount?: number;
  onBackToScreener: () => void;
  onSymbolChange: (nextSymbol: string) => void;
  onStepSymbol?: (delta: -1 | 1) => void;
}

function ParamStatusPill({ ok, label }: { ok: boolean | null; label: string }) {
  if (ok === true) {
    return (
      <span className="inline-flex items-center gap-1 rounded bg-[#10B981]/20 px-2 py-0.5 text-[10px] font-bold text-[#10B981]">
        <CheckCircle2 className="h-3 w-3" aria-hidden="true" />
        {label}
      </span>
    );
  }
  if (ok === null) {
    return (
      <span className="inline-flex items-center gap-1 rounded bg-[#F59E0B]/20 px-2 py-0.5 text-[10px] font-bold text-[#F59E0B]">
        <Clock className="h-3 w-3" aria-hidden="true" />
        {label}
      </span>
    );
  }
  return (
    <span className="inline-flex items-center gap-1 rounded bg-[#EF4444]/15 px-2 py-0.5 text-[10px] font-bold text-[#EF4444]">
      <XCircle className="h-3 w-3" aria-hidden="true" />
      {label}
    </span>
  );
}

const INTRADAY_INTERVALS = new Set<ChartInterval>(["15m", "1H"]);

function toIstIsoDate(candle: ChartCandlePoint): string {
  if (candle.trigger_date_ist && /^\d{4}-\d{2}-\d{2}$/.test(candle.trigger_date_ist)) {
    return candle.trigger_date_ist;
  }
  const d = new Date(candle.time * 1000);
  const istMs = d.getTime() + 5.5 * 3600 * 1000;
  return new Date(istMs).toISOString().slice(0, 10);
}

function toReplayCutoffKey(candle: ChartCandlePoint, interval: ChartInterval): string {
  if (!INTRADAY_INTERVALS.has(interval)) {
    return toIstIsoDate(candle);
  }
  const baseMs = candle.bar_close_time_utc
    ? Date.parse(candle.bar_close_time_utc)
    : candle.time * 1000;
  if (!Number.isFinite(baseMs)) {
    return toIstIsoDate(candle);
  }
  const istIso = new Date(baseMs + 5.5 * 3600 * 1000).toISOString().slice(0, 19);
  return `${istIso}+05:30`;
}

function parseReplayKeyMs(raw: string): number {
  const s = raw.trim();
  if (/^\d{4}-\d{2}-\d{2}$/.test(s)) {
    return Date.parse(`${s}T15:30:00+05:30`);
  }
  const ms = Date.parse(s);
  return Number.isFinite(ms) ? ms : NaN;
}

function formatReplayPillTs(raw: string): string {
  const s = raw.trim();
  if (s.length >= 16 && s[10] === "T") {
    return `${s.slice(0, 10)} ${s.slice(11, 16)}`;
  }
  return s.slice(0, 10);
}

function replaySeriesKey(
  exchange: Exchange,
  segment: Segment,
  symbol: string,
  interval: ChartInterval,
): string {
  return `${exchange}:${segment}:${symbol.trim().toUpperCase()}:${interval}`;
}

export function ChartInspector({
  api,
  symbol,
  exchange,
  segment,
  styleProfile,
  selectedSignal,
  isFeedStale,
  circuitState,
  totalCapital = null,
  latestTick,
  preservedCount = 0,
  onBackToScreener,
  onSymbolChange,
  onStepSymbol,
}: ChartInspectorProps) {
  const { chartFx, updateChartFx, fxDrawerOpen, setFxDrawerOpen, strategyKey } = useQuantStore();
  const styleMeta = getStyleMeta(styleProfile);

  // Multi-chart layout & granular sync state (persisted under qp_chart_layout_v1)
  const [layout, setLayout] = useState<ChartLayoutState>(() =>
    loadPersistedLayout(symbol, styleMeta.execTf),
  );
  const [layoutMenuOpen, setLayoutMenuOpen] = useState(false);
  const [shortcutsOpen, setShortcutsOpen] = useState(false);
  const [pane2Indicator, setPane2Indicator] = useState<"obv" | "adx14">("obv");
  const [symbolInput, setSymbolInput] = useState(symbol);
  const [showTicketDrawer, setShowTicketDrawer] = useState(true);
  const [directionOverride, setDirectionOverride] = useState<Direction | null>(null);
  const [isSyncingCandles, setIsSyncingCandles] = useState(false);
  const [refreshSeq, setRefreshSeq] = useState(0);
  const [toastMsg, setToastMsg] = useState<string | null>(null);
  const [activePaperTrade, setActivePaperTrade] = useState<PaperTradeRow | null>(null);
  const [activeChartData, setActiveChartData] = useState<ChartSeriesResponse | null>(null);
  const paperReqIdRef = useRef(0);
  const screenshotGettersRef = useRef<Map<string, () => HTMLCanvasElement | null>>(new Map());

  // Sync coupling state (loop-proof via source-pane tag)
  const [crosshairBus, setCrosshairBus] = useState<{
    sourcePaneId: string;
    timeSec: number | null;
  } | null>(null);
  const [rangeBus, setRangeBus] = useState<{
    sourcePaneId: string;
    from: number;
    to: number;
    seq: number;
  } | null>(null);
  const rangeSeqRef = useRef(0);

  // Global persistent MTF Bar Replay state
  const [replayCutMode, setReplayCutMode] = useState(false);
  const [replayCutoffTs, setReplayCutoffTs] = useState<string | null>(null);
  const [replayPlaying, setReplayPlaying] = useState(false);
  const [replaySpeed, setReplaySpeed] = useState<number>(1);
  const replayDatesBySeriesRef = useRef<Map<string, string[]>>(new Map());
  const fullSpineLoadedKeysRef = useRef<Set<string>>(new Set());
  const symbolInputRef = useRef<HTMLInputElement | null>(null);
  const [resolvedCapital, setResolvedCapital] = useState<number | null>(totalCapital);

  // Cross-TF Drawing Rail state keyed by (exchange, segment, symbol)
  const [activeTool, setActiveTool] = useState<DrawingToolId>("cursor");
  const [magnetEnabled, setMagnetEnabled] = useState(true);
  const [drawingsVisible, setDrawingsVisible] = useState(true);
  const [selectedDrawingId, setSelectedDrawingId] = useState<string | null>(null);
  const [drawingHistories, setDrawingHistories] = useState<Record<string, DrawingHistoryState>>({});

  const activePane =
    layout.panes.find((p) => p.id === layout.activePaneId) ?? layout.panes[0];
  const activeSymbol = activePane.symbol;
  const activeKey = drawingStorageKey(exchange, segment, activeSymbol);
  const activeHistory = useMemo(
    () =>
      drawingHistories[activeKey] ??
      createDrawingHistory(loadPersistedDrawings(exchange, segment, activeSymbol)),
    [drawingHistories, activeKey, exchange, segment, activeSymbol],
  );

  const showToast = useCallback((msg: string, ms = 2200) => {
    setToastMsg(msg);
    setTimeout(() => {
      setToastMsg((cur) => (cur === msg ? null : cur));
    }, ms);
  }, []);

  // Persist layout state
  useEffect(() => {
    savePersistedLayout(layout);
  }, [layout]);

  // Keep active pane synced when parent navigates from Screener to a new symbol
  useEffect(() => {
    setSymbolInput(symbol);
    setLayout((prev) => {
      const clean = symbol.trim().toUpperCase();
      if (!clean) return prev;
      const syncSym = prev.sync.master && prev.sync.symbol;
      const updated = prev.panes.map((p) =>
        syncSym || p.id === prev.activePaneId ? { ...p, symbol: clean } : p,
      );
      return { ...prev, panes: updated };
    });
  }, [symbol]);

  const refreshActivePaperTrades = useCallback(() => {
    const reqId = ++paperReqIdRef.current;
    return api
      .fetchPaperTrades(200)
      .then((res) => {
        if (reqId !== paperReqIdRef.current) return;
        const match = res.trades.find(
          (t) =>
            t.symbol.toUpperCase() === activeSymbol.toUpperCase() &&
            (t.status === "PENDING" || t.status === "OPEN" || t.status === "PARTIAL"),
        );
        setActivePaperTrade(match ?? null);
      })
      .catch(() => {
        if (reqId !== paperReqIdRef.current) return;
        setActivePaperTrade(null);
      });
  }, [api, activeSymbol]);

  useEffect(() => {
    void refreshActivePaperTrades();
    return () => {
      paperReqIdRef.current += 1;
    };
  }, [refreshActivePaperTrades]);

  const applyDrawingMutation = useCallback(
    (sym: string, mutate: (hist: DrawingHistoryState) => DrawingHistoryState) => {
      const key = drawingStorageKey(exchange, segment, sym);
      setDrawingHistories((prev) => {
        const current =
          prev[key] ?? createDrawingHistory(loadPersistedDrawings(exchange, segment, sym));
        const next = mutate(current);
        savePersistedDrawings(exchange, segment, sym, next.present);
        return { ...prev, [key]: next };
      });
    },
    [exchange, segment],
  );

  const handleCommitDrawing = useCallback(
    (sym: string, rec: ChartDrawingRecord) => {
      applyDrawingMutation(sym, (h) => commitDrawingState(h, [...h.present, rec]));
    },
    [applyDrawingMutation],
  );

  const handleUpdateDrawing = useCallback(
    (sym: string, rec: ChartDrawingRecord) => {
      applyDrawingMutation(sym, (h) =>
        commitDrawingState(
          h,
          h.present.map((d) => (d.id === rec.id ? rec : d)),
        ),
      );
    },
    [applyDrawingMutation],
  );

  const handleUndo = useCallback(() => {
    applyDrawingMutation(activeSymbol, (h) => undoDrawingHistory(h));
  }, [applyDrawingMutation, activeSymbol]);

  const handleRedo = useCallback(() => {
    applyDrawingMutation(activeSymbol, (h) => redoDrawingHistory(h));
  }, [applyDrawingMutation, activeSymbol]);

  const handleDeleteSelected = useCallback(() => {
    if (!selectedDrawingId) return;
    applyDrawingMutation(activeSymbol, (h) =>
      commitDrawingState(
        h,
        h.present.filter((d) => d.id !== selectedDrawingId),
      ),
    );
    setSelectedDrawingId(null);
  }, [applyDrawingMutation, activeSymbol, selectedDrawingId]);

  const handleClearDrawings = useCallback(
    (sym: string) => {
      applyDrawingMutation(sym, (h) => commitDrawingState(h, []));
      setSelectedDrawingId(null);
    },
    [applyDrawingMutation],
  );

  useEffect(() => {
    if (typeof totalCapital === "number" && totalCapital > 0) {
      setResolvedCapital(totalCapital);
      return;
    }
    let cancelled = false;
    api
      .fetchRiskState({
        strategyKey: selectedSignal?.strategy_key ?? strategyKey,
        styleProfile,
      })
      .then((res) => {
        if (
          !cancelled &&
          typeof res.state?.total_capital === "number" &&
          res.state.total_capital > 0
        ) {
          setResolvedCapital(res.state.total_capital);
        }
      })
      .catch(() => {
        // Keep existing or fallback capital when risk endpoint is unavailable
      });
    return () => {
      cancelled = true;
    };
  }, [api, totalCapital, selectedSignal?.strategy_key, strategyKey, styleProfile]);

  // Replay spine fetcher: guarantees stepping works immediately after 1D->1W or 1->3V switches
  useEffect(() => {
    if (!replayCutoffTs) return;
    const key = replaySeriesKey(exchange, segment, activePane.symbol, activePane.interval);
    if (fullSpineLoadedKeysRef.current.has(key)) return;
    const controller = new AbortController();
    api
      .fetchChartSeries(
        {
          exchange,
          segment,
          interval: activePane.interval,
          symbol: activePane.symbol,
          limit: 1000,
        },
        controller.signal,
      )
      .then((res) => {
        if (controller.signal.aborted || res.candles.length === 0) return;
        const timeline = Array.from(
          new Set(res.candles.map((c) => toReplayCutoffKey(c, activePane.interval))),
        ).sort((a, b) => parseReplayKeyMs(a) - parseReplayKeyMs(b));
        replayDatesBySeriesRef.current.set(key, timeline);
        fullSpineLoadedKeysRef.current.add(key);
      })
      .catch(() => {
        // Ignore abort / transient spine errors; loaded pane candles still provide fallback dates
      });
    return () => {
      controller.abort();
    };
  }, [api, exchange, segment, activePane.symbol, activePane.interval, replayCutoffTs]);

  // Replay stepping helpers (keyed by exchange/segment/symbol/interval)
  const stepReplay = useCallback(
    (delta: -1 | 1) => {
      const key = replaySeriesKey(exchange, segment, activePane.symbol, activePane.interval);
      const dates = replayDatesBySeriesRef.current.get(key) ?? [];
      if (dates.length === 0) return;
      const curMs = replayCutoffTs
        ? parseReplayKeyMs(replayCutoffTs)
        : parseReplayKeyMs(dates[dates.length - 1]);
      let exactIdx = -1;
      let nextGreaterIdx = -1;
      let lastPriorIdx = -1;
      for (let i = 0; i < dates.length; i += 1) {
        const ms = parseReplayKeyMs(dates[i]);
        if (Math.abs(ms - curMs) < 1000) {
          exactIdx = i;
          break;
        }
        if (ms < curMs) lastPriorIdx = i;
        if (nextGreaterIdx === -1 && ms > curMs) nextGreaterIdx = i;
      }
      let nextIdx: number;
      if (exactIdx >= 0) {
        nextIdx = Math.max(0, Math.min(dates.length - 1, exactIdx + delta));
      } else if (delta > 0) {
        nextIdx = nextGreaterIdx >= 0 ? nextGreaterIdx : dates.length - 1;
      } else {
        nextIdx = lastPriorIdx >= 0 ? lastPriorIdx : 0;
      }
      const nextCutoff = dates[nextIdx];
      setReplayCutoffTs(nextCutoff);
      if (nextIdx >= dates.length - 1 && delta > 0) {
        setReplayPlaying(false);
      }
    },
    [exchange, segment, activePane.symbol, activePane.interval, replayCutoffTs],
  );

  // Replay autoplay timer
  useEffect(() => {
    if (!replayPlaying || !replayCutoffTs) return;
    const ms = Math.max(120, Math.round(900 / replaySpeed));
    const timer = window.setInterval(() => stepReplay(1), ms);
    return () => window.clearInterval(timer);
  }, [replayPlaying, replayCutoffTs, replaySpeed, stepReplay]);

  // Global keyboard shortcuts (Replay, Drawings, Back)
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const target = e.target as HTMLElement | null;
      const tag = target?.tagName?.toLowerCase();
      if (tag === "input" || tag === "textarea" || tag === "select") return;

      if (e.key === "/" && !e.ctrlKey && !e.metaKey && !e.altKey) {
        e.preventDefault();
        symbolInputRef.current?.focus();
        symbolInputRef.current?.select();
        return;
      }

      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "z" && !e.shiftKey) {
        e.preventDefault();
        handleUndo();
        return;
      }
      if (
        (e.ctrlKey || e.metaKey) &&
        (e.key.toLowerCase() === "y" || (e.shiftKey && e.key.toLowerCase() === "z"))
      ) {
        e.preventDefault();
        handleRedo();
        return;
      }
      if ((e.key === "Delete" || e.key === "Backspace") && selectedDrawingId) {
        e.preventDefault();
        handleDeleteSelected();
        return;
      }
      if (replayCutoffTs) {
        if (e.key === " ") {
          e.preventDefault();
          setReplayPlaying((p) => !p);
          return;
        }
        if (e.key === "ArrowRight") {
          e.preventDefault();
          stepReplay(1);
          return;
        }
        if (e.key === "ArrowLeft") {
          e.preventDefault();
          stepReplay(-1);
          return;
        }
      }
      if (e.key === "Escape") {
        if (replayCutMode) {
          e.preventDefault();
          setReplayCutMode(false);
        } else if (activeTool !== "cursor") {
          e.preventDefault();
          setActiveTool("cursor");
        } else if (shortcutsOpen) {
          setShortcutsOpen(false);
        } else if (layoutMenuOpen) {
          setLayoutMenuOpen(false);
        } else if (replayCutoffTs) {
          e.preventDefault();
          setReplayPlaying(false);
          setReplayCutoffTs(null);
        } else if (!fxDrawerOpen) {
          e.preventDefault();
          onBackToScreener();
        }
        return;
      }
      if (e.key === "ArrowDown" && onStepSymbol && preservedCount > 1) {
        e.preventDefault();
        onStepSymbol(1);
      } else if (e.key === "ArrowUp" && onStepSymbol && preservedCount > 1) {
        e.preventDefault();
        onStepSymbol(-1);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [
    activeTool,
    fxDrawerOpen,
    handleDeleteSelected,
    handleRedo,
    handleUndo,
    layoutMenuOpen,
    onBackToScreener,
    onStepSymbol,
    preservedCount,
    replayCutMode,
    replayCutoffTs,
    selectedDrawingId,
    shortcutsOpen,
    stepReplay,
  ]);

  const setPresetLayout = (preset: ChartLayoutPreset) => {
    const panes = defaultPanesForPreset(preset, activeSymbol, activePane.interval);
    setLayout((prev) => ({
      ...prev,
      preset,
      panes,
      activePaneId: panes[0].id,
      sync: preset === "3V" ? { ...prev.sync, symbol: true } : prev.sync,
    }));
    setLayoutMenuOpen(false);
  };

  const toggleSyncFlag = (key: keyof ChartSyncSettings) => {
    setLayout((prev) => ({
      ...prev,
      sync: { ...prev.sync, [key]: !prev.sync[key] },
    }));
  };

  const handlePaneSymbolChange = (paneId: string, nextSym: string) => {
    const clean = nextSym.trim().toUpperCase();
    if (!clean) return;
    const syncSym = layout.sync.master && layout.sync.symbol;
    setLayout((prev) => ({
      ...prev,
      panes: prev.panes.map((p) => (syncSym || p.id === paneId ? { ...p, symbol: clean } : p)),
    }));
    if (paneId === activePane.id) {
      setSymbolInput(clean);
      onSymbolChange(clean);
    }
  };

  const handlePaneIntervalChange = (paneId: string, nextTf: ChartInterval) => {
    setLayout((prev) => ({
      ...prev,
      panes: prev.panes.map((p) => (p.id === paneId ? { ...p, interval: nextTf } : p)),
    }));
  };

  const handleExportPng = () => {
    try {
      const canvases = layout.panes
        .map((p) => screenshotGettersRef.current.get(p.id)?.() ?? null)
        .filter((c): c is HTMLCanvasElement => c !== null);
      if (canvases.length === 0) {
        showToast("No chart canvas ready");
        return;
      }
      let outCanvas: HTMLCanvasElement;
      if (canvases.length === 1) {
        outCanvas = canvases[0];
      } else {
        const cols = layout.preset === "3V" ? 3 : 2;
        const rows = Math.ceil(canvases.length / cols);
        const w = Math.max(...canvases.map((c) => c.width));
        const h = Math.max(...canvases.map((c) => c.height));
        outCanvas = document.createElement("canvas");
        outCanvas.width = w * cols;
        outCanvas.height = h * rows;
        const ctx = outCanvas.getContext("2d");
        if (ctx) {
          ctx.fillStyle = "#0B0F17";
          ctx.fillRect(0, 0, outCanvas.width, outCanvas.height);
          canvases.forEach((c, idx) => {
            const cx = (idx % cols) * w;
            const cy = Math.floor(idx / cols) * h;
            ctx.drawImage(c, cx, cy, w, h);
          });
        }
      }
      const link = document.createElement("a");
      link.download = `${activeSymbol}_${activePane.interval}.png`;
      link.href = outCanvas.toDataURL("image/png");
      link.click();
      showToast("Chart PNG saved");
    } catch {
      showToast("PNG export failed");
    }
  };

  const handlePreviewRrSize = useCallback(
    async (entry: number, stop: number, direction: "LONG" | "SHORT"): Promise<string | null> => {
      try {
        let lotSize = 1;
        if (segment === "FNO") {
          try {
            const lotInfo = await api.fetchFnoLotSize(activeSymbol, segment);
            if (lotInfo.lot_size && lotInfo.lot_size > 0) {
              lotSize = lotInfo.lot_size;
            }
          } catch {
            lotSize = 1;
          }
        }
        const effectiveCapital =
          typeof resolvedCapital === "number" && resolvedCapital > 0
            ? resolvedCapital
            : typeof totalCapital === "number" && totalCapital > 0
              ? totalCapital
              : 500000;
        const res = await api.previewPositionSize({
          strategy_key: selectedSignal?.strategy_key ?? "master_mtf_custom",
          symbol: activeSymbol,
          segment,
          style_profile: styleProfile,
          direction,
          entry_price: entry,
          stop_loss: stop,
          lot_size: lotSize,
          total_capital: effectiveCapital,
        });
        return `${res.total_qty} qty • Cap ${formatInr(res.notional_value)}`;
      } catch (err) {
        return err instanceof ApiError ? err.detail : "Size preview unavailable";
      }
    },
    [api, activeSymbol, segment, selectedSignal?.strategy_key, styleProfile, resolvedCapital, totalCapital],
  );

  const isMultiPane = layout.panes.length > 1;
  const syncMaster = layout.sync.master;
  const syncCrosshair = syncMaster && layout.sync.crosshair;
  const syncDateRange = syncMaster && layout.sync.dateRange;
  const syncReplay = syncMaster && layout.sync.replay;

  const candles = activeChartData?.candles ?? [];
  const lastCandle = candles.length > 0 ? candles[candles.length - 1] : null;
  const latestClosedCandle = [...candles].reverse().find((c) => c.is_closed) ?? lastCandle;
  const obvPendingClose = activeChartData?.obv_state === "PENDING_CLOSE";
  const adxVal = selectedSignal?.adx_14 ?? lastCandle?.adx14 ?? null;
  const rsiVal = selectedSignal?.rsi_5 ?? lastCandle?.rsi5 ?? null;
  const atrVal = selectedSignal?.atr_value ?? lastCandle?.atr_val ?? null;
  const effectiveDirection: Direction = directionOverride ?? selectedSignal?.direction ?? "LONG";
  const adxOk = adxVal !== null ? adxVal >= 20 : null;
  const rsiOk =
    rsiVal !== null
      ? effectiveDirection === "SHORT"
        ? rsiVal >= 60
        : rsiVal <= 40
      : null;
  const obvOk = obvPendingClose ? null : selectedSignal?.obv_status?.startsWith("PASS") ?? true;
  const chartTriggerMeta =
    selectedSignal || latestClosedCandle
      ? formatTriggerDateMeta({
          barCloseUtc:
            selectedSignal?.bar_close_time_utc ??
            latestClosedCandle?.bar_close_time_utc ??
            null,
          triggerDateIst:
            selectedSignal?.trigger_date_ist ?? activeChartData?.latest_trigger_date_ist ?? null,
          triggerTimeIst:
            selectedSignal?.trigger_time_ist ?? activeChartData?.latest_trigger_time_ist ?? null,
          entryWindowLabel:
            selectedSignal?.entry_window_label ?? activeChartData?.entry_window_label ?? null,
          epochSec: latestClosedCandle?.time ?? null,
        })
      : null;

  const renderPane = (pane: ChartLayoutState["panes"][number], paneHeight: number, compact: boolean) => {
    const pKey = drawingStorageKey(exchange, segment, pane.symbol);
    const pHist =
      drawingHistories[pKey] ??
      createDrawingHistory(loadPersistedDrawings(exchange, segment, pane.symbol));
    const paneAsOf =
      replayCutoffTs && (syncReplay || pane.id === activePane.id) ? replayCutoffTs : null;
    const levels =
      pane.symbol === symbol && selectedSignal
        ? {
            entryPrice: selectedSignal.entry_price,
            stopLoss: selectedSignal.stop_loss,
            lot1Target: selectedSignal.lot1_target,
            direction: selectedSignal.direction,
          }
        : activePaperTrade && activePaperTrade.symbol.toUpperCase() === pane.symbol.toUpperCase()
          ? {
              entryPrice: activePaperTrade.entry_price,
              stopLoss: activePaperTrade.current_sl ?? activePaperTrade.initial_sl,
              direction: activePaperTrade.direction,
            }
          : undefined;

    return (
      <ChartPaneBox
        key={pane.id}
        pane={pane}
        isActive={pane.id === activePane.id}
        compact={compact}
        height={paneHeight}
        api={api}
        exchange={exchange}
        segment={segment}
        fxConfig={chartFx}
        pane2Indicator={pane2Indicator}
        levels={levels}
        refreshSeq={refreshSeq}
        asOf={paneAsOf}
        replayActive={Boolean(paneAsOf)}
        replayCutMode={replayCutMode}
        drawings={pHist.present}
        drawingsVisible={drawingsVisible}
        activeTool={activeTool}
        magnetEnabled={magnetEnabled}
        selectedDrawingId={selectedDrawingId}
        syncedCrosshairTime={
          syncCrosshair && crosshairBus && crosshairBus.sourcePaneId !== pane.id
            ? crosshairBus.timeSec
            : null
        }
        syncedVisibleRange={
          syncDateRange && rangeBus && rangeBus.sourcePaneId !== pane.id
            ? { from: rangeBus.from, to: rangeBus.to, seq: rangeBus.seq }
            : null
        }
        onActivate={() =>
          setLayout((prev) =>
            prev.activePaneId === pane.id ? prev : { ...prev, activePaneId: pane.id },
          )
        }
        onChangeSymbol={(s) => handlePaneSymbolChange(pane.id, s)}
        onChangeInterval={(tf) => handlePaneIntervalChange(pane.id, tf)}
        onUpdateFx={updateChartFx}
        onSelectDrawing={setSelectedDrawingId}
        onCommitDrawing={(rec) => handleCommitDrawing(pane.symbol, rec)}
        onUpdateDrawing={(rec) => handleUpdateDrawing(pane.symbol, rec)}
        onToggleDrawingsVisible={() => setDrawingsVisible((v) => !v)}
        onClearDrawings={() => handleClearDrawings(pane.symbol)}
        onToolAutoReset={() => setActiveTool("cursor")}
        onPreviewRrSize={handlePreviewRrSize}
        onSelectReplayCut={(candle) => {
          const cutoffKey = toReplayCutoffKey(candle, pane.interval);
          setReplayCutoffTs(cutoffKey);
          setReplayCutMode(false);
          setReplayPlaying(false);
          showToast(`Replay set to ${formatReplayPillTs(cutoffKey)}`);
        }}
        onLocalCrosshairTime={(ts) => {
          if (!syncCrosshair) return;
          setCrosshairBus({ sourcePaneId: pane.id, timeSec: ts });
        }}
        onLocalVisibleRange={(from, to) => {
          if (!syncDateRange) return;
          rangeSeqRef.current += 1;
          setRangeBus({ sourcePaneId: pane.id, from, to, seq: rangeSeqRef.current });
        }}
        onDataLoaded={(res, wasReplayFetch) => {
          if (pane.id === activePane.id) {
            setActiveChartData(res);
          }
          if (res.candles.length > 0) {
            const key = replaySeriesKey(exchange, segment, pane.symbol, pane.interval);
            const timeline = Array.from(
              new Set(res.candles.map((c) => toReplayCutoffKey(c, pane.interval))),
            ).sort((a, b) => parseReplayKeyMs(a) - parseReplayKeyMs(b));
            if (!wasReplayFetch) {
              replayDatesBySeriesRef.current.set(key, timeline);
              fullSpineLoadedKeysRef.current.add(key);
            } else if (!replayDatesBySeriesRef.current.has(key)) {
              replayDatesBySeriesRef.current.set(key, timeline);
            }
          }
        }}
        onRegisterScreenshot={(getter) => {
          if (getter) {
            screenshotGettersRef.current.set(pane.id, getter);
          } else {
            screenshotGettersRef.current.delete(pane.id);
          }
        }}
      />
    );
  };

  return (
    <div className="relative space-y-2.5" data-testid="screen-chart-inspector">
      {/* Compact 42px Top Chart Toolbar */}
      <div className="bento-card flex min-h-[42px] flex-wrap items-center justify-between gap-2 px-2.5 py-1.5">
        <div className="flex flex-wrap items-center gap-1.5">
          <button
            type="button"
            data-testid="back-to-screener-btn"
            onClick={onBackToScreener}
            className="inline-flex items-center gap-1 rounded border border-[#1F2937] bg-[#0B0F17] px-2 py-1 text-[11px] font-medium text-slate-200 hover:border-cyan-500/40"
          >
            <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
            {preservedCount > 0 ? `Screener (${preservedCount} picks preserved)` : "Screener"}
          </button>

          {onStepSymbol && preservedCount > 1 && (
            <div className="inline-flex items-center rounded border border-[#1F2937] bg-[#0B0F17]">
              <button
                type="button"
                aria-label="Previous signal symbol"
                onClick={() => onStepSymbol(-1)}
                className="px-1 py-1 text-slate-300 hover:text-cyan-300"
              >
                <ChevronLeft className="h-3.5 w-3.5" />
              </button>
              <button
                type="button"
                aria-label="Next signal symbol"
                onClick={() => onStepSymbol(1)}
                className="px-1 py-1 text-slate-300 hover:text-cyan-300"
              >
                <ChevronRight className="h-3.5 w-3.5" />
              </button>
            </div>
          )}

          <form
            onSubmit={(e) => {
              e.preventDefault();
              handlePaneSymbolChange(activePane.id, symbolInput);
            }}
            className="flex items-center gap-1"
          >
            <input
              ref={symbolInputRef}
              type="text"
              aria-label="Chart symbol"
              value={symbolInput}
              onChange={(e) => setSymbolInput(e.target.value.toUpperCase())}
              className="tabular-mono w-24 rounded border border-[#1F2937] bg-[#0B0F17] px-2 py-1 text-[11px] font-semibold text-slate-100 uppercase"
            />
            <button
              type="submit"
              className="rounded bg-[#1F2937] px-2 py-1 text-[11px] font-semibold text-slate-200 hover:bg-slate-700"
            >
              Load
            </button>
            <button
              type="button"
              data-testid="chart-sync-candles-btn"
              disabled={isSyncingCandles}
              onClick={async () => {
                setIsSyncingCandles(true);
                try {
                  const s = await api.backfillCandles({
                    symbols: [activeSymbol],
                    exchange,
                    segment,
                  });
                  showToast(
                    `Synced ${activeSymbol} (+${s.total_bars_saved} bars)`,
                    2600,
                  );
                  setRefreshSeq((n) => n + 1);
                } catch (err) {
                  showToast(err instanceof ApiError ? err.detail : "Candle sync failed", 3000);
                } finally {
                  setIsSyncingCandles(false);
                }
              }}
              className="rounded border border-[#1F2937] bg-[#0B0F17] px-2 py-1 text-[11px] font-semibold text-emerald-300 hover:border-emerald-500/40 disabled:opacity-60"
            >
              {isSyncingCandles ? "Syncing…" : "Sync"}
            </button>
          </form>

          {latestTick && (
            <span className="tabular-mono rounded border border-[#10B981]/40 bg-[#10B981]/10 px-1.5 py-0.5 text-[10px] font-semibold text-[#10B981]">
              LTP {formatNum(latestTick.ltp)}
            </span>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-1.5">
          {/* One-Click Indicator Ready Sets */}
          <div
            className="flex items-center rounded border border-[#1F2937] bg-[#0B0F17] p-0.5"
            aria-label="Indicator Presets"
          >
            {INDICATOR_READY_SETS.map((preset) => (
              <button
                key={preset.id}
                type="button"
                data-testid={`chart-preset-${preset.id}`}
                onClick={() => {
                  updateChartFx(preset.patch);
                  showToast(`Preset: ${preset.label}`, 1500);
                }}
                className="rounded px-2 py-0.5 text-[10px] font-semibold text-slate-300 transition hover:bg-[#161F30] hover:text-white"
              >
                {preset.label}
              </button>
            ))}
          </div>

          {/* Layout & Granular Sync Dropdown */}
          <div className="relative">
            <button
              type="button"
              data-testid="chart-layout-menu-btn"
              onClick={() => setLayoutMenuOpen((v) => !v)}
              className="inline-flex items-center gap-1 rounded border border-[#2A3142] bg-[#0B0F17] px-2 py-1 text-[11px] font-semibold text-slate-200 hover:border-[#2962ff]"
            >
              <LayoutGrid className="h-3.5 w-3.5 text-cyan-400" aria-hidden="true" />
              {layout.preset}
              <span
                data-testid="chart-sync-status-pill"
                className={`ml-1 rounded px-1 py-0.5 text-[9px] font-bold ${
                  syncMaster ? "bg-[#2962ff]/25 text-blue-300" : "bg-slate-700 text-slate-300"
                }`}
              >
                {syncMaster ? "SYNC" : "OFF"}
              </span>
            </button>

            {layoutMenuOpen && (
              <div
                role="dialog"
                aria-label="Layout and Sync"
                data-testid="chart-layout-popover"
                className="absolute right-0 top-9 z-40 w-64 rounded-lg border border-[#2A3142] bg-[#0E131D] p-3 text-xs text-slate-100 shadow-2xl"
              >
                <div className="mb-1.5 text-[10px] font-bold uppercase tracking-wide text-slate-400">
                  Layout Presets
                </div>
                <div className="mb-3 grid grid-cols-5 gap-1">
                  {LAYOUT_PRESETS.map((lp) => (
                    <button
                      key={lp.id}
                      type="button"
                      data-testid={`layout-preset-${lp.id}`}
                      title={lp.description}
                      onClick={() => setPresetLayout(lp.id)}
                      className={`rounded border py-1 text-[11px] font-bold transition ${
                        layout.preset === lp.id
                          ? "border-[#2962ff] bg-[#2962ff] text-white"
                          : "border-[#2A3142] bg-[#0B0F17] text-slate-300 hover:border-cyan-500/40"
                      }`}
                    >
                      {lp.label}
                    </button>
                  ))}
                </div>

                <div className="mb-1.5 flex items-center justify-between border-t border-[#1E2430] pt-2">
                  <span className="text-[10px] font-bold uppercase tracking-wide text-slate-400">
                    Sync Options
                  </span>
                  <label className="inline-flex cursor-pointer items-center gap-1 text-[11px] font-semibold">
                    <input
                      type="checkbox"
                      data-testid="sync-toggle-master"
                      checked={layout.sync.master}
                      onChange={() => toggleSyncFlag("master")}
                    />
                    <span>Master Sync</span>
                  </label>
                </div>
                <div className={`space-y-1.5 ${layout.sync.master ? "" : "opacity-45"}`}>
                  {(
                    [
                      ["crosshair", "Sync Crosshair"],
                      ["dateRange", "Sync Date Range"],
                      ["symbol", "Sync Symbol"],
                      ["replay", "Sync Replay"],
                    ] as const
                  ).map(([key, label]) => (
                    <label
                      key={key}
                      className="flex cursor-pointer items-center justify-between text-[11px]"
                    >
                      <span>{label}</span>
                      <input
                        type="checkbox"
                        data-testid={`sync-toggle-${key}`}
                        checked={layout.sync[key]}
                        disabled={!layout.sync.master}
                        onChange={() => toggleSyncFlag(key)}
                      />
                    </label>
                  ))}
                </div>
              </div>
            )}
          </div>

          {/* Pane 2 Quick Toggle (single-pane view) */}
          {!isMultiPane && (
            <div className="flex items-center rounded border border-[#1F2937] bg-[#0B0F17] p-0.5 text-[10px]">
              <button
                type="button"
                onClick={() => setPane2Indicator("obv")}
                className={`rounded px-1.5 py-0.5 font-semibold ${
                  pane2Indicator === "obv" ? "bg-slate-700 text-slate-100" : "text-slate-400"
                }`}
              >
                OBV
              </button>
              <button
                type="button"
                onClick={() => setPane2Indicator("adx14")}
                className={`rounded px-1.5 py-0.5 font-semibold ${
                  pane2Indicator === "adx14" ? "bg-slate-700 text-slate-100" : "text-slate-400"
                }`}
              >
                ADX
              </button>
            </div>
          )}

          {/* Replay Entry Button */}
          <button
            type="button"
            data-testid="chart-replay-btn"
            onClick={() => {
              if (replayCutMode) {
                setReplayCutMode(false);
              } else {
                setReplayPlaying(false);
                setReplayCutMode(true);
              }
            }}
            className={`inline-flex items-center gap-1 rounded border px-2 py-1 text-[11px] font-semibold transition ${
              replayCutMode || replayCutoffTs
                ? "border-[#2962ff] bg-[#2962ff] text-white"
                : "border-[#2A3142] bg-[#0B0F17] text-slate-200 hover:border-[#2962ff]"
            }`}
          >
            <Rewind className="h-3.5 w-3.5" aria-hidden="true" />
            Replay
          </button>

          {/* 1-Click PNG Export */}
          <button
            type="button"
            data-testid="chart-export-png-btn"
            title="Export chart PNG"
            aria-label="Export chart PNG"
            onClick={handleExportPng}
            className="inline-flex items-center justify-center rounded border border-[#2A3142] bg-[#0B0F17] p-1 text-slate-200 hover:border-cyan-500/50 hover:text-cyan-200"
          >
            <Camera className="h-3.5 w-3.5" aria-hidden="true" />
          </button>

          {/* Quick Overlay Toggles */}
          <button
            type="button"
            data-testid="chart-toggle-patterns-btn"
            aria-pressed={chartFx.candlePatterns}
            title="Toggle Candle Pattern Markers"
            onClick={() => updateChartFx({ candlePatterns: !chartFx.candlePatterns })}
            className={`rounded border px-2 py-1 text-[11px] font-semibold transition ${
              chartFx.candlePatterns
                ? "border-amber-500/50 bg-amber-500/15 text-amber-300"
                : "border-[#2A3142] bg-[#0B0F17] text-slate-400 hover:text-slate-200"
            }`}
          >
            PA
          </button>
          <button
            type="button"
            data-testid="chart-toggle-rsi-div-btn"
            aria-pressed={chartFx.rsiDivergence}
            title="Toggle RSI Divergence Overlay"
            onClick={() => updateChartFx({ rsiDivergence: !chartFx.rsiDivergence })}
            className={`rounded border px-2 py-1 text-[11px] font-semibold transition ${
              chartFx.rsiDivergence
                ? "border-emerald-500/50 bg-emerald-500/15 text-emerald-300"
                : "border-[#2A3142] bg-[#0B0F17] text-slate-400 hover:text-slate-200"
            }`}
          >
            Div
          </button>

          {/* fx Drawer */}
          <button
            type="button"
            onClick={() => setFxDrawerOpen(true)}
            data-testid="chart-fx-btn"
            className="inline-flex items-center gap-1 rounded border border-cyan-500/40 bg-cyan-500/10 px-2 py-1 text-[11px] font-semibold text-cyan-300 hover:bg-cyan-500/20"
          >
            <SlidersHorizontal className="h-3.5 w-3.5" aria-hidden="true" />
            fx
          </button>

          {/* Shortcuts Help (?) */}
          <div className="relative">
            <button
              type="button"
              data-testid="chart-shortcuts-btn"
              title="Keyboard shortcuts"
              aria-label="Keyboard shortcuts"
              onClick={() => setShortcutsOpen((v) => !v)}
              className="inline-flex items-center justify-center rounded border border-[#2A3142] bg-[#0B0F17] p-1 text-slate-300 hover:border-slate-500 hover:text-white"
            >
              <HelpCircle className="h-3.5 w-3.5" aria-hidden="true" />
            </button>
            {shortcutsOpen && (
              <div
                role="dialog"
                data-testid="chart-shortcuts-popover"
                className="absolute right-0 top-9 z-40 w-60 rounded-lg border border-[#2A3142] bg-[#0E131D] p-3 text-[11px] text-slate-200 shadow-2xl"
              >
                <div className="mb-2 font-semibold text-white">Chart Shortcuts</div>
                <dl className="space-y-1">
                  {[
                    ["/", "Symbol search"],
                    ["Esc", "Cursor / cancel / back"],
                    ["Space", "Play / pause replay"],
                    ["← / →", "Step replay back / fwd"],
                    ["Ctrl+Z / Ctrl+Y", "Undo / redo drawing"],
                    ["Del / Backspace", "Delete selected drawing"],
                  ].map(([k, v]) => (
                    <div key={k} className="flex items-center justify-between gap-2">
                      <dt className="rounded bg-[#0B0F17] px-1.5 py-0.5 tabular-mono text-[10px] text-cyan-300">
                        {k}
                      </dt>
                      <dd className="text-slate-300">{v}</dd>
                    </div>
                  ))}
                </dl>
              </div>
            )}
          </div>
        </div>
      </div>

      {/* Centered dark toast for Replay Cut Mode or PNG/Preset notifications */}
      {replayCutMode && (
        <div
          role="status"
          data-testid="replay-cut-toast"
          className="pointer-events-none fixed left-1/2 top-20 z-50 -translate-x-1/2 rounded-full border border-[#2962ff]/70 bg-[#0B0F17]/95 px-4 py-1.5 text-xs font-semibold text-white shadow-2xl"
        >
          Click any candle where replay starts <span className="ml-2 text-slate-400">(Esc to cancel)</span>
        </div>
      )}
      {toastMsg && !replayCutMode && (
        <div
          role="status"
          data-testid="chart-toast"
          className="pointer-events-none fixed left-1/2 top-20 z-50 -translate-x-1/2 rounded-full border border-emerald-500/50 bg-[#0B0F17]/95 px-4 py-1.5 text-xs font-semibold text-emerald-200 shadow-2xl"
        >
          {toastMsg}
        </div>
      )}

      {/* Main Workspace: Left Drawing Rail + Single/Multi-Chart Grid (+ HUD/Ticket in 1-pane) */}
      <div className="flex items-stretch gap-2">
        <ChartDrawingRail
          activeTool={activeTool}
          magnetEnabled={magnetEnabled}
          canUndo={activeHistory.past.length > 0}
          canRedo={activeHistory.future.length > 0}
          hasSelection={Boolean(selectedDrawingId)}
          hasDrawings={activeHistory.present.length > 0}
          onSelectTool={(t) => {
            setReplayCutMode(false);
            setActiveTool(t);
          }}
          onToggleMagnet={() => setMagnetEnabled((v) => !v)}
          onUndo={handleUndo}
          onRedo={handleRedo}
          onDeleteSelected={handleDeleteSelected}
          onClearAll={() => handleClearDrawings(activeSymbol)}
        />

        <div className="min-w-0 flex-1">
          {layout.preset === "1" && (
            <div className="grid grid-cols-1 gap-3 xl:grid-cols-12">
              <div className="min-w-0 space-y-2 xl:col-span-9">
                {chartTriggerMeta && !replayCutoffTs && (
                  <div
                    data-testid="chart-trigger-date-banner"
                    className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-[#2A3142] bg-[#0B0F17] px-3 py-1.5 text-xs"
                  >
                    <span className="inline-flex items-center gap-1.5 text-slate-300">
                      <Calendar className="h-3.5 w-3.5 text-cyan-400" aria-hidden="true" />
                      Trade Trigger Date ({selectedSignal ? "Signal Identified" : "Latest Closed Bar"}):{" "}
                      <strong className="text-white tabular-mono">
                        {chartTriggerMeta.dateLabel} • {chartTriggerMeta.timeLabel}
                      </strong>
                    </span>
                    <span className="tabular-mono text-emerald-300">
                      {chartTriggerMeta.nextSessionLabel}
                    </span>
                  </div>
                )}
                {renderPane(layout.panes[0], 540, false)}
              </div>

              <aside className="space-y-3 xl:col-span-3">
                <div className="bento-card p-3 space-y-2" data-testid="sahil-5param-hud">
                  <div className="flex items-center justify-between">
                    <h2 className="text-xs font-semibold text-slate-100">
                      MASTER 5-Parameter HUD
                    </h2>
                    <span className="tabular-mono text-[10px] text-cyan-300">
                      {styleMeta.trendTf}/{styleMeta.momentumTf}/{styleMeta.execTf}
                    </span>
                  </div>
                  {obvPendingClose && (
                    <div
                      className="rounded border border-[#F59E0B]/40 bg-[#F59E0B]/15 px-2 py-1 text-[10px] font-bold text-[#F59E0B]"
                    >
                      OBV: PENDING CLOSE — awaiting closed bar
                    </div>
                  )}
                  <div className="flex flex-wrap gap-1.5">
                    <ParamStatusPill ok={adxOk} label={`ADX ${formatNum(adxVal, 1)}`} />
                    <ParamStatusPill ok={rsiOk} label={`RSI ${formatNum(rsiVal, 1)}`} />
                    <ParamStatusPill ok={obvOk} label="OBV" />
                    <ParamStatusPill ok={atrVal !== null} label={`ATR ${formatNum(atrVal, 2)}`} />
                  </div>
                  <button
                    type="button"
                    onClick={() => setShowTicketDrawer((v) => !v)}
                    className="w-full rounded border border-[#10B981]/40 bg-[#10B981]/10 py-1.5 text-xs font-semibold text-[#10B981] hover:bg-[#10B981]/20"
                  >
                    {showTicketDrawer ? "Hide 2-Lot Paper Ticket" : "Stage 2-Lot Paper Trade"}
                  </button>
                </div>

                {activePaperTrade && (
                  <div
                    data-testid="chart-active-paper-card"
                    className="bento-card border-cyan-500/40 bg-[#0E131D] p-3 text-xs space-y-1.5"
                  >
                    <div className="flex items-center justify-between">
                      <span className="font-semibold text-cyan-300">
                        Active Paper Position #{activePaperTrade.id}
                      </span>
                      <span className="rounded bg-[#F59E0B]/20 px-1.5 py-0.5 text-[10px] font-bold text-[#F59E0B]">
                        {activePaperTrade.status}
                      </span>
                    </div>
                    <div className="tabular-mono grid grid-cols-2 gap-1 text-[11px] text-slate-300">
                      <div>
                        {activePaperTrade.direction} • Qty {activePaperTrade.total_qty}
                      </div>
                      <div className="text-right">
                        Entry {formatNum(activePaperTrade.entry_price)}
                      </div>
                      <div>SL {formatNum(activePaperTrade.current_sl ?? activePaperTrade.initial_sl)}</div>
                      <div className="text-right">
                        {activePaperTrade.mtm_unrealized_pnl !== null &&
                        activePaperTrade.mtm_unrealized_pnl !== undefined
                          ? formatInr(activePaperTrade.mtm_unrealized_pnl)
                          : `L1: ${activePaperTrade.lot1_status ?? "—"}`}
                      </div>
                    </div>
                    {activePaperTrade.last_simulated_bar_utc && (
                      <div className="tabular-mono text-[10px] text-slate-400">
                        Last eval: {formatIstDateTime(activePaperTrade.last_simulated_bar_utc)}
                      </div>
                    )}
                  </div>
                )}

                {showTicketDrawer && (
                  <PaperTradeTicket
                    api={api}
                    symbol={activeSymbol}
                    segment={segment}
                    strategyKey={selectedSignal?.strategy_key ?? strategyKey}
                    styleProfile={styleProfile}
                    direction={effectiveDirection}
                    entryPrice={selectedSignal?.entry_price ?? lastCandle?.close ?? null}
                    stopLoss={
                      selectedSignal?.stop_loss ??
                      (lastCandle ? Number((lastCandle.close * 0.97).toFixed(2)) : null)
                    }
                    lot1Target={selectedSignal?.lot1_target ?? null}
                    barState={obvPendingClose ? "PROVISIONAL" : selectedSignal?.bar_state ?? "CONFIRMED"}
                    isFeedStale={isFeedStale}
                    circuitState={circuitState}
                    runnerTrailMode={
                      selectedSignal?.runner_trail_mode === "daily_swing_low"
                        ? "daily_swing_low"
                        : "atr_pivot"
                    }
                    slMode={
                      selectedSignal?.sl_mode === "daily_swing_low" ||
                      selectedSignal?.sl_mode === "swing_low" ||
                      selectedSignal?.sl_mode === "atr"
                        ? selectedSignal.sl_mode
                        : "atr"
                    }
                    rsiDivDaily={selectedSignal?.rsi_div_daily ?? "NONE"}
                    rsiDivHourly={selectedSignal?.rsi_div_hourly ?? "NONE"}
                    divergencePriority={selectedSignal?.divergence_priority ?? 0}
                    onDirectionChange={setDirectionOverride}
                    onTradeStaged={() => void refreshActivePaperTrades()}
                  />
                )}
              </aside>
            </div>
          )}

          {layout.preset === "2V" && (
            <div className="grid grid-cols-1 gap-2 lg:grid-cols-2" data-testid="chart-grid-2V">
              {layout.panes.slice(0, 2).map((p) => renderPane(p, 520, true))}
            </div>
          )}

          {layout.preset === "3V" && (
            <div className="grid grid-cols-1 gap-2 lg:grid-cols-3" data-testid="chart-grid-3V">
              {layout.panes.slice(0, 3).map((p) => renderPane(p, 520, true))}
            </div>
          )}

          {layout.preset === "3L" && (
            <div className="grid grid-cols-1 gap-2 lg:grid-cols-12" data-testid="chart-grid-3L">
              <div className="min-w-0 lg:col-span-7">{renderPane(layout.panes[0], 560, true)}</div>
              <div className="flex min-w-0 flex-col gap-2 lg:col-span-5">
                {layout.panes.slice(1, 3).map((p) => renderPane(p, 240, true))}
              </div>
            </div>
          )}

          {layout.preset === "4G" && (
            <div className="grid grid-cols-1 gap-2 lg:grid-cols-2" data-testid="chart-grid-4G">
              {layout.panes.slice(0, 4).map((p) => renderPane(p, 270, true))}
            </div>
          )}
        </div>
      </div>

      {/* Bottom-Center Floating Bar Replay Control Pill (never overlaps top-left OHLC legends) */}
      {replayCutoffTs && (
        <div
          role="region"
          aria-label="Bar Replay Controls"
          data-testid="chart-replay-pill"
          className="fixed bottom-4 left-1/2 z-50 flex -translate-x-1/2 items-center gap-2 rounded-full border border-[#2962ff]/70 bg-[#0B0F17]/95 px-3.5 py-1.5 text-xs text-slate-100 shadow-2xl backdrop-blur-sm"
        >
          <span className="tabular-mono font-bold text-blue-300">
            REPLAY • {formatReplayPillTs(replayCutoffTs)} ({activePane.interval})
          </span>
          <button
            type="button"
            data-testid="replay-step-back"
            aria-label="Step back"
            onClick={() => stepReplay(-1)}
            className="rounded px-1.5 py-0.5 text-slate-200 hover:bg-[#1E293B]"
          >
            ◂
          </button>
          <button
            type="button"
            data-testid="replay-play-pause"
            aria-label={replayPlaying ? "Pause replay" : "Play replay"}
            onClick={() => setReplayPlaying((p) => !p)}
            className="inline-flex h-6 w-6 items-center justify-center rounded-full bg-[#2962ff] text-white hover:bg-[#1d4ed8]"
          >
            {replayPlaying ? <Pause className="h-3 w-3" /> : <Play className="h-3 w-3" />}
          </button>
          <button
            type="button"
            data-testid="replay-step-fwd"
            aria-label="Step forward"
            onClick={() => stepReplay(1)}
            className="rounded px-1.5 py-0.5 text-slate-200 hover:bg-[#1E293B]"
          >
            ▸
          </button>
          <select
            aria-label="Replay speed"
            data-testid="replay-speed-select"
            value={replaySpeed}
            onChange={(e) => setReplaySpeed(Number(e.target.value))}
            className="rounded border border-[#2A3142] bg-[#0E131D] px-1.5 py-0.5 text-[10px] font-semibold text-slate-200"
          >
            {REPLAY_SPEEDS.map((sp) => (
              <option key={sp} value={sp}>
                {sp}x
              </option>
            ))}
          </select>
          <button
            type="button"
            data-testid="replay-pick-cut"
            onClick={() => {
              setReplayPlaying(false);
              setReplayCutMode(true);
            }}
            className="rounded border border-[#2A3142] px-2 py-0.5 text-[10px] font-semibold text-slate-200 hover:border-[#2962ff]"
          >
            Pick Cut
          </button>
          <button
            type="button"
            data-testid="replay-exit"
            onClick={() => {
              setReplayPlaying(false);
              setReplayCutMode(false);
              setReplayCutoffTs(null);
            }}
            className="rounded border border-rose-500/40 bg-rose-500/15 px-2 py-0.5 text-[10px] font-semibold text-rose-200 hover:bg-rose-500/25"
          >
            Exit
          </button>
        </div>
      )}
    </div>
  );
}
