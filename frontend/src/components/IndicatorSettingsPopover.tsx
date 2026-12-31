import { useEffect, useRef, useState } from "react";
import { RotateCcw, X } from "lucide-react";

import { DEFAULT_CHART_FX, DEFAULT_INDICATOR_STYLES } from "../store/useQuantStore";
import type { ChartFxConfig, DivRsiSource, IndicatorStyleOverride } from "../types/api";

export type EditableIndicatorId =
  | "emaFast"
  | "emaSlow"
  | "ema200"
  | "sma"
  | "bb"
  | "rsi"
  | "adxDmi"
  | "atr"
  | "volume"
  | "candlePatterns"
  | "rsiDivergence";

export const INDICATOR_SWATCHES = [
  "#A855F7",
  "#EAB308",
  "#06B6D4",
  "#F59E0B",
  "#22C55E",
  "#10B981",
  "#EF4444",
  "#E2E8F0",
] as const;

interface StyleTargetMeta {
  key: string;
  label: string;
  hasWidth?: boolean;
}

const INDICATOR_META: Record<
  EditableIndicatorId,
  { title: string; styleTargets: StyleTargetMeta[] }
> = {
  emaFast: { title: "EMA (Fast)", styleTargets: [{ key: "emaFast", label: "Line", hasWidth: true }] },
  emaSlow: { title: "EMA (Slow)", styleTargets: [{ key: "emaSlow", label: "Line", hasWidth: true }] },
  ema200: { title: "EMA (200)", styleTargets: [{ key: "ema200", label: "Line", hasWidth: true }] },
  sma: { title: "SMA", styleTargets: [{ key: "sma", label: "Line", hasWidth: true }] },
  bb: { title: "Modified Bollinger", styleTargets: [{ key: "bb", label: "Bands", hasWidth: true }] },
  rsi: {
    title: "RSI & Divergence",
    styleTargets: [
      { key: "rsi", label: "RSI", hasWidth: true },
      { key: "rsiMa", label: "RSI-MA", hasWidth: true },
      { key: "divBull", label: "Bull Div", hasWidth: true },
      { key: "divBear", label: "Bear Div", hasWidth: true },
    ],
  },
  adxDmi: {
    title: "ADX / DMI",
    styleTargets: [
      { key: "adx", label: "ADX", hasWidth: true },
      { key: "plusDi", label: "+DI", hasWidth: true },
      { key: "minusDi", label: "-DI", hasWidth: true },
    ],
  },
  atr: { title: "ATR", styleTargets: [{ key: "atr", label: "Line", hasWidth: true }] },
  volume: { title: "Volume", styleTargets: [] },
  candlePatterns: { title: "Candle Patterns", styleTargets: [] },
  rsiDivergence: {
    title: "RSI Divergence",
    styleTargets: [
      { key: "divBull", label: "Bull", hasWidth: true },
      { key: "divBear", label: "Bear", hasWidth: true },
    ],
  },
};

function clampInt(raw: string, min: number, max: number, fallback: number): number {
  const n = Number(raw);
  if (!Number.isFinite(n)) return fallback;
  return Math.max(min, Math.min(max, Math.round(n)));
}

function clampFloat(raw: string, min: number, max: number, fallback: number): number {
  const n = Number(raw);
  if (!Number.isFinite(n)) return fallback;
  return Math.max(min, Math.min(max, Math.round(n * 100) / 100));
}

function LengthStepper({
  value,
  min,
  max,
  ariaLabel,
  testId,
  onChange,
}: {
  value: string;
  min: number;
  max: number;
  ariaLabel: string;
  testId?: string;
  onChange: (nextVal: string) => void;
}) {
  const step = (delta: number) => {
    const cur = clampInt(value, min, max, min);
    const next = Math.max(min, Math.min(max, cur + delta));
    onChange(String(next));
  };
  return (
    <div className="inline-flex items-center overflow-hidden rounded-full border border-[#2A3142] bg-[#0B0F17]">
      <button
        type="button"
        aria-label={`Decrease ${ariaLabel}`}
        onClick={() => step(-1)}
        className="px-2 py-0.5 text-xs font-semibold text-slate-300 hover:bg-[#1E2430] hover:text-white"
      >
        −
      </button>
      <input
        type="number"
        min={min}
        max={max}
        aria-label={ariaLabel}
        data-testid={testId}
        value={value}
        onChange={(e) => onChange(e.target.value)}
        className="w-11 border-x border-[#1E2430] bg-transparent px-1 py-0.5 text-center tabular-mono text-white focus:outline-none [appearance:textfield] [&::-webkit-inner-spin-button]:appearance-none [&::-webkit-outer-spin-button]:appearance-none"
      />
      <button
        type="button"
        aria-label={`Increase ${ariaLabel}`}
        onClick={() => step(1)}
        className="px-2 py-0.5 text-xs font-semibold text-slate-300 hover:bg-[#1E2430] hover:text-white"
      >
        +
      </button>
    </div>
  );
}

export function getIndicatorStyle(
  fxConfig: ChartFxConfig,
  key: string,
): Required<IndicatorStyleOverride> {
  const base = DEFAULT_INDICATOR_STYLES[key] ?? { color: "#94A3B8", lineWidth: 2 };
  const override = fxConfig.indicatorStyles?.[key];
  const color = override?.color?.trim() ? override.color : base.color;
  const lineWidth =
    override?.lineWidth === 1 || override?.lineWidth === 2 || override?.lineWidth === 3
      ? override.lineWidth
      : (base.lineWidth ?? 2);
  return { color, lineWidth };
}

interface IndicatorSettingsPopoverProps {
  indicatorId: EditableIndicatorId;
  fxConfig: ChartFxConfig;
  onUpdate: (patch: Partial<ChartFxConfig>) => void;
  onClose: () => void;
  onHide?: () => void;
  onRemove?: () => void;
  debounceMs?: number;
}

export function IndicatorSettingsPopover({
  indicatorId,
  fxConfig,
  onUpdate,
  onClose,
  onHide,
  onRemove,
  debounceMs = 250,
}: IndicatorSettingsPopoverProps) {
  const meta = INDICATOR_META[indicatorId];
  const rootRef = useRef<HTMLDivElement | null>(null);
  const timerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const pendingPatchRef = useRef<Partial<ChartFxConfig>>({});
  const [section, setSection] = useState<"inputs" | "style">("inputs");

  // Local draft strings keep typing smooth without spamming backend chart refetches
  const [emaFastDraft, setEmaFastDraft] = useState(String(fxConfig.emaFastPeriod));
  const [emaSlowDraft, setEmaSlowDraft] = useState(String(fxConfig.emaSlowPeriod));
  const [smaDraft, setSmaDraft] = useState(String(fxConfig.smaPeriod));
  const [bbPeriodDraft, setBbPeriodDraft] = useState(String(fxConfig.bbPeriod));
  const [bbStdDraft, setBbStdDraft] = useState(String(fxConfig.bbStd));
  const [rsiPeriodDraft, setRsiPeriodDraft] = useState(String(fxConfig.rsiPeriod));
  const [rsiMaDraft, setRsiMaDraft] = useState(String(fxConfig.rsiMaPeriod ?? 14));
  const [rsiUpperDraft, setRsiUpperDraft] = useState(String(fxConfig.rsiUpperBand ?? 60));
  const [rsiLowerDraft, setRsiLowerDraft] = useState(String(fxConfig.rsiLowerBand ?? 40));
  const [adxDraft, setAdxDraft] = useState(String(fxConfig.adxPeriod));
  const [atrDraft, setAtrDraft] = useState(String(fxConfig.atrPeriod ?? 5));

  useEffect(() => {
    setEmaFastDraft(String(fxConfig.emaFastPeriod));
    setEmaSlowDraft(String(fxConfig.emaSlowPeriod));
    setSmaDraft(String(fxConfig.smaPeriod));
    setBbPeriodDraft(String(fxConfig.bbPeriod));
    setBbStdDraft(String(fxConfig.bbStd));
    setRsiPeriodDraft(String(fxConfig.rsiPeriod));
    setRsiMaDraft(String(fxConfig.rsiMaPeriod ?? 14));
    setRsiUpperDraft(String(fxConfig.rsiUpperBand ?? 60));
    setRsiLowerDraft(String(fxConfig.rsiLowerBand ?? 40));
    setAdxDraft(String(fxConfig.adxPeriod));
    setAtrDraft(String(fxConfig.atrPeriod ?? 5));
  }, [
    fxConfig.adxPeriod,
    fxConfig.atrPeriod,
    fxConfig.bbPeriod,
    fxConfig.bbStd,
    fxConfig.emaFastPeriod,
    fxConfig.emaSlowPeriod,
    fxConfig.rsiLowerBand,
    fxConfig.rsiMaPeriod,
    fxConfig.rsiPeriod,
    fxConfig.rsiUpperBand,
    fxConfig.smaPeriod,
  ]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    const onClickOutside = (e: MouseEvent) => {
      if (rootRef.current && !rootRef.current.contains(e.target as Node)) {
        onClose();
      }
    };
    window.addEventListener("keydown", onKey);
    document.addEventListener("mousedown", onClickOutside);
    return () => {
      window.removeEventListener("keydown", onKey);
      document.removeEventListener("mousedown", onClickOutside);
      if (timerRef.current) {
        clearTimeout(timerRef.current);
        timerRef.current = null;
      }
    };
  }, [onClose]);

  const schedulePatch = (patch: Partial<ChartFxConfig>) => {
    pendingPatchRef.current = { ...pendingPatchRef.current, ...patch };
    if (timerRef.current) clearTimeout(timerRef.current);
    timerRef.current = setTimeout(() => {
      const merged = pendingPatchRef.current;
      pendingPatchRef.current = {};
      timerRef.current = null;
      if (Object.keys(merged).length > 0) onUpdate(merged);
    }, debounceMs);
  };

  const applyStyle = (styleKey: string, patch: Partial<IndicatorStyleOverride>) => {
    const current = getIndicatorStyle(fxConfig, styleKey);
    onUpdate({
      indicatorStyles: {
        ...(fxConfig.indicatorStyles ?? {}),
        [styleKey]: { ...current, ...patch },
      },
    });
  };

  const handleResetIndicator = () => {
    if (timerRef.current) {
      clearTimeout(timerRef.current);
      timerRef.current = null;
      pendingPatchRef.current = {};
    }
    const stylePatch: Record<string, IndicatorStyleOverride> = {
      ...(fxConfig.indicatorStyles ?? {}),
    };
    for (const target of meta.styleTargets) {
      stylePatch[target.key] = {
        ...(DEFAULT_INDICATOR_STYLES[target.key] ?? { color: "#94A3B8", lineWidth: 2 }),
      };
    }
    const patch: Partial<ChartFxConfig> = { indicatorStyles: stylePatch };
    switch (indicatorId) {
      case "emaFast":
        patch.emaFastPeriod = DEFAULT_CHART_FX.emaFastPeriod;
        break;
      case "emaSlow":
        patch.emaSlowPeriod = DEFAULT_CHART_FX.emaSlowPeriod;
        break;
      case "sma":
        patch.smaPeriod = DEFAULT_CHART_FX.smaPeriod;
        break;
      case "bb":
        patch.bbPeriod = DEFAULT_CHART_FX.bbPeriod;
        patch.bbStd = DEFAULT_CHART_FX.bbStd;
        break;
      case "rsi":
      case "rsiDivergence":
        patch.rsiPeriod = DEFAULT_CHART_FX.rsiPeriod;
        patch.rsiMaPeriod = DEFAULT_CHART_FX.rsiMaPeriod;
        patch.rsiUpperBand = DEFAULT_CHART_FX.rsiUpperBand;
        patch.rsiLowerBand = DEFAULT_CHART_FX.rsiLowerBand;
        patch.divRsiSource = DEFAULT_CHART_FX.divRsiSource;
        patch.showRsiMa = DEFAULT_CHART_FX.showRsiMa;
        patch.showRsiBands = DEFAULT_CHART_FX.showRsiBands;
        patch.rsiShading = DEFAULT_CHART_FX.rsiShading;
        patch.showHiddenDivergences = DEFAULT_CHART_FX.showHiddenDivergences;
        patch.showPriceDivLines = DEFAULT_CHART_FX.showPriceDivLines;
        break;
      case "adxDmi":
        patch.adxPeriod = DEFAULT_CHART_FX.adxPeriod;
        break;
      case "atr":
        patch.atrPeriod = DEFAULT_CHART_FX.atrPeriod;
        break;
      default:
        break;
    }
    onUpdate(patch);
  };

  return (
    <div
      ref={rootRef}
      role="dialog"
      aria-label={`${meta.title} settings`}
      data-testid={`indicator-popover-${indicatorId}`}
      className="pointer-events-auto absolute left-2 top-8 z-40 w-72 rounded-lg border border-[#2A3142] bg-[#0E131D] text-xs text-slate-100 shadow-2xl"
    >
      <div className="flex items-center justify-between border-b border-[#1E2430] px-3 py-2">
        <span className="font-semibold text-slate-100">{meta.title}</span>
        <button
          type="button"
          onClick={onClose}
          aria-label="Close indicator settings"
          className="rounded p-0.5 text-slate-400 hover:bg-[#1E2430] hover:text-white focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-cyan-400"
        >
          <X className="h-3.5 w-3.5" />
        </button>
      </div>

      <div className="flex border-b border-[#1E2430] px-2 pt-1.5 text-[11px]">
        <button
          type="button"
          onClick={() => setSection("inputs")}
          className={`border-b-2 px-2.5 pb-1.5 font-medium transition-colors ${
            section === "inputs"
              ? "border-cyan-400 text-cyan-300"
              : "border-transparent text-slate-400 hover:text-slate-200"
          }`}
        >
          Inputs
        </button>
        <button
          type="button"
          onClick={() => setSection("style")}
          className={`border-b-2 px-2.5 pb-1.5 font-medium transition-colors ${
            section === "style"
              ? "border-cyan-400 text-cyan-300"
              : "border-transparent text-slate-400 hover:text-slate-200"
          }`}
        >
          Style
        </button>
      </div>

      <div className="max-h-72 space-y-2.5 overflow-y-auto p-3">
        {section === "inputs" ? (
          <div className="space-y-2">
            {indicatorId === "emaFast" && (
              <div className="flex items-center justify-between gap-2">
                <span className="text-slate-300">Length</span>
                <LengthStepper
                  min={2}
                  max={200}
                  ariaLabel="EMA Fast Length"
                  value={emaFastDraft}
                  onChange={(v) => {
                    setEmaFastDraft(v);
                    schedulePatch({
                      emaFastPeriod: clampInt(v, 2, 200, fxConfig.emaFastPeriod),
                    });
                  }}
                />
              </div>
            )}
            {indicatorId === "emaSlow" && (
              <div className="flex items-center justify-between gap-2">
                <span className="text-slate-300">Length</span>
                <LengthStepper
                  min={2}
                  max={300}
                  ariaLabel="EMA Slow Length"
                  value={emaSlowDraft}
                  onChange={(v) => {
                    setEmaSlowDraft(v);
                    schedulePatch({
                      emaSlowPeriod: clampInt(v, 2, 300, fxConfig.emaSlowPeriod),
                    });
                  }}
                />
              </div>
            )}
            {indicatorId === "sma" && (
              <div className="flex items-center justify-between gap-2">
                <span className="text-slate-300">Length</span>
                <LengthStepper
                  min={2}
                  max={200}
                  ariaLabel="SMA Length"
                  value={smaDraft}
                  onChange={(v) => {
                    setSmaDraft(v);
                    schedulePatch({
                      smaPeriod: clampInt(v, 2, 200, fxConfig.smaPeriod),
                    });
                  }}
                />
              </div>
            )}
            {indicatorId === "bb" && (
              <>
                <div className="flex items-center justify-between gap-2">
                  <span className="text-slate-300">Length</span>
                  <LengthStepper
                    min={2}
                    max={100}
                    ariaLabel="Bollinger Length"
                    value={bbPeriodDraft}
                    onChange={(v) => {
                      setBbPeriodDraft(v);
                      schedulePatch({
                        bbPeriod: clampInt(v, 2, 100, fxConfig.bbPeriod),
                      });
                    }}
                  />
                </div>
                <label className="flex items-center justify-between gap-2">
                  <span className="text-slate-300">StdDev</span>
                  <input
                    type="number"
                    step={0.1}
                    min={0.2}
                    max={4.0}
                    aria-label="Bollinger StdDev"
                    value={bbStdDraft}
                    onChange={(e) => {
                      setBbStdDraft(e.target.value);
                      schedulePatch({
                        bbStd: clampFloat(e.target.value, 0.2, 4.0, fxConfig.bbStd),
                      });
                    }}
                    className="w-20 rounded border border-[#2A3142] bg-[#0B0F17] px-2 py-1 text-right tabular-mono text-white"
                  />
                </label>
              </>
            )}
            {(indicatorId === "rsi" || indicatorId === "rsiDivergence") && (
              <>
                <div className="flex items-center justify-between gap-2">
                  <span className="text-slate-300">RSI Length</span>
                  <LengthStepper
                    min={2}
                    max={50}
                    ariaLabel="RSI Length"
                    testId="popover-rsi-period"
                    value={rsiPeriodDraft}
                    onChange={(v) => {
                      setRsiPeriodDraft(v);
                      schedulePatch({
                        rsiPeriod: clampInt(v, 2, 50, fxConfig.rsiPeriod),
                      });
                    }}
                  />
                </div>
                <div className="flex items-center justify-between gap-2">
                  <span className="text-slate-300">RSI-MA Length</span>
                  <LengthStepper
                    min={2}
                    max={50}
                    ariaLabel="RSI MA Length"
                    testId="popover-rsi-ma-period"
                    value={rsiMaDraft}
                    onChange={(v) => {
                      setRsiMaDraft(v);
                      schedulePatch({
                        rsiMaPeriod: clampInt(v, 2, 50, fxConfig.rsiMaPeriod ?? 14),
                      });
                    }}
                  />
                </div>
                <div className="grid grid-cols-2 gap-2">
                  <label className="space-y-1">
                    <span className="text-[11px] text-slate-400">Upper Band</span>
                    <input
                      type="number"
                      min={50}
                      max={95}
                      aria-label="RSI Upper Band"
                      value={rsiUpperDraft}
                      onChange={(e) => {
                        setRsiUpperDraft(e.target.value);
                        schedulePatch({
                          rsiUpperBand: clampInt(e.target.value, 50, 95, fxConfig.rsiUpperBand ?? 60),
                        });
                      }}
                      className="w-full rounded border border-[#2A3142] bg-[#0B0F17] px-2 py-1 tabular-mono text-white"
                    />
                  </label>
                  <label className="space-y-1">
                    <span className="text-[11px] text-slate-400">Lower Band</span>
                    <input
                      type="number"
                      min={5}
                      max={50}
                      aria-label="RSI Lower Band"
                      value={rsiLowerDraft}
                      onChange={(e) => {
                        setRsiLowerDraft(e.target.value);
                        schedulePatch({
                          rsiLowerBand: clampInt(e.target.value, 5, 50, fxConfig.rsiLowerBand ?? 40),
                        });
                      }}
                      className="w-full rounded border border-[#2A3142] bg-[#0B0F17] px-2 py-1 tabular-mono text-white"
                    />
                  </label>
                </div>
                <label className="block space-y-1">
                  <span className="text-[11px] text-slate-400">Divergence Source</span>
                  <select
                    aria-label="Divergence Source"
                    data-testid="popover-div-rsi-source"
                    value={fxConfig.divRsiSource ?? "active"}
                    onChange={(e) =>
                      onUpdate({ divRsiSource: e.target.value as DivRsiSource })
                    }
                    className="w-full rounded border border-[#2A3142] bg-[#0B0F17] px-2 py-1 text-white"
                  >
                    <option value="active">Active RSI ({fxConfig.rsiPeriod})</option>
                    <option value="rsi14">Canonical RSI (14)</option>
                  </select>
                </label>
                <div className="space-y-1.5 pt-1 text-[11px]">
                  <label className="flex items-center justify-between text-slate-300">
                    <span>Show RSI-MA Signal</span>
                    <input
                      type="checkbox"
                      checked={fxConfig.showRsiMa !== false}
                      onChange={(e) => onUpdate({ showRsiMa: e.target.checked })}
                    />
                  </label>
                  <label className="flex items-center justify-between text-slate-300">
                    <span>Show Neutral Band</span>
                    <input
                      type="checkbox"
                      checked={fxConfig.showRsiBands !== false}
                      onChange={(e) => onUpdate({ showRsiBands: e.target.checked })}
                    />
                  </label>
                  <label className="flex items-center justify-between text-slate-300">
                    <span>Show OB/OS Shading</span>
                    <input
                      type="checkbox"
                      checked={fxConfig.rsiShading !== false}
                      onChange={(e) => onUpdate({ rsiShading: e.target.checked })}
                    />
                  </label>
                  <label className="flex items-center justify-between text-slate-300">
                    <span>Show Hidden Divs</span>
                    <input
                      type="checkbox"
                      checked={fxConfig.showHiddenDivergences !== false}
                      onChange={(e) => onUpdate({ showHiddenDivergences: e.target.checked })}
                    />
                  </label>
                  <label className="flex items-center justify-between text-slate-300">
                    <span>Mirror Lines on Price</span>
                    <input
                      type="checkbox"
                      checked={Boolean(fxConfig.showPriceDivLines)}
                      onChange={(e) => onUpdate({ showPriceDivLines: e.target.checked })}
                    />
                  </label>
                </div>
              </>
            )}
            {indicatorId === "adxDmi" && (
              <div className="flex items-center justify-between gap-2">
                <span className="text-slate-300">ADX / DI Length</span>
                <LengthStepper
                  min={5}
                  max={50}
                  ariaLabel="ADX Length"
                  value={adxDraft}
                  onChange={(v) => {
                    setAdxDraft(v);
                    schedulePatch({
                      adxPeriod: clampInt(v, 5, 50, fxConfig.adxPeriod),
                    });
                  }}
                />
              </div>
            )}
            {indicatorId === "atr" && (
              <div className="flex items-center justify-between gap-2">
                <span className="text-slate-300">ATR Length</span>
                <LengthStepper
                  min={2}
                  max={50}
                  ariaLabel="ATR Length"
                  value={atrDraft}
                  onChange={(v) => {
                    setAtrDraft(v);
                    schedulePatch({
                      atrPeriod: clampInt(v, 2, 50, fxConfig.atrPeriod ?? 5),
                    });
                  }}
                />
              </div>
            )}
            {(indicatorId === "ema200" ||
              indicatorId === "volume" ||
              indicatorId === "candlePatterns") && (
              <p className="text-[11px] text-slate-400">
                Chart display overlay only. Toggle visibility via the eye icon.
              </p>
            )}
          </div>
        ) : (
          <div className="space-y-3">
            {meta.styleTargets.length === 0 ? (
              <p className="text-[11px] text-slate-400">
                Uses directional candle colors automatically.
              </p>
            ) : (
              meta.styleTargets.map((target) => {
                const st = getIndicatorStyle(fxConfig, target.key);
                return (
                  <div key={target.key} className="space-y-1.5 border-b border-[#1E2430] pb-2.5 last:border-b-0 last:pb-0">
                    <div className="flex items-center justify-between">
                      <span className="font-medium text-slate-200">{target.label}</span>
                      <div className="flex items-center gap-1.5">
                        <input
                          type="color"
                          aria-label={`${target.label} color`}
                          data-testid={`style-color-${target.key}`}
                          value={st.color}
                          onChange={(e) => applyStyle(target.key, { color: e.target.value })}
                          className="h-5 w-6 cursor-pointer rounded border border-[#2A3142] bg-transparent p-0"
                        />
                        {target.hasWidth && (
                          <div className="inline-flex overflow-hidden rounded border border-[#2A3142]">
                            {([1, 2, 3] as const).map((w) => (
                              <button
                                key={w}
                                type="button"
                                aria-label={`${target.label} width ${w}px`}
                                data-testid={`style-width-${target.key}-${w}`}
                                onClick={() => applyStyle(target.key, { lineWidth: w })}
                                className={`px-1.5 py-0.5 text-[10px] font-medium ${
                                  st.lineWidth === w
                                    ? "bg-cyan-500/25 text-cyan-200"
                                    : "bg-[#0B0F17] text-slate-400 hover:text-slate-200"
                                }`}
                              >
                                {w}px
                              </button>
                            ))}
                          </div>
                        )}
                      </div>
                    </div>
                    <div className="flex items-center gap-1">
                      {INDICATOR_SWATCHES.map((hex) => (
                        <button
                          key={hex}
                          type="button"
                          aria-label={`Set ${target.label} color ${hex}`}
                          onClick={() => applyStyle(target.key, { color: hex })}
                          className={`h-4 w-4 rounded-sm border ${
                            st.color.toUpperCase() === hex.toUpperCase()
                              ? "border-white ring-1 ring-cyan-400"
                              : "border-[#2A3142]"
                          }`}
                          style={{ backgroundColor: hex }}
                        />
                      ))}
                    </div>
                  </div>
                );
              })
            )}
          </div>
        )}
      </div>

      <div className="flex flex-wrap items-center justify-between gap-1.5 border-t border-[#1E2430] px-3 py-2">
        <div className="flex items-center gap-1">
          {onHide && (
            <button
              type="button"
              onClick={onHide}
              data-testid={`popover-hide-${indicatorId}`}
              className="rounded border border-[#2A3142] px-2 py-1 text-[10px] font-medium text-slate-300 hover:border-amber-400/60 hover:text-amber-200"
            >
              Hide
            </button>
          )}
          {onRemove && (
            <button
              type="button"
              onClick={() => {
                onRemove();
                onClose();
              }}
              data-testid={`popover-remove-${indicatorId}`}
              className="rounded border border-[#2A3142] px-2 py-1 text-[10px] font-medium text-rose-300 hover:border-rose-500/60 hover:bg-rose-500/10"
            >
              Remove
            </button>
          )}
          <button
            type="button"
            onClick={handleResetIndicator}
            data-testid={`popover-reset-${indicatorId}`}
            className="inline-flex items-center gap-1 rounded border border-[#2A3142] px-2 py-1 text-[10px] text-slate-300 hover:border-slate-500 hover:text-white"
          >
            <RotateCcw className="h-3 w-3" />
            Reset
          </button>
        </div>
        <span className="text-[10px] text-slate-500">Chart only</span>
      </div>
    </div>
  );
}
