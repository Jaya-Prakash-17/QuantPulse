/**
 * Pure models for Multi-Chart Layout, Granular Sync, Cross-TF Drawings,
 * OHLC Magnet Snap, Undo/Redo History, and One-Click Indicator Presets.
 *
 * Single Responsibility (`AGENT-013`): Zero React/DOM rendering dependencies.
 */

import type {
  ChartCandlePoint,
  ChartDrawingRecord,
  ChartFxConfig,
  ChartInterval,
  ChartLayoutPreset,
  ChartLayoutState,
  ChartPaneConfig,
  ChartSyncSettings,
  Exchange,
  Segment,
} from "../types/api";

export const LAYOUT_STORAGE_KEY = "qp_chart_layout_v1";
export const DRAWINGS_STORAGE_KEY = "qp_chart_drawings_v1";
export const DEFAULT_DRAWING_COLOR = "#2962ff";
export const MAX_HISTORY_STEPS = 50;

export const LAYOUT_PRESETS: ReadonlyArray<{
  id: ChartLayoutPreset;
  label: string;
  description: string;
}> = [
  { id: "1", label: "1", description: "Single full-screen chart" },
  { id: "2V", label: "2V", description: "Two side-by-side (50% | 50%)" },
  { id: "3V", label: "3V", description: "Three MTF boxes (1M | 1W | 1D)" },
  { id: "3L", label: "3L", description: "Primary left (55%) + 2 stacked right" },
  { id: "4G", label: "4G", description: "2×2 grid (4 charts)" },
];

export const DEFAULT_SYNC_SETTINGS: ChartSyncSettings = {
  master: true,
  crosshair: true,
  dateRange: true,
  symbol: true,
  replay: true,
};

export const INDICATOR_READY_SETS: ReadonlyArray<{
  id: "clean" | "master_mtf" | "gfs";
  label: string;
  patch: Partial<ChartFxConfig>;
}> = [
  {
    id: "clean",
    label: "Clean",
    patch: {
      ema20: false,
      ema50: false,
      ema200: false,
      sma20: false,
      bbMod: false,
      rsi: false,
      obv: false,
      adxDmi: false,
      atr: false,
      stoch: false,
      volume: true,
      candlePatterns: false,
      rsiDivergence: false,
    },
  },
  {
    id: "master_mtf",
    label: "MASTER MTF",
    patch: {
      ema20: true,
      ema50: true,
      ema200: false,
      sma20: false,
      bbMod: true,
      rsi: true,
      obv: true,
      adxDmi: true,
      atr: true,
      stoch: false,
      volume: true,
      candlePatterns: true,
      rsiDivergence: true,
      emaFastPeriod: 20,
      emaSlowPeriod: 50,
      bbPeriod: 20,
      bbStd: 1.0,
      rsiPeriod: 5,
      rsiMaPeriod: 14,
      adxPeriod: 14,
      atrPeriod: 5,
      showRsiMa: true,
    },
  },
  {
    id: "gfs",
    label: "GFS",
    patch: {
      ema20: true,
      ema50: true,
      ema200: false,
      sma20: false,
      bbMod: false,
      rsi: true,
      obv: false,
      adxDmi: false,
      atr: false,
      stoch: false,
      volume: true,
      candlePatterns: false,
      rsiDivergence: true,
      emaFastPeriod: 20,
      emaSlowPeriod: 50,
      rsiPeriod: 14,
      rsiMaPeriod: 14,
      showRsiMa: true,
    },
  },
];

export function defaultPanesForPreset(
  preset: ChartLayoutPreset,
  baseSymbol: string,
  baseInterval: ChartInterval = "1D",
): ChartPaneConfig[] {
  const sym = baseSymbol.trim().toUpperCase() || "RELIANCE";
  switch (preset) {
    case "1":
      return [{ id: "p1", symbol: sym, interval: baseInterval }];
    case "2V":
      return [
        { id: "p1", symbol: sym, interval: "1D" },
        { id: "p2", symbol: sym, interval: "1H" },
      ];
    case "3V":
      return [
        { id: "p1", symbol: sym, interval: "1M" },
        { id: "p2", symbol: sym, interval: "1W" },
        { id: "p3", symbol: sym, interval: "1D" },
      ];
    case "3L":
      return [
        { id: "p1", symbol: sym, interval: "1D" },
        { id: "p2", symbol: sym, interval: "1W" },
        { id: "p3", symbol: sym, interval: "1M" },
      ];
    case "4G":
      return [
        { id: "p1", symbol: sym, interval: "1M" },
        { id: "p2", symbol: sym, interval: "1W" },
        { id: "p3", symbol: sym, interval: "1D" },
        { id: "p4", symbol: sym, interval: "1H" },
      ];
  }
}

export function createDefaultLayoutState(
  baseSymbol: string,
  baseInterval: ChartInterval = "1D",
): ChartLayoutState {
  const panes = defaultPanesForPreset("1", baseSymbol, baseInterval);
  return {
    preset: "1",
    panes,
    activePaneId: panes[0].id,
    sync: { ...DEFAULT_SYNC_SETTINGS },
  };
}

export function loadPersistedLayout(
  baseSymbol: string,
  baseInterval: ChartInterval = "1D",
): ChartLayoutState {
  try {
    if (typeof window === "undefined" || !window.localStorage) {
      return createDefaultLayoutState(baseSymbol, baseInterval);
    }
    const raw = window.localStorage.getItem(LAYOUT_STORAGE_KEY);
    if (!raw) return createDefaultLayoutState(baseSymbol, baseInterval);
    const parsed = JSON.parse(raw) as Partial<ChartLayoutState>;
    const validPresets: readonly ChartLayoutPreset[] = ["1", "2V", "3V", "3L", "4G"];
    const preset: ChartLayoutPreset =
      parsed.preset && validPresets.includes(parsed.preset) ? parsed.preset : "1";
    const panes =
      Array.isArray(parsed.panes) && parsed.panes.length >= 1 && parsed.panes.length <= 4
        ? parsed.panes.slice(0, 4).map((p, idx) => ({
            id: typeof p?.id === "string" && p.id ? p.id : `p${idx + 1}`,
            symbol:
              typeof p?.symbol === "string" && p.symbol.trim()
                ? p.symbol.trim().toUpperCase()
                : baseSymbol,
            interval: (p?.interval ?? baseInterval) as ChartInterval,
          }))
        : defaultPanesForPreset(preset, baseSymbol, baseInterval);
    const activePaneId = panes.some((p) => p.id === parsed.activePaneId)
      ? String(parsed.activePaneId)
      : panes[0].id;
    const sync: ChartSyncSettings = {
      master: parsed.sync?.master ?? DEFAULT_SYNC_SETTINGS.master,
      crosshair: parsed.sync?.crosshair ?? DEFAULT_SYNC_SETTINGS.crosshair,
      dateRange: parsed.sync?.dateRange ?? DEFAULT_SYNC_SETTINGS.dateRange,
      symbol: parsed.sync?.symbol ?? DEFAULT_SYNC_SETTINGS.symbol,
      replay: parsed.sync?.replay ?? DEFAULT_SYNC_SETTINGS.replay,
    };
    return { preset, panes, activePaneId, sync };
  } catch {
    return createDefaultLayoutState(baseSymbol, baseInterval);
  }
}

export function savePersistedLayout(state: ChartLayoutState): void {
  try {
    if (typeof window !== "undefined" && window.localStorage) {
      window.localStorage.setItem(LAYOUT_STORAGE_KEY, JSON.stringify(state));
    }
  } catch {
    // Ignore storage quota errors
  }
}

export function drawingStorageKey(
  exchange: Exchange,
  segment: Segment,
  symbol: string,
): string {
  return `${exchange.toUpperCase()}:${segment.toUpperCase()}:${symbol.trim().toUpperCase()}`;
}

export function loadAllDrawingsMap(): Record<string, ChartDrawingRecord[]> {
  try {
    if (typeof window === "undefined" || !window.localStorage) return {};
    const raw = window.localStorage.getItem(DRAWINGS_STORAGE_KEY);
    if (!raw) return {};
    const parsed = JSON.parse(raw);
    return parsed && typeof parsed === "object"
      ? (parsed as Record<string, ChartDrawingRecord[]>)
      : {};
  } catch {
    return {};
  }
}

export function loadPersistedDrawings(
  exchange: Exchange,
  segment: Segment,
  symbol: string,
): ChartDrawingRecord[] {
  const map = loadAllDrawingsMap();
  const key = drawingStorageKey(exchange, segment, symbol);
  const list = map[key];
  return Array.isArray(list) ? list : [];
}

export function savePersistedDrawings(
  exchange: Exchange,
  segment: Segment,
  symbol: string,
  drawings: ChartDrawingRecord[],
): void {
  try {
    if (typeof window === "undefined" || !window.localStorage) return;
    const map = loadAllDrawingsMap();
    const key = drawingStorageKey(exchange, segment, symbol);
    if (drawings.length === 0) {
      delete map[key];
    } else {
      map[key] = drawings;
    }
    window.localStorage.setItem(DRAWINGS_STORAGE_KEY, JSON.stringify(map));
  } catch {
    // Ignore quota failures
  }
}

export function snapToOhlc(
  rawPrice: number,
  candle: Pick<ChartCandlePoint, "open" | "high" | "low" | "close"> | null | undefined,
): number {
  if (!candle || !Number.isFinite(rawPrice)) return rawPrice;
  const levels = [candle.open, candle.high, candle.low, candle.close].filter(
    (v) => typeof v === "number" && Number.isFinite(v),
  );
  if (levels.length === 0) return rawPrice;
  let best = levels[0];
  let bestDiff = Math.abs(rawPrice - best);
  for (let i = 1; i < levels.length; i += 1) {
    const diff = Math.abs(rawPrice - levels[i]);
    if (diff < bestDiff) {
      bestDiff = diff;
      best = levels[i];
    }
  }
  return best;
}

export function findContainingBarTime(
  candles: readonly ChartCandlePoint[],
  targetTimeSec: number,
): number | null {
  if (candles.length === 0 || !Number.isFinite(targetTimeSec)) return null;
  // Exact containing match via bar_close_time_utc when available
  for (let i = 0; i < candles.length; i += 1) {
    const c = candles[i];
    const openSec = c.time;
    const closeSec = c.bar_close_time_utc
      ? Math.floor(Date.parse(c.bar_close_time_utc) / 1000)
      : i + 1 < candles.length
        ? candles[i + 1].time - 1
        : openSec + 86400 * 31;
    if (targetTimeSec >= openSec && targetTimeSec <= closeSec) {
      return openSec;
    }
  }
  // Fallback: nearest prior bar <= targetTimeSec (clamped to first/last)
  let chosen = candles[0].time;
  for (const c of candles) {
    if (c.time <= targetTimeSec) {
      chosen = c.time;
    } else {
      break;
    }
  }
  return chosen;
}

export interface DrawingHistoryState {
  past: ChartDrawingRecord[][];
  present: ChartDrawingRecord[];
  future: ChartDrawingRecord[][];
}

export function createDrawingHistory(initial: ChartDrawingRecord[]): DrawingHistoryState {
  return { past: [], present: [...initial], future: [] };
}

export function commitDrawingState(
  state: DrawingHistoryState,
  next: ChartDrawingRecord[],
): DrawingHistoryState {
  const past = [...state.past, state.present].slice(-MAX_HISTORY_STEPS);
  return {
    past,
    present: next,
    future: [],
  };
}

export function undoDrawingHistory(state: DrawingHistoryState): DrawingHistoryState {
  if (state.past.length === 0) return state;
  const previous = state.past[state.past.length - 1];
  return {
    past: state.past.slice(0, -1),
    present: previous,
    future: [state.present, ...state.future].slice(0, MAX_HISTORY_STEPS),
  };
}

export function redoDrawingHistory(state: DrawingHistoryState): DrawingHistoryState {
  if (state.future.length === 0) return state;
  const next = state.future[0];
  return {
    past: [...state.past, state.present].slice(-MAX_HISTORY_STEPS),
    present: next,
    future: state.future.slice(1),
  };
}

export function generateDrawingId(prefix = "dw"): string {
  return `${prefix}_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 7)}`;
}

export function computeMeasureLabel(
  fromPrice: number,
  toPrice: number,
  barCount: number,
): string {
  const delta = toPrice - fromPrice;
  const pct = fromPrice !== 0 ? (delta / fromPrice) * 100 : 0;
  const sign = delta >= 0 ? "+" : "";
  const pctSign = pct >= 0 ? "+" : "";
  return `${sign}${delta.toFixed(2)} (${pctSign}${pct.toFixed(2)}%)  ${Math.max(1, barCount)} bars`;
}

export function computeRrReadout(drawing: ChartDrawingRecord): {
  label: string;
  rr: number;
  targetPrice: number;
  stopPrice: number;
  entryPrice: number;
} | null {
  if (
    (drawing.type !== "long_pos" && drawing.type !== "short_pos") ||
    drawing.anchors.length < 2
  ) {
    return null;
  }
  const entry = drawing.anchors[0].price;
  const stop = drawing.anchors[1].price;
  const risk = Math.abs(entry - stop);
  if (risk <= 1e-9) return null;
  const isLong = drawing.type === "long_pos";
  const defaultTarget = isLong ? entry + 2 * risk : entry - 2 * risk;
  const target =
    typeof drawing.targetPrice === "number" && Number.isFinite(drawing.targetPrice)
      ? drawing.targetPrice
      : defaultTarget;
  const reward = isLong ? target - entry : entry - target;
  const rr = reward / risk;
  const tPct = entry !== 0 ? ((target - entry) / entry) * 100 : 0;
  const sPct = entry !== 0 ? ((stop - entry) / entry) * 100 : 0;
  const sideLabel = isLong ? "Long" : "Short";
  return {
    label: `${sideLabel} R/R ${rr.toFixed(2)} | Target ${target.toFixed(2)} (${tPct >= 0 ? "+" : ""}${tPct.toFixed(2)}%) | Stop ${stop.toFixed(2)} (${sPct >= 0 ? "+" : ""}${sPct.toFixed(2)}%)`,
    rr,
    targetPrice: target,
    stopPrice: stop,
    entryPrice: entry,
  };
}
