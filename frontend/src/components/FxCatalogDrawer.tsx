import { useEffect, useMemo, useState } from "react";
import { BookOpen, Eye, EyeOff, RotateCcw, Search, Settings2, SlidersHorizontal, X } from "lucide-react";

import type { QuantPulseApiClient } from "../api/client";
import { useQuantStore } from "../store/useQuantStore";
import type { CatalogIndicatorItem, CatalogStrategyItem, ChartFxConfig } from "../types/api";

interface FxCatalogDrawerProps {
  api: QuantPulseApiClient;
  open: boolean;
  onClose: () => void;
  onOpenStrategiesTab?: () => void;
}

const INDICATOR_TOGGLE_KEY: Record<string, keyof ChartFxConfig> = {
  ema_20: "ema20",
  ema_50: "ema50",
  ema_200: "ema200",
  sma_20: "sma20",
  bb_mod: "bbMod",
  rsi: "rsi",
  obv: "obv",
  adx_dmi: "adxDmi",
  atr: "atr",
  stoch_5: "stoch",
  volume: "volume",
  fib: "fib",
  candle_patterns: "candlePatterns",
  rsi_divergence: "rsiDivergence",
};

const FALLBACK_INDICATORS: CatalogIndicatorItem[] = [
  {
    id: "ema_20",
    name: "EMA (20)",
    category: "Trend",
    placement: "overlay",
    default_params: { period: 20 },
    broker_formula_note: "Standard EMA initialized on N-bar SMA; 3-TF matrix fast line.",
    implemented_fn: "backend.app.indicators.technical.ema",
    color: "#06B6D4",
    toggleable_on_chart: true,
    editable_param_keys: ["period"],
    python_signature: "ema(series, period)",
  },
  {
    id: "ema_50",
    name: "EMA (50)",
    category: "Trend",
    placement: "overlay",
    default_params: { period: 50 },
    broker_formula_note: "Standard EMA initialized on 50-bar SMA; 3-TF matrix slow line.",
    implemented_fn: "backend.app.indicators.technical.ema",
    color: "#F59E0B",
    toggleable_on_chart: true,
    editable_param_keys: ["period"],
    python_signature: "ema(series, period)",
  },
  {
    id: "ema_200",
    name: "EMA (200)",
    category: "Trend",
    placement: "overlay",
    default_params: { period: 200 },
    broker_formula_note: "Long-term structural baseline (200-bar SMA-seeded EMA).",
    implemented_fn: "backend.app.indicators.technical.ema",
    color: "#A855F7",
    toggleable_on_chart: true,
    editable_param_keys: [],
    python_signature: "ema(series, period)",
  },
  {
    id: "sma_20",
    name: "SMA (20 / 21)",
    category: "Trend",
    placement: "overlay",
    default_params: { period: 20 },
    broker_formula_note: "Midline for Modified BB (20, 1.0 SD).",
    implemented_fn: "backend.app.indicators.technical.sma",
    color: "#E2E8F0",
    toggleable_on_chart: true,
    editable_param_keys: ["period"],
    python_signature: "sma(series, period)",
  },
  {
    id: "bb_mod",
    name: "Modified BB (20, 1.0 SD)",
    category: "Volatility",
    placement: "overlay",
    default_params: { period: 20, num_std: 1.0 },
    broker_formula_note: "20 SMA +/- K population SD (ddof=0, TradingView parity).",
    implemented_fn: "backend.app.indicators.technical.modified_bollinger",
    color: "#94A3B8",
    toggleable_on_chart: true,
    editable_param_keys: ["period", "num_std"],
    python_signature: "modified_bollinger(close, period, num_std)",
  },
  {
    id: "rsi",
    name: "RSI (Wilder)",
    category: "Momentum",
    placement: "subpane",
    default_params: { period: 5 },
    broker_formula_note: "Wilder's RMA RS (alpha=1/N). Switchable 5 vs 14.",
    implemented_fn: "backend.app.indicators.technical.rsi",
    color: "#10B981",
    toggleable_on_chart: true,
    editable_param_keys: ["period"],
    python_signature: "rsi(close, period)",
  },
  {
    id: "adx_dmi",
    name: "ADX / DMI (14)",
    category: "Trend",
    placement: "subpane",
    default_params: { period: 14 },
    broker_formula_note: "Wilder's RMA on +DM, -DM & TR (min 28-bar warmup).",
    implemented_fn: "backend.app.indicators.technical.adx_dmi",
    color: "#F59E0B",
    toggleable_on_chart: true,
    editable_param_keys: ["period"],
    python_signature: "adx_dmi(df, period)",
  },
  {
    id: "obv",
    name: "On-Balance Volume (OBV)",
    category: "Volume",
    placement: "subpane",
    default_params: { div_min_bars: 20, div_max_bars: 60 },
    broker_formula_note: "Cumulative volume across confirmed closed bars only.",
    implemented_fn: "backend.app.indicators.technical.obv",
    color: "#06B6D4",
    toggleable_on_chart: true,
    editable_param_keys: [],
    python_signature: "obv(df, closed_only=True)",
  },
  {
    id: "atr",
    name: "ATR (5 / 14)",
    category: "Volatility",
    placement: "subpane",
    default_params: { period: 5 },
    broker_formula_note: "Wilder's Average True Range; MASTER R3 default is ATR(5).",
    implemented_fn: "backend.app.indicators.technical.atr",
    color: "#38BDF8",
    toggleable_on_chart: true,
    editable_param_keys: ["period"],
    python_signature: "atr(df, period=5)",
  },
  {
    id: "stoch_5",
    name: "Stochastic %K (5)",
    category: "Momentum",
    placement: "subpane",
    default_params: { period: 5 },
    broker_formula_note: "5-bar Stochastic %K (0-100 scale, HH==LL guard -> 50.0).",
    implemented_fn: "backend.app.indicators.technical.stochastic_k",
    color: "#A855F7",
    toggleable_on_chart: true,
    editable_param_keys: ["period"],
    python_signature: "stochastic_k(df, period=5)",
  },
  {
    id: "volume",
    name: "Volume Histogram",
    category: "Volume",
    placement: "overlay",
    default_params: {},
    broker_formula_note: "Directional closed-bar volume histogram pinned at pane bottom.",
    implemented_fn: "candle.volume",
    color: "#64748B",
    toggleable_on_chart: true,
    editable_param_keys: [],
    python_signature: "volume",
  },
  {
    id: "fib",
    name: "Fibonacci Retracement (38.2% / 61.8%)",
    category: "Structure",
    placement: "overlay",
    default_params: { lookback: 60 },
    broker_formula_note: "60-bar swing-pivot 38.2% and 61.8% retracement overlay lines.",
    implemented_fn: "backend.app.strategy.price_action.evaluate_fib_pullback",
    color: "#A855F7",
    toggleable_on_chart: true,
    editable_param_keys: [],
    python_signature: "evaluate_fib_pullback(df, direction, lookback=60)",
  },
  {
    id: "candle_patterns",
    name: "Candle Patterns (Ranked T1-T3)",
    category: "Structure",
    placement: "overlay",
    default_params: {},
    broker_formula_note: "10 bullish + 10 bearish pullback-gated reversal patterns with arrows.",
    implemented_fn: "backend.app.strategy.price_action.scan_candle_patterns_for_chart",
    color: "#10B981",
    toggleable_on_chart: true,
    editable_param_keys: [],
    python_signature: "scan_candle_patterns_for_chart(df)",
  },
  {
    id: "rsi_divergence",
    name: "RSI(14) Divergence (TradingView)",
    category: "Momentum",
    placement: "subpane",
    default_params: { rsi_period: 14, pivot_left: 5, pivot_right: 5 },
    broker_formula_note: "Strictly causal Regular & Hidden Bull/Bear divergences confirmed at pivot+5.",
    implemented_fn: "backend.app.indicators.divergence.detect_rsi_divergences",
    color: "#34D399",
    toggleable_on_chart: true,
    editable_param_keys: [],
    python_signature: "detect_rsi_divergences(df, rsi_period=14)",
  },
];

export function FxCatalogDrawer({ api, open, onClose, onOpenStrategiesTab }: FxCatalogDrawerProps) {
  const { chartFx, updateChartFx, resetChartFx, strategyKey, setStrategyKey } = useQuantStore();
  const [query, setQuery] = useState("");
  const [tab, setTab] = useState<"indicators" | "strategies">("indicators");
  const [showParams, setShowParams] = useState(true);
  const [indicators, setIndicators] = useState<CatalogIndicatorItem[]>(FALLBACK_INDICATORS);
  const [strategies, setStrategies] = useState<CatalogStrategyItem[]>([]);

  useEffect(() => {
    if (!open) return;
    let active = true;
    api
      .fetchCatalogIndicators()
      .then((res) => {
        if (active && res.indicators?.length) {
          const seen = new Set(res.indicators.map((x) => x.id));
          const merged = [
            ...res.indicators,
            ...FALLBACK_INDICATORS.filter((f) => !seen.has(f.id)),
          ];
          setIndicators(merged);
        }
      })
      .catch(() => {
        // Fallback metadata already loaded
      });
    api
      .fetchCatalogStrategies()
      .then((res) => {
        if (active && res.strategies?.length) {
          setStrategies(res.strategies);
        }
      })
      .catch(() => {});
    return () => {
      active = false;
    };
  }, [api, open]);

  const filteredIndicators = useMemo(() => {
    const q = query.trim().toLowerCase();
    return indicators.filter(
      (i) =>
        !q ||
        i.name.toLowerCase().includes(q) ||
        i.category.toLowerCase().includes(q) ||
        i.broker_formula_note.toLowerCase().includes(q),
    );
  }, [indicators, query]);

  const filteredStrategies = useMemo(() => {
    const q = query.trim().toLowerCase();
    return strategies.filter(
      (s) =>
        !q ||
        s.name.toLowerCase().includes(q) ||
        s.description.toLowerCase().includes(q) ||
        s.key.toLowerCase().includes(q),
    );
  }, [strategies, query]);

  if (!open) return null;

  return (
    <div
      className="fixed inset-0 z-50 flex justify-end bg-black/60 backdrop-blur-[1px]"
      role="dialog"
      aria-modal="true"
      aria-label="fx Indicators and Strategies Catalog"
      data-testid="fx-catalog-drawer"
    >
      <div className="flex h-full w-full max-w-md flex-col border-l border-[#2a3142] bg-[#0e131d] text-slate-100 shadow-2xl">
        <div className="flex items-center justify-between border-b border-[#1e2430] px-4 py-3">
          <div className="flex items-center gap-2">
            <SlidersHorizontal className="h-4 w-4 text-cyan-400" />
            <div>
              <h2 className="text-sm font-semibold text-white">fx Indicators &amp; Strategies</h2>
              <p className="text-[11px] text-slate-400">
                Toggle chart overlays &amp; inspect live strategy rules
              </p>
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close fx catalog drawer"
            className="rounded border border-[#2a3142] p-1 text-slate-300 hover:border-slate-500 hover:text-white"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="flex items-center gap-2 border-b border-[#1e2430] px-4 py-2.5">
          <button
            type="button"
            onClick={() => setTab("indicators")}
            className={`rounded-md px-2.5 py-1 text-xs font-medium ${
              tab === "indicators"
                ? "bg-cyan-500/20 text-cyan-300 border border-cyan-500/40"
                : "text-slate-400 hover:text-slate-200 border border-transparent"
            }`}
          >
            Chart Indicators ({indicators.length})
          </button>
          <button
            type="button"
            onClick={() => setTab("strategies")}
            className={`rounded-md px-2.5 py-1 text-xs font-medium ${
              tab === "strategies"
                ? "bg-cyan-500/20 text-cyan-300 border border-cyan-500/40"
                : "text-slate-400 hover:text-slate-200 border border-transparent"
            }`}
          >
            Strategies ({strategies.length || 5})
          </button>
          <button
            type="button"
            onClick={resetChartFx}
            title="Reset all chart indicators & periods to MASTER V1 defaults"
            className="ml-auto inline-flex items-center gap-1 rounded border border-[#2a3142] px-2 py-1 text-[11px] text-slate-300 hover:border-slate-500"
          >
            <RotateCcw className="h-3 w-3" />
            Defaults
          </button>
        </div>

        <div className="border-b border-[#1e2430] px-4 py-2">
          <div className="relative flex items-center">
            <Search className="pointer-events-none absolute left-2.5 h-3.5 w-3.5 text-slate-400" />
            <input
              type="text"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder={
                tab === "indicators"
                  ? "Filter indicators (RSI, EMA, Modified BB, OBV)..."
                  : "Search strategies (MASTER, ADX, BB, Range)..."
              }
              aria-label="Search indicators or strategies"
              className="w-full rounded-md border border-[#2a3142] bg-[#111827] py-1.5 pl-8 pr-3 text-xs text-slate-100 placeholder:text-slate-500"
            />
          </div>
        </div>

        <div className="flex-1 overflow-y-auto px-4 py-3 space-y-2.5">
          {tab === "indicators" ? (
            <>
              <div className="rounded-lg border border-[#1e2430] bg-[#111827] p-3 space-y-2">
                <div className="flex items-center justify-between">
                  <span className="text-[11px] font-semibold uppercase tracking-wide text-slate-300">
                    Active Chart Indicators
                  </span>
                  <button
                    type="button"
                    onClick={() => setShowParams((v) => !v)}
                    className="inline-flex items-center gap-1 rounded border border-[#2a3142] px-1.5 py-0.5 text-[10px] text-slate-300 hover:border-cyan-400"
                    aria-label="Configure indicator parameters"
                  >
                    <Settings2 className="h-3 w-3" />
                    {showParams ? "Hide Params" : "Params"}
                  </button>
                </div>
                <div className="flex flex-wrap gap-1.5">
                  {indicators
                    .filter((ind) => {
                      const k = INDICATOR_TOGGLE_KEY[ind.id];
                      return k && Boolean(chartFx[k]);
                    })
                    .map((ind) => {
                      const k = INDICATOR_TOGGLE_KEY[ind.id]!;
                      return (
                        <span
                          key={ind.id}
                          className="inline-flex items-center gap-1 rounded border border-[#2a3142] bg-[#0b0f17] px-2 py-0.5 text-[10px] text-slate-200"
                        >
                          <span
                            className="inline-block h-1.5 w-1.5 rounded-full"
                            style={{ backgroundColor: ind.color }}
                          />
                          {ind.name}
                          <button
                            type="button"
                            aria-label={`Hide ${ind.name}`}
                            onClick={() => updateChartFx({ [k]: false })}
                            className="ml-0.5 text-slate-400 hover:text-rose-400"
                          >
                            ×
                          </button>
                        </span>
                      );
                    })}
                </div>
                {showParams && (
                  <div className="grid grid-cols-2 gap-2.5 pt-1 text-xs">
                    <label className="space-y-1">
                      <span className="text-[11px] text-slate-400">RSI Period (5 vs 14)</span>
                      <select
                        aria-label="RSI Period"
                        data-testid="fx-rsi-period"
                        value={chartFx.rsiPeriod}
                        onChange={(e) => updateChartFx({ rsiPeriod: Number(e.target.value) })}
                        className="w-full rounded border border-[#2a3142] bg-[#0b0f17] px-2 py-1 text-xs tabular-mono text-white"
                      >
                        <option value={5}>RSI (5) — MASTER Default</option>
                        <option value={14}>RSI (14) — Standard</option>
                      </select>
                    </label>

                    <label className="space-y-1">
                      <span className="text-[11px] text-slate-400">RSI-MA / Div Source</span>
                      <div className="flex gap-1">
                        <input
                          type="number"
                          min={2}
                          max={50}
                          aria-label="RSI-MA Period"
                          value={chartFx.rsiMaPeriod ?? 14}
                          onChange={(e) =>
                            updateChartFx({
                              rsiMaPeriod: Math.max(
                                2,
                                Math.min(50, Number(e.target.value) || 14),
                              ),
                            })
                          }
                          className="w-1/3 rounded border border-[#2a3142] bg-[#0b0f17] px-1.5 py-1 text-xs tabular-mono text-white"
                        />
                        <select
                          aria-label="Divergence RSI Source"
                          value={chartFx.divRsiSource ?? "active"}
                          onChange={(e) =>
                            updateChartFx({
                              divRsiSource: e.target.value as "active" | "rsi14",
                            })
                          }
                          className="w-2/3 rounded border border-[#2a3142] bg-[#0b0f17] px-1 py-1 text-xs text-white"
                        >
                          <option value="active">Active RSI</option>
                          <option value="rsi14">RSI (14)</option>
                        </select>
                      </div>
                    </label>

                    <label className="space-y-1">
                      <span className="text-[11px] text-slate-400">ATR Period (5 vs 14)</span>
                      <select
                        aria-label="ATR Period"
                        data-testid="fx-atr-period"
                        value={chartFx.atrPeriod ?? 5}
                        onChange={(e) => updateChartFx({ atrPeriod: Number(e.target.value) })}
                        className="w-full rounded border border-[#2a3142] bg-[#0b0f17] px-2 py-1 text-xs tabular-mono text-white"
                      >
                        <option value={5}>ATR (5) — MASTER R3 Default</option>
                        <option value={14}>ATR (14) — Standard</option>
                      </select>
                    </label>

                    <label className="space-y-1">
                      <span className="text-[11px] text-slate-400">Modified BB StdDev</span>
                      <select
                        aria-label="Modified BB StdDev"
                        data-testid="fx-bb-std"
                        value={chartFx.bbStd}
                        onChange={(e) => updateChartFx({ bbStd: Number(e.target.value) })}
                        className="w-full rounded border border-[#2a3142] bg-[#0b0f17] px-2 py-1 text-xs tabular-mono text-white"
                      >
                        <option value={1.0}>1.0 SD — MASTER Modified</option>
                        <option value={1.5}>1.5 SD</option>
                        <option value={2.0}>2.0 SD — Classic BB</option>
                      </select>
                    </label>

                    <label className="space-y-1">
                      <span className="text-[11px] text-slate-400">Fast / Slow EMA</span>
                      <div className="flex gap-1">
                        <input
                          type="number"
                          min={5}
                          max={100}
                          value={chartFx.emaFastPeriod}
                          onChange={(e) =>
                            updateChartFx({
                              emaFastPeriod: Math.max(5, Math.min(100, Number(e.target.value) || 20)),
                            })
                          }
                          className="w-1/2 rounded border border-[#2a3142] bg-[#0b0f17] px-1.5 py-1 text-xs tabular-mono text-white"
                        />
                        <input
                          type="number"
                          min={10}
                          max={200}
                          value={chartFx.emaSlowPeriod}
                          onChange={(e) =>
                            updateChartFx({
                              emaSlowPeriod: Math.max(10, Math.min(200, Number(e.target.value) || 50)),
                            })
                          }
                          className="w-1/2 rounded border border-[#2a3142] bg-[#0b0f17] px-1.5 py-1 text-xs tabular-mono text-white"
                        />
                      </div>
                    </label>
                  </div>
                )}
              </div>

              {filteredIndicators.map((ind) => {
                const toggleProp = INDICATOR_TOGGLE_KEY[ind.id];
                const isEnabled = toggleProp ? Boolean(chartFx[toggleProp]) : false;
                return (
                  <div
                    key={ind.id}
                    className="rounded-lg border border-[#1e2430] bg-[#111827] p-3 hover:border-[#2a3142]"
                  >
                    <div className="flex items-start justify-between gap-2">
                      <div>
                        <div className="flex items-center gap-2">
                          <span
                            className="inline-block h-2.5 w-2.5 rounded-full"
                            style={{ backgroundColor: ind.color }}
                          />
                          <span className="text-xs font-semibold text-white">{ind.name}</span>
                          <span className="rounded bg-[#1e2430] px-1.5 py-0.5 text-[10px] text-slate-300">
                            {ind.category}
                          </span>
                          <span className="text-[10px] text-slate-500 uppercase">
                            {ind.placement}
                          </span>
                        </div>
                        <p className="mt-1 text-[11px] leading-relaxed text-slate-400">
                          {ind.broker_formula_note}
                        </p>
                      </div>

                      {ind.toggleable_on_chart && toggleProp ? (
                        <button
                          type="button"
                          role="switch"
                          aria-checked={isEnabled}
                          aria-label={`Toggle ${ind.name}`}
                          data-testid={`fx-toggle-${ind.id}`}
                          onClick={() => updateChartFx({ [toggleProp]: !isEnabled })}
                          className={`inline-flex shrink-0 items-center gap-1 rounded-full px-2.5 py-1 text-[11px] font-semibold transition-colors ${
                            isEnabled
                              ? "bg-emerald-500/20 text-emerald-300 border border-emerald-500/40"
                              : "bg-slate-800 text-slate-400 border border-[#2a3142]"
                          }`}
                        >
                          {isEnabled ? <Eye className="h-3 w-3" /> : <EyeOff className="h-3 w-3" />}
                          {isEnabled ? "ON" : "OFF"}
                        </button>
                      ) : (
                        <span className="shrink-0 rounded bg-[#161f30] px-2 py-0.5 text-[10px] text-slate-400">
                          Scanner Engine
                        </span>
                      )}
                    </div>
                  </div>
                );
              })}
            </>
          ) : (
            <div className="space-y-2.5">
              {filteredStrategies.map((st) => {
                const isSelected = st.key === strategyKey;
                return (
                  <div
                    key={st.key}
                    className={`rounded-lg border p-3 ${
                      isSelected
                        ? "border-cyan-500/50 bg-cyan-950/20"
                        : "border-[#1e2430] bg-[#111827]"
                    }`}
                  >
                    <div className="flex items-start justify-between gap-2">
                      <div>
                        <div className="text-xs font-semibold text-white">{st.name}</div>
                        <div className="text-[11px] text-slate-400 mt-0.5">{st.description}</div>
                      </div>
                      <button
                        type="button"
                        onClick={() => setStrategyKey(st.key)}
                        className={`shrink-0 rounded px-2 py-1 text-[11px] font-semibold ${
                          isSelected
                            ? "bg-cyan-500 text-slate-950"
                            : "border border-[#2a3142] text-slate-300 hover:border-cyan-400"
                        }`}
                      >
                        {isSelected ? "Active" : "Set Active"}
                      </button>
                    </div>
                    <ul className="mt-2 space-y-1 text-[11px] text-slate-300 list-disc pl-4">
                      {st.entry_rules.slice(0, 3).map((r) => (
                        <li key={r}>{r}</li>
                      ))}
                    </ul>
                  </div>
                );
              })}
              {onOpenStrategiesTab && (
                <button
                  type="button"
                  onClick={() => {
                    onClose();
                    onOpenStrategiesTab();
                  }}
                  className="inline-flex w-full items-center justify-center gap-1.5 rounded-lg border border-cyan-500/40 bg-cyan-500/10 py-2 text-xs font-medium text-cyan-300 hover:bg-cyan-500/20"
                >
                  <BookOpen className="h-3.5 w-3.5" />
                  Open Full Strategies &amp; Formulas Reference
                </button>
              )}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
