import { create } from "zustand";
import { createJSONStorage, persist } from "zustand/middleware";

import type {
  BacktestSavedPreset,
  ChartFxConfig,
  Direction,
  Exchange,
  IndicatorStyleOverride,
  NavScreenId,
  ScreenerSignalRow,
  Segment,
  StyleProfile,
  UniversePreset,
} from "../types/api";

export const DEFAULT_INDICATOR_STYLES: Record<string, IndicatorStyleOverride> = {
  emaFast: { color: "#06B6D4", lineWidth: 2 },
  emaSlow: { color: "#F59E0B", lineWidth: 2 },
  ema200: { color: "#A855F7", lineWidth: 2 },
  sma: { color: "#E2E8F0", lineWidth: 1 },
  bb: { color: "#64748B", lineWidth: 1 },
  rsi: { color: "#A855F7", lineWidth: 2 },
  rsiMa: { color: "#EAB308", lineWidth: 1 },
  divBull: { color: "#22C55E", lineWidth: 2 },
  divBear: { color: "#EF4444", lineWidth: 2 },
  adx: { color: "#F59E0B", lineWidth: 2 },
  plusDi: { color: "#10B981", lineWidth: 1 },
  minusDi: { color: "#EF4444", lineWidth: 1 },
  atr: { color: "#06B6D4", lineWidth: 1 },
};

export const DEFAULT_CHART_FX: ChartFxConfig = {
  ema20: true,
  ema50: true,
  ema200: false,
  sma20: false,
  bbMod: true,
  rsi: true,
  obv: true,
  adxDmi: true,
  atr: false,
  stoch: false,
  volume: true,
  fib: false,
  candlePatterns: true,
  rsiDivergence: true,
  emaFastPeriod: 20,
  emaSlowPeriod: 50,
  smaPeriod: 20,
  bbPeriod: 20,
  bbStd: 1.0,
  rsiPeriod: 5,
  rsiMaPeriod: 14,
  rsiUpperBand: 60,
  rsiLowerBand: 40,
  divRsiSource: "active",
  showRsiMa: true,
  showRsiBands: true,
  rsiShading: true,
  showHiddenDivergences: true,
  showPriceDivLines: false,
  adxPeriod: 14,
  atrPeriod: 5,
  indicatorStyles: DEFAULT_INDICATOR_STYLES,
};

export function mergeChartFx(
  raw: Partial<ChartFxConfig> | null | undefined,
  base: ChartFxConfig = DEFAULT_CHART_FX,
): ChartFxConfig {
  if (!raw || typeof raw !== "object") {
    return {
      ...base,
      indicatorStyles: { ...DEFAULT_INDICATOR_STYLES, ...(base.indicatorStyles ?? {}) },
    };
  }
  const mergedStyles: Record<string, IndicatorStyleOverride> = {
    ...DEFAULT_INDICATOR_STYLES,
    ...(base.indicatorStyles ?? {}),
  };
  if (raw.indicatorStyles && typeof raw.indicatorStyles === "object") {
    for (const [key, val] of Object.entries(raw.indicatorStyles)) {
      if (val && typeof val === "object" && typeof val.color === "string" && val.color.trim()) {
        const lw = val.lineWidth;
        const safeWidth: 1 | 2 | 3 =
          lw === 1 || lw === 2 || lw === 3
            ? lw
            : (mergedStyles[key]?.lineWidth ?? 2);
        mergedStyles[key] = { color: val.color, lineWidth: safeWidth };
      }
    }
  }
  const upper =
    typeof raw.rsiUpperBand === "number" && Number.isFinite(raw.rsiUpperBand)
      ? Math.max(50, Math.min(95, raw.rsiUpperBand))
      : (base.rsiUpperBand ?? 60);
  const lower =
    typeof raw.rsiLowerBand === "number" && Number.isFinite(raw.rsiLowerBand)
      ? Math.max(5, Math.min(50, raw.rsiLowerBand))
      : (base.rsiLowerBand ?? 40);
  return {
    ...base,
    ...raw,
    rsiMaPeriod:
      typeof raw.rsiMaPeriod === "number" && Number.isFinite(raw.rsiMaPeriod)
        ? Math.max(2, Math.min(50, Math.round(raw.rsiMaPeriod)))
        : (base.rsiMaPeriod ?? 14),
    rsiUpperBand: Math.max(upper, lower + 1),
    rsiLowerBand: Math.min(lower, upper - 1),
    divRsiSource:
      raw.divRsiSource === "rsi14" || raw.divRsiSource === "active"
        ? raw.divRsiSource
        : (base.divRsiSource ?? "active"),
    indicatorStyles: mergedStyles,
  };
}

export function loadPersistedFx(): ChartFxConfig {
  try {
    if (typeof window !== "undefined" && window.localStorage) {
      const raw = window.localStorage.getItem("quantpulse-fx-v2");
      if (raw) {
        return mergeChartFx(JSON.parse(raw) as Partial<ChartFxConfig>, DEFAULT_CHART_FX);
      }
    }
  } catch {
    // Ignore storage read failure
  }
  return mergeChartFx(null, DEFAULT_CHART_FX);
}

function savePersistedFx(cfg: ChartFxConfig): void {
  try {
    if (typeof window !== "undefined" && window.localStorage) {
      window.localStorage.setItem("quantpulse-fx-v2", JSON.stringify(cfg));
    }
  } catch {
    // Ignore quota/sandbox failures
  }
}

function loadPersistedPresets(): BacktestSavedPreset[] {
  try {
    if (typeof window !== "undefined" && window.localStorage) {
      const raw = window.localStorage.getItem("quantpulse-bt-presets-v1");
      if (raw) {
        const parsed = JSON.parse(raw);
        if (Array.isArray(parsed)) return parsed as BacktestSavedPreset[];
      }
    }
  } catch {
    // Ignore storage read failure
  }
  return [];
}

function savePersistedPresets(presets: BacktestSavedPreset[]): void {
  try {
    if (typeof window !== "undefined" && window.localStorage) {
      window.localStorage.setItem("quantpulse-bt-presets-v1", JSON.stringify(presets));
    }
  } catch {
    // Ignore quota/sandbox failures
  }
}

export interface QuickCalcDraft {
  symbol?: string;
  segment?: Segment;
  direction?: Direction;
  entryPrice?: number | null;
  stopLoss?: number | null;
  lotSize?: number | null;
  entryTimeIst?: string | null;
}

export interface SetupAdvisorDraft {
  symbol?: string;
  segment?: Segment;
  strategyKey?: string;
  styleProfile?: StyleProfile;
  direction?: "BOTH" | Direction;
}

interface QuantStoreState {
  // Navigation & Top Context
  activeScreen: NavScreenId;
  previousScreen: NavScreenId | null;
  commandPaletteOpen: boolean;
  fxDrawerOpen: boolean;
  quickCalcOpen: boolean;
  quickCalcDraft: QuickCalcDraft | null;
  advisorDraft: SetupAdvisorDraft | null;
  savedBacktestPresets: BacktestSavedPreset[];

  // Shared Market & Screener Context
  strategyKey: string;
  styleProfile: StyleProfile;
  exchange: Exchange;
  segment: Segment;
  universePreset: UniversePreset;
  universeSymbols: string[];
  activeWatchlist: string;
  screenerSignals: ScreenerSignalRow[];
  screenerSelectedSymbol: string | null;
  screenerSearch: string;
  screenerRoutingFilter: "ALL" | "FNO_AND_CASH" | "CASH_ONLY" | "SIGNALS_ONLY";
  screenerSortField: "rank" | "adx" | "rsi" | "symbol";
  screenerSortDesc: boolean;
  screenerScrollTop: number;
  screenerSplitOpen: boolean;
  expandedAuditKey: string | null;
  lastScanTimestamp: string | null;

  // Chart & fx Config
  inspectedSymbol: string;
  inspectedSignal: ScreenerSignalRow | null;
  chartFx: ChartFxConfig;

  // Actions
  setActiveScreen: (screen: NavScreenId) => void;
  openChartFromScreener: (symbol: string, signal?: ScreenerSignalRow | null) => void;
  backToScreener: () => void;
  setCommandPaletteOpen: (open: boolean) => void;
  setFxDrawerOpen: (open: boolean) => void;
  openQuickCalc: (draft?: QuickCalcDraft | null) => void;
  closeQuickCalc: () => void;
  openSetupAdvisor: (draft: SetupAdvisorDraft) => void;
  saveBacktestPreset: (preset: BacktestSavedPreset) => void;
  deleteBacktestPreset: (id: string) => void;
  setStrategyKey: (key: string) => void;
  setStyleProfile: (style: StyleProfile) => void;
  setExchange: (ex: Exchange) => void;
  setSegment: (seg: Segment) => void;
  setUniversePreset: (preset: UniversePreset) => void;
  setUniverseSymbols: (syms: string[]) => void;
  setActiveWatchlist: (wl: string) => void;
  setScreenerSignals: (signals: ScreenerSignalRow[], timestamp?: string | null) => void;
  setScreenerSelectedSymbol: (sym: string | null) => void;
  setScreenerSearch: (q: string) => void;
  setScreenerRoutingFilter: (
    f: "ALL" | "FNO_AND_CASH" | "CASH_ONLY" | "SIGNALS_ONLY",
  ) => void;
  setScreenerSort: (field: "rank" | "adx" | "rsi" | "symbol", desc: boolean) => void;
  setScreenerScrollTop: (y: number) => void;
  setScreenerSplitOpen: (open: boolean) => void;
  setExpandedAuditKey: (key: string | null) => void;
  setInspectedSymbol: (sym: string, signal?: ScreenerSignalRow | null) => void;
  stepInspectedSignal: (delta: -1 | 1) => ScreenerSignalRow | null;
  updateChartFx: (patch: Partial<ChartFxConfig>) => void;
  resetChartFx: () => void;
}

const memoryStorageFallback = (): Storage => {
  const mem = new Map<string, string>();
  return {
    get length() {
      return mem.size;
    },
    clear: () => mem.clear(),
    getItem: (key) => mem.get(key) ?? null,
    key: (idx) => Array.from(mem.keys())[idx] ?? null,
    removeItem: (key) => {
      mem.delete(key);
    },
    setItem: (key, val) => {
      mem.set(key, val);
    },
  };
};

function safeSessionStorage(): Storage {
  try {
    if (typeof window !== "undefined" && window.sessionStorage) {
      return window.sessionStorage;
    }
  } catch {
    // Fallback for restricted headless environments
  }
  return memoryStorageFallback();
}

export const useQuantStore = create<QuantStoreState>()(
  persist(
    (set, get) => ({
      activeScreen: "screener",
      previousScreen: null,
      commandPaletteOpen: false,
      fxDrawerOpen: false,
      quickCalcOpen: false,
      quickCalcDraft: null,
      advisorDraft: null,
      savedBacktestPresets: loadPersistedPresets(),

      strategyKey: "sahil_5param",
      styleProfile: "swing_core",
      exchange: "NSE",
      segment: "FNO",
      universePreset: "ACTIVE_FNO",
      universeSymbols: [],
      activeWatchlist: "",
      screenerSignals: [],
      screenerSelectedSymbol: null,
      screenerSearch: "",
      screenerRoutingFilter: "ALL",
      screenerSortField: "rank",
      screenerSortDesc: true,
      screenerScrollTop: 0,
      screenerSplitOpen: true,
      expandedAuditKey: null,
      lastScanTimestamp: null,

      inspectedSymbol: "RELIANCE",
      inspectedSignal: null,
      chartFx: loadPersistedFx(),

      setActiveScreen: (screen) =>
        set((state) => ({
          previousScreen:
            state.activeScreen !== screen ? state.activeScreen : state.previousScreen,
          activeScreen: screen,
        })),

      openChartFromScreener: (symbol, signal = null) =>
        set({
          previousScreen: "screener",
          activeScreen: "charts",
          inspectedSymbol: symbol,
          inspectedSignal: signal,
          screenerSelectedSymbol: symbol,
        }),

      backToScreener: () =>
        set({
          activeScreen: "screener",
          previousScreen: null,
        }),

      setCommandPaletteOpen: (open) => set({ commandPaletteOpen: open }),
      setFxDrawerOpen: (open) => set({ fxDrawerOpen: open }),
      openQuickCalc: (draft = null) =>
        set({ quickCalcOpen: true, quickCalcDraft: draft ?? get().quickCalcDraft }),
      closeQuickCalc: () => set({ quickCalcOpen: false }),
      openSetupAdvisor: (draft) =>
        set({
          previousScreen: get().activeScreen !== "advisor" ? get().activeScreen : get().previousScreen,
          activeScreen: "advisor",
          advisorDraft: draft,
        }),
      saveBacktestPreset: (preset) =>
        set((state) => {
          const next = [...state.savedBacktestPresets.filter((p) => p.id !== preset.id), preset];
          savePersistedPresets(next);
          return { savedBacktestPresets: next };
        }),
      deleteBacktestPreset: (id) =>
        set((state) => {
          const next = state.savedBacktestPresets.filter((p) => p.id !== id);
          savePersistedPresets(next);
          return { savedBacktestPresets: next };
        }),
      setStrategyKey: (key) => set({ strategyKey: key }),
      setStyleProfile: (style) => set({ styleProfile: style }),
      setExchange: (ex) => set({ exchange: ex }),
      setSegment: (seg) => set({ segment: seg }),
      setUniversePreset: (preset) =>
        set({
          universePreset: preset,
          segment: preset === "CASH" ? "CASH" : "FNO",
        }),
      setUniverseSymbols: (syms) => set({ universeSymbols: syms }),
      setActiveWatchlist: (wl) => set({ activeWatchlist: wl }),
      setScreenerSignals: (signals, timestamp = null) =>
        set((state) => ({
          screenerSignals: signals,
          lastScanTimestamp: timestamp ?? new Date().toISOString(),
          screenerSelectedSymbol:
            state.screenerSelectedSymbol &&
            signals.some((s) => s.symbol === state.screenerSelectedSymbol)
              ? state.screenerSelectedSymbol
              : signals[0]?.symbol ?? null,
        })),
      setScreenerSelectedSymbol: (sym) => set({ screenerSelectedSymbol: sym }),
      setScreenerSearch: (q) => set({ screenerSearch: q }),
      setScreenerRoutingFilter: (f) => set({ screenerRoutingFilter: f }),
      setScreenerSort: (field, desc) =>
        set({ screenerSortField: field, screenerSortDesc: desc }),
      setScreenerScrollTop: (y) => set({ screenerScrollTop: y }),
      setScreenerSplitOpen: (open) => set({ screenerSplitOpen: open }),
      setExpandedAuditKey: (key) => set({ expandedAuditKey: key }),

      setInspectedSymbol: (sym, signal = null) =>
        set({
          inspectedSymbol: sym.toUpperCase(),
          inspectedSignal: signal,
        }),

      stepInspectedSignal: (delta) => {
        const { screenerSignals, inspectedSymbol } = get();
        if (screenerSignals.length === 0) return null;
        const curIdx = screenerSignals.findIndex((s) => s.symbol === inspectedSymbol);
        const base = curIdx >= 0 ? curIdx : 0;
        const nextIdx =
          (base + delta + screenerSignals.length) % screenerSignals.length;
        const next = screenerSignals[nextIdx];
        if (!next) return null;
        set({
          inspectedSymbol: next.symbol,
          inspectedSignal: next,
          screenerSelectedSymbol: next.symbol,
        });
        return next;
      },

      updateChartFx: (patch) =>
        set((state) => {
          const next = mergeChartFx(patch, state.chartFx);
          savePersistedFx(next);
          return { chartFx: next };
        }),

      resetChartFx: () => {
        const fresh = mergeChartFx(null, DEFAULT_CHART_FX);
        savePersistedFx(fresh);
        set({ chartFx: fresh });
      },
    }),
    {
      name: "quantpulse-session-v1",
      storage: createJSONStorage(safeSessionStorage),
      partialize: (state) => ({
        strategyKey: state.strategyKey,
        styleProfile: state.styleProfile,
        exchange: state.exchange,
        segment: state.segment,
        universePreset: state.universePreset,
        activeWatchlist: state.activeWatchlist,
        screenerSignals: state.screenerSignals,
        screenerSelectedSymbol: state.screenerSelectedSymbol,
        screenerSearch: state.screenerSearch,
        screenerRoutingFilter: state.screenerRoutingFilter,
        screenerSortField: state.screenerSortField,
        screenerSortDesc: state.screenerSortDesc,
        screenerScrollTop: state.screenerScrollTop,
        screenerSplitOpen: state.screenerSplitOpen,
        lastScanTimestamp: state.lastScanTimestamp,
        inspectedSymbol: state.inspectedSymbol,
        inspectedSignal: state.inspectedSignal,
        chartFx: state.chartFx,
      }),
    },
  ),
);
