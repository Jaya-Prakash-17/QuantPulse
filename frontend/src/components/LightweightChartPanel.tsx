import { useEffect, useMemo, useRef, useState } from "react";
import { ChevronDown, ChevronUp, Eye, EyeOff, Settings2, Trash2, X } from "lucide-react";
import {
  CandlestickSeries,
  ColorType,
  HistogramSeries,
  LineSeries,
  LineStyle,
  createChart,
  createSeriesMarkers,
} from "lightweight-charts";
import type {
  IChartApi,
  IPriceLine,
  ISeriesApi,
  ISeriesMarkersPluginApi,
  SeriesMarker,
  Time,
  UTCTimestamp,
} from "lightweight-charts";

import { formatTriggerDateMeta } from "../constants/styles";
import { DEFAULT_CHART_FX } from "../store/useQuantStore";
import type {
  ChartCandleMarker,
  ChartCandlePoint,
  ChartDrawingRecord,
  ChartFxConfig,
  ChartRsiDivergenceEvent,
  DrawingToolId,
} from "../types/api";
import {
  AutoScalePill,
  ChartZoomControls,
  JumpToLatestButton,
  resetChartView,
  zoomChartLogicalRange,
} from "./ChartZoomControls";
import {
  IndicatorSettingsPopover,
  getIndicatorStyle,
  type EditableIndicatorId,
} from "./IndicatorSettingsPopover";
import {
  DEFAULT_DRAWING_COLOR,
  findContainingBarTime,
  generateDrawingId,
  snapToOhlc,
} from "./chartDrawingsModel";
import {
  DrawingOverlayPrimitive,
  PriceDivergencePrimitive,
  RsiBandShadePrimitive,
  RsiDivergencePrimitive,
} from "./chartPrimitives";

export interface ChartPriceLevels {
  entryPrice?: number | null;
  stopLoss?: number | null;
  lot1Target?: number | null;
  breakevenTrail?: number | null;
  direction?: "LONG" | "SHORT" | string;
}

export interface SyncedVisibleRange {
  from: number;
  to: number;
  seq: number;
}

interface LightweightChartPanelProps {
  candles: ChartCandlePoint[];
  candleMarkers?: ChartCandleMarker[];
  rsiDivergences?: ChartRsiDivergenceEvent[];
  multiPane?: boolean;
  pane2Indicator?: "obv" | "adx14";
  levels?: ChartPriceLevels;
  height?: number;
  obvState?: string;
  isLoading?: boolean;
  fxConfig?: ChartFxConfig;
  onUpdateFx?: (patch: Partial<ChartFxConfig>) => void;
  // Pro Charts Upgrade optional props (backwards compatible)
  compactMode?: boolean;
  drawings?: ChartDrawingRecord[];
  drawingsVisible?: boolean;
  activeTool?: DrawingToolId;
  magnetEnabled?: boolean;
  selectedDrawingId?: string | null;
  onSelectDrawing?: (id: string | null) => void;
  onCommitDrawing?: (drawing: ChartDrawingRecord) => void;
  onUpdateDrawing?: (drawing: ChartDrawingRecord) => void;
  onToggleDrawingsVisible?: () => void;
  onClearDrawings?: () => void;
  onToolAutoReset?: () => void;
  onPreviewRrSize?: (
    entry: number,
    stop: number,
    direction: "LONG" | "SHORT",
  ) => Promise<string | null>;
  replayActive?: boolean;
  replayCutMode?: boolean;
  onSelectReplayCut?: (candle: ChartCandlePoint) => void;
  syncedCrosshairTime?: number | null;
  onLocalCrosshairTime?: (timeSec: number | null) => void;
  syncedVisibleRange?: SyncedVisibleRange | null;
  onLocalVisibleRange?: (fromSec: number, toSec: number) => void;
  onRegisterScreenshot?: (getter: (() => HTMLCanvasElement | null) | null) => void;
}

interface ChartSeriesBundle {
  candles: ISeriesApi<"Candlestick">;
  volume: ISeriesApi<"Histogram">;
  ema20: ISeriesApi<"Line">;
  ema50: ISeriesApi<"Line">;
  ema200: ISeriesApi<"Line">;
  sma20: ISeriesApi<"Line">;
  bbUp: ISeriesApi<"Line">;
  bbLow: ISeriesApi<"Line">;
  rsi: ISeriesApi<"Line"> | null;
  rsiMa: ISeriesApi<"Line"> | null;
  rsi14: ISeriesApi<"Line"> | null;
  adx: ISeriesApi<"Line"> | null;
  plusDi: ISeriesApi<"Line"> | null;
  minusDi: ISeriesApi<"Line"> | null;
  obv: ISeriesApi<"Line"> | null;
  atr: ISeriesApi<"Line"> | null;
  stoch: ISeriesApi<"Line"> | null;
}

interface LegendChipProps {
  label: string;
  valueText?: string;
  color: string;
  visible: boolean;
  editableId?: EditableIndicatorId;
  interactive: boolean;
  onToggle?: () => void;
  onOpenSettings?: () => void;
  onRemove?: () => void;
}

function LegendChip({
  label,
  valueText,
  color,
  visible,
  editableId,
  interactive,
  onToggle,
  onOpenSettings,
  onRemove,
}: LegendChipProps) {
  return (
    <span
      className={`pointer-events-auto inline-flex items-center gap-1 rounded border px-1.5 py-0.5 transition-colors ${
        visible
          ? "border-[#1E2430] bg-[#0E131D]/90"
          : "border-[#1E2430]/70 bg-[#0B0F17]/60 opacity-55 line-through"
      }`}
    >
      <span
        className="h-1.5 w-1.5 shrink-0 rounded-full"
        style={{ backgroundColor: color }}
        aria-hidden="true"
      />
      {interactive && onOpenSettings && editableId ? (
        <button
          type="button"
          onClick={onOpenSettings}
          data-testid={`legend-open-${editableId}`}
          className="inline-flex items-center gap-1 hover:underline focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-cyan-400"
          style={{ color }}
        >
          <span>{label}</span>
          {valueText && <span className="tabular-mono">{valueText}</span>}
        </button>
      ) : (
        <span className="inline-flex items-center gap-1" style={{ color }}>
          <span>{label}</span>
          {valueText && <span className="tabular-mono">{valueText}</span>}
        </span>
      )}
      {interactive && onToggle && (
        <button
          type="button"
          onClick={onToggle}
          aria-label={`${visible ? "Hide" : "Show"} ${label}`}
          data-testid={`legend-eye-${editableId ?? label}`}
          className="rounded p-0.5 text-slate-400 hover:bg-[#1E2430] hover:text-white focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-cyan-400"
        >
          {visible ? <Eye className="h-3 w-3" /> : <EyeOff className="h-3 w-3" />}
        </button>
      )}
      {interactive && onOpenSettings && editableId && (
        <button
          type="button"
          onClick={onOpenSettings}
          aria-label={`${label} settings`}
          data-testid={`legend-gear-${editableId}`}
          className="rounded p-0.5 text-slate-400 hover:bg-[#1E2430] hover:text-white focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-cyan-400"
        >
          <Settings2 className="h-3 w-3" />
        </button>
      )}
      {interactive && onRemove && editableId && (
        <button
          type="button"
          onClick={onRemove}
          aria-label={`Remove ${label}`}
          data-testid={`legend-remove-${editableId}`}
          className="rounded p-0.5 text-slate-500 hover:bg-rose-500/20 hover:text-rose-300 focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-rose-400"
        >
          <X className="h-3 w-3" />
        </button>
      )}
    </span>
  );
}

function canCreate2dCanvas(): boolean {
  try {
    const canvas = document.createElement("canvas");
    return Boolean(canvas && typeof canvas.getContext === "function" && canvas.getContext("2d"));
  } catch {
    return false;
  }
}

function fmtLegend(v: number | null | undefined, digits = 2): string {
  if (v === null || v === undefined || Number.isNaN(v)) return "--";
  return v.toLocaleString("en-IN", {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  });
}

export function LightweightChartPanel({
  candles,
  candleMarkers = [],
  rsiDivergences = [],
  multiPane = false,
  pane2Indicator = "obv",
  levels,
  height = 520,
  obvState = "CLOSED",
  isLoading = false,
  fxConfig = DEFAULT_CHART_FX,
  onUpdateFx,
  compactMode = false,
  drawings = [],
  drawingsVisible = true,
  activeTool = "cursor",
  magnetEnabled = true,
  selectedDrawingId = null,
  onSelectDrawing,
  onCommitDrawing,
  onUpdateDrawing,
  onToggleDrawingsVisible,
  onClearDrawings,
  onToolAutoReset,
  onPreviewRrSize,
  replayActive = false,
  replayCutMode = false,
  onSelectReplayCut,
  syncedCrosshairTime = null,
  onLocalCrosshairTime,
  syncedVisibleRange = null,
  onLocalVisibleRange,
  onRegisterScreenshot,
}: LightweightChartPanelProps) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const chartRef = useRef<IChartApi | null>(null);
  const seriesRef = useRef<ChartSeriesBundle | null>(null);
  const priceLinesRef = useRef<IPriceLine[]>([]);
  const candleMarkersApiRef = useRef<ISeriesMarkersPluginApi<Time> | null>(null);
  const rsiBandPrimRef = useRef<RsiBandShadePrimitive | null>(null);
  const rsiDivPrimRef = useRef<RsiDivergencePrimitive | null>(null);
  const priceDivPrimRef = useRef<PriceDivergencePrimitive | null>(null);
  const drawingPrimRef = useRef<DrawingOverlayPrimitive | null>(null);
  const lastFitKeyRef = useRef<string>("");
  const candlesByTimeRef = useRef<Map<number, ChartCandlePoint>>(new Map());
  const candlesListRef = useRef<ChartCandlePoint[]>([]);
  const isApplyingSyncCrosshairRef = useRef(false);
  const isApplyingSyncRangeRef = useRef(false);
  const lastAppliedRangeRef = useRef<{ from: number; to: number } | null>(null);
  const syncRangeRafRef = useRef<number | null>(null);
  const onLocalCrosshairRef = useRef(onLocalCrosshairTime);
  const onLocalRangeRef = useRef(onLocalVisibleRange);
  const onRegisterScreenshotRef = useRef(onRegisterScreenshot);
  const drawingsRef = useRef(drawings);
  const magnetEnabledRef = useRef(magnetEnabled);
  const onSelectDrawingRef = useRef(onSelectDrawing);
  const onUpdateDrawingRef = useRef(onUpdateDrawing);
  const textCommittedRef = useRef(false);
  const textEscapedRef = useRef(false);
  const isPriceAxisDragRef = useRef(false);
  onLocalCrosshairRef.current = onLocalCrosshairTime;
  onLocalRangeRef.current = onLocalVisibleRange;
  onRegisterScreenshotRef.current = onRegisterScreenshot;
  drawingsRef.current = drawings;
  magnetEnabledRef.current = magnetEnabled;
  onSelectDrawingRef.current = onSelectDrawing;
  onUpdateDrawingRef.current = onUpdateDrawing;

  const [canvasUnavailable, setCanvasUnavailable] = useState(false);
  const [hoveredCandle, setHoveredCandle] = useState<ChartCandlePoint | null>(null);
  const [openSettingsId, setOpenSettingsId] = useState<EditableIndicatorId | null>(null);
  const [legendCollapsed, setLegendCollapsed] = useState(false);
  const [isPannedLeft, setIsPannedLeft] = useState(false);
  const [isManualYScale, setIsManualYScale] = useState(false);
  const [draftDrawing, setDraftDrawing] = useState<ChartDrawingRecord | null>(null);
  const [cutGuideX, setCutGuideX] = useState<number | null>(null);
  const [textInput, setTextInput] = useState<{
    x: number;
    y: number;
    containerWidth: number;
    anchor: { time: number; price: number };
    value: string;
  } | null>(null);
  const [sizePreviewMsg, setSizePreviewMsg] = useState<string | null>(null);
  const dragRef = useRef<{
    drawing: ChartDrawingRecord;
    handleIndex: number;
    preview: ChartDrawingRecord;
    moved: boolean;
  } | null>(null);

  const hasCandles = candles.length > 0;

  const candleMap = useMemo(() => {
    const m = new Map<number, ChartCandlePoint>();
    for (const c of candles) {
      m.set(c.time, c);
    }
    return m;
  }, [candles]);

  useEffect(() => {
    candlesByTimeRef.current = candleMap;
    candlesListRef.current = candles;
    setHoveredCandle(candles.length > 0 ? candles[candles.length - 1] : null);
  }, [candleMap, candles]);

  useEffect(() => {
    setSizePreviewMsg(null);
  }, [selectedDrawingId]);

  // Lifecycle Effect 1: Create single persistent IChartApi & ResizeObserver per container lifecycle
  useEffect(() => {
    const el = containerRef.current;
    if (!el || !hasCandles) {
      return;
    }
    if (!canCreate2dCanvas()) {
      setCanvasUnavailable(true);
      return;
    }
    setCanvasUnavailable(false);

    // Ensure clean DOM container with zero stale canvases before mounting chart
    el.innerHTML = "";

    const chart = createChart(el, {
      autoSize: true,
      height,
      layout: {
        background: { type: ColorType.Solid, color: "#0B0F17" },
        textColor: "#94A3B8",
        fontFamily: '"JetBrains Mono", Consolas, ui-monospace, monospace',
        fontSize: 11,
        attributionLogo: true, // UI-002 / SRC-11: Required Apache 2.0 attribution logo
        panes: {
          enableResize: true,
          separatorColor: "#1E2430",
          separatorHoverColor: "rgba(6, 182, 212, 0.35)",
        },
      },
      grid: {
        vertLines: { color: "#151B26" },
        horzLines: { color: "#151B26" },
      },
      crosshair: {
        vertLine: { color: "#334155", labelBackgroundColor: "#1E293B" },
        horzLine: { color: "#334155", labelBackgroundColor: "#1E293B" },
      },
      rightPriceScale: { borderColor: "#1E2430" },
      timeScale: { borderColor: "#1E2430", timeVisible: true },
    });

    const candleSeries = chart.addSeries(
      CandlestickSeries,
      {
        upColor: "#10B981",
        downColor: "#EF4444",
        borderUpColor: "#10B981",
        borderDownColor: "#EF4444",
        wickUpColor: "#10B981",
        wickDownColor: "#EF4444",
      },
      0,
    );

    const volumeSeries = chart.addSeries(
      HistogramSeries,
      {
        priceFormat: { type: "volume" },
        priceScaleId: "vol",
        lastValueVisible: false,
        priceLineVisible: false,
      },
      0,
    );
    chart.priceScale("vol", 0).applyOptions({
      scaleMargins: { top: 0.82, bottom: 0.0 },
    });

    const ema20Series = chart.addSeries(
      LineSeries,
      { color: "#06B6D4", lineWidth: 2, priceLineVisible: false, lastValueVisible: false },
      0,
    );
    const ema50Series = chart.addSeries(
      LineSeries,
      { color: "#F59E0B", lineWidth: 2, priceLineVisible: false, lastValueVisible: false },
      0,
    );
    const ema200Series = chart.addSeries(
      LineSeries,
      {
        color: "#A855F7",
        lineWidth: 2,
        priceLineVisible: false,
        lastValueVisible: false,
        visible: false,
      },
      0,
    );
    const sma20Series = chart.addSeries(
      LineSeries,
      {
        color: "#E2E8F0",
        lineWidth: 1,
        lineStyle: LineStyle.Dotted,
        priceLineVisible: false,
        lastValueVisible: false,
        visible: false,
      },
      0,
    );
    const bbUpSeries = chart.addSeries(
      LineSeries,
      {
        color: "#64748B",
        lineWidth: 1,
        lineStyle: LineStyle.Dashed,
        priceLineVisible: false,
        lastValueVisible: false,
      },
      0,
    );
    const bbLowSeries = chart.addSeries(
      LineSeries,
      {
        color: "#64748B",
        lineWidth: 1,
        lineStyle: LineStyle.Dashed,
        priceLineVisible: false,
        lastValueVisible: false,
      },
      0,
    );

    let rsiSeries: ISeriesApi<"Line"> | null = null;
    let rsiMaSeries: ISeriesApi<"Line"> | null = null;
    let rsi14Series: ISeriesApi<"Line"> | null = null;
    let adxSeries: ISeriesApi<"Line"> | null = null;
    let plusDiSeries: ISeriesApi<"Line"> | null = null;
    let minusDiSeries: ISeriesApi<"Line"> | null = null;
    let obvSeries: ISeriesApi<"Line"> | null = null;
    let atrSeries: ISeriesApi<"Line"> | null = null;
    let stochSeries: ISeriesApi<"Line"> | null = null;
    let rsiBandPrim: RsiBandShadePrimitive | null = null;
    let rsiDivPrim: RsiDivergencePrimitive | null = null;
    const priceDivPrim = new PriceDivergencePrimitive();
    const drawingPrim = new DrawingOverlayPrimitive();
    candleSeries.attachPrimitive(priceDivPrim);
    candleSeries.attachPrimitive(drawingPrim);

    if (multiPane) {
      rsiSeries = chart.addSeries(
        LineSeries,
        { color: "#A855F7", lineWidth: 2, priceLineVisible: false },
        1,
      );
      rsiMaSeries = chart.addSeries(
        LineSeries,
        {
          color: "#EAB308",
          lineWidth: 1,
          priceLineVisible: false,
          lastValueVisible: false,
        },
        1,
      );
      rsiBandPrim = new RsiBandShadePrimitive();
      rsiDivPrim = new RsiDivergencePrimitive();
      rsiSeries.attachPrimitive(rsiBandPrim);
      rsiSeries.attachPrimitive(rsiDivPrim);

      rsi14Series = chart.addSeries(
        LineSeries,
        {
          color: "#94A3B8",
          lineWidth: 1,
          lineStyle: LineStyle.Dotted,
          priceLineVisible: false,
          lastValueVisible: false,
          visible: false,
        },
        1,
      );
      stochSeries = chart.addSeries(
        LineSeries,
        { color: "#38BDF8", lineWidth: 1, priceLineVisible: false, visible: false },
        1,
      );

      adxSeries = chart.addSeries(
        LineSeries,
        { color: "#F59E0B", lineWidth: 2, priceLineVisible: false },
        2,
      );
      plusDiSeries = chart.addSeries(
        LineSeries,
        { color: "#10B981", lineWidth: 1, priceLineVisible: false },
        2,
      );
      minusDiSeries = chart.addSeries(
        LineSeries,
        { color: "#EF4444", lineWidth: 1, priceLineVisible: false },
        2,
      );
      adxSeries.createPriceLine({
        price: 25,
        color: "#94A3B8",
        lineWidth: 1,
        lineStyle: LineStyle.Dashed,
        axisLabelVisible: true,
        title: "25",
      });
      adxSeries.createPriceLine({
        price: 20,
        color: "#475569",
        lineWidth: 1,
        lineStyle: LineStyle.Dashed,
        axisLabelVisible: true,
        title: "20",
      });

      obvSeries = chart.addSeries(
        LineSeries,
        { color: "#06B6D4", lineWidth: 2, priceLineVisible: false, visible: false },
        2,
      );
      atrSeries = chart.addSeries(
        LineSeries,
        { color: "#38BDF8", lineWidth: 1, priceLineVisible: false, visible: false },
        2,
      );
    }

    chartRef.current = chart;
    candleMarkersApiRef.current = createSeriesMarkers(candleSeries, []);
    rsiBandPrimRef.current = rsiBandPrim;
    rsiDivPrimRef.current = rsiDivPrim;
    priceDivPrimRef.current = priceDivPrim;
    drawingPrimRef.current = drawingPrim;
    lastFitKeyRef.current = "";
    onRegisterScreenshotRef.current?.(() => {
      try {
        return chartRef.current?.takeScreenshot() ?? null;
      } catch {
        return null;
      }
    });
    seriesRef.current = {
      candles: candleSeries,
      volume: volumeSeries,
      ema20: ema20Series,
      ema50: ema50Series,
      ema200: ema200Series,
      sma20: sma20Series,
      bbUp: bbUpSeries,
      bbLow: bbLowSeries,
      rsi: rsiSeries,
      rsiMa: rsiMaSeries,
      rsi14: rsi14Series,
      adx: adxSeries,
      plusDi: plusDiSeries,
      minusDi: minusDiSeries,
      obv: obvSeries,
      atr: atrSeries,
      stoch: stochSeries,
    };
    priceLinesRef.current = [];

    const onCrosshair = (param: { time?: unknown }) => {
      if (typeof param.time === "number") {
        const hit = candlesByTimeRef.current.get(param.time);
        if (hit) {
          setHoveredCandle(hit);
          if (!isApplyingSyncCrosshairRef.current) {
            onLocalCrosshairRef.current?.(param.time);
          }
          return;
        }
      }
      const vals = Array.from(candlesByTimeRef.current.values());
      setHoveredCandle(vals.length > 0 ? vals[vals.length - 1] : null);
      if (!isApplyingSyncCrosshairRef.current) {
        onLocalCrosshairRef.current?.(null);
      }
    };
    chart.subscribeCrosshairMove(onCrosshair);

    const onLogicalRange = (range: { from: number; to: number } | null) => {
      const len = candlesListRef.current.length;
      if (range && len > 0) {
        setIsPannedLeft(range.to < len - 3);
      } else {
        setIsPannedLeft(false);
      }
      if (!isApplyingSyncRangeRef.current && range) {
        try {
          const vis = chart.timeScale().getVisibleRange();
          if (vis && typeof vis.from === "number" && typeof vis.to === "number") {
            const last = lastAppliedRangeRef.current;
            if (
              !last ||
              Math.abs(last.from - vis.from) > 1e-6 ||
              Math.abs(last.to - vis.to) > 1e-6
            ) {
              lastAppliedRangeRef.current = { from: vis.from, to: vis.to };
              onLocalRangeRef.current?.(vis.from, vis.to);
            }
          }
        } catch {
          // Ignore transient range conversion errors during data reload
        }
      }
    };
    chart.timeScale().subscribeVisibleLogicalRangeChange(onLogicalRange);

    let observer: ResizeObserver | null = null;
    if (typeof ResizeObserver !== "undefined") {
      observer = new ResizeObserver((entries) => {
        const rect = entries[0]?.contentRect;
        if (rect && rect.width > 0 && chartRef.current) {
          try {
            chartRef.current.applyOptions({ width: Math.floor(rect.width) });
          } catch {
            // Ignore resize during unmount
          }
        }
      });
      observer.observe(el);
    }

    return () => {
      observer?.disconnect();
      onRegisterScreenshotRef.current?.(null);
      try {
        chart.unsubscribeCrosshairMove(onCrosshair);
        chart.timeScale().unsubscribeVisibleLogicalRangeChange(onLogicalRange);
      } catch {
        // Ignore teardown race
      }
      seriesRef.current = null;
      candleMarkersApiRef.current = null;
      rsiBandPrimRef.current = null;
      rsiDivPrimRef.current = null;
      priceDivPrimRef.current = null;
      drawingPrimRef.current = null;
      lastFitKeyRef.current = "";
      priceLinesRef.current = [];
      chartRef.current = null;
      chart.remove();
    };
  }, [hasCandles, height, multiPane]);

  // Cross-box synced crosshair (loop-proof with isApplyingSyncCrosshairRef)
  useEffect(() => {
    const chart = chartRef.current;
    const series = seriesRef.current?.candles;
    if (!chart || !series || candles.length === 0) return;
    isApplyingSyncCrosshairRef.current = true;
    try {
      if (syncedCrosshairTime === null || syncedCrosshairTime === undefined) {
        chart.clearCrosshairPosition();
      } else {
        const mapped = findContainingBarTime(candles, syncedCrosshairTime);
        if (mapped !== null) {
          const hit = candleMap.get(mapped);
          if (hit) {
            setHoveredCandle(hit);
            chart.setCrosshairPosition(hit.close, mapped as UTCTimestamp, series);
          }
        }
      }
    } catch {
      // Ignore sync errors during unmount/layout swap
    } finally {
      queueMicrotask(() => {
        isApplyingSyncCrosshairRef.current = false;
      });
    }
  }, [syncedCrosshairTime, candles, candleMap]);

  // Cross-box synced visible date range (loop-proof with rAF guard + equality check)
  useEffect(() => {
    const chart = chartRef.current;
    if (!chart || !syncedVisibleRange || candles.length === 0) return;
    const last = lastAppliedRangeRef.current;
    if (
      last &&
      Math.abs(last.from - syncedVisibleRange.from) <= 1e-6 &&
      Math.abs(last.to - syncedVisibleRange.to) <= 1e-6
    ) {
      return;
    }
    if (syncRangeRafRef.current !== null && typeof cancelAnimationFrame === "function") {
      cancelAnimationFrame(syncRangeRafRef.current);
      syncRangeRafRef.current = null;
    }
    isApplyingSyncRangeRef.current = true;
    lastAppliedRangeRef.current = {
      from: syncedVisibleRange.from,
      to: syncedVisibleRange.to,
    };
    try {
      chart.timeScale().setVisibleRange({
        from: syncedVisibleRange.from as UTCTimestamp,
        to: syncedVisibleRange.to as UTCTimestamp,
      });
    } catch {
      // Ignore out-of-range sync on sparse HTF series
    }
    const clearFlag = () => {
      isApplyingSyncRangeRef.current = false;
      syncRangeRafRef.current = null;
    };
    if (typeof requestAnimationFrame === "function") {
      syncRangeRafRef.current = requestAnimationFrame(clearFlag);
    } else {
      queueMicrotask(clearFlag);
    }
    return () => {
      if (syncRangeRafRef.current !== null && typeof cancelAnimationFrame === "function") {
        cancelAnimationFrame(syncRangeRafRef.current);
        syncRangeRafRef.current = null;
      }
    };
  }, [syncedVisibleRange, candles.length]);

  // Right price-axis manual scaling detector (never triggers on horizontal wheel zoom)
  useEffect(() => {
    const el = containerRef.current;
    if (!el || !hasCandles) return;

    const getRightAxisWidth = (): number => {
      try {
        const w = chartRef.current?.priceScale("right").width();
        return typeof w === "number" && w > 16 ? w : 72;
      } catch {
        return 72;
      }
    };

    const syncAutoScaleFlag = () => {
      try {
        const opts = chartRef.current?.priceScale("right").options();
        if (opts && opts.autoScale === false) {
          setIsManualYScale(true);
        }
      } catch {
        // Ignore teardown race
      }
    };

    const onAxisDown = (ev: PointerEvent) => {
      const rect = el.getBoundingClientRect();
      if (ev.clientX - rect.left >= rect.width - getRightAxisWidth()) {
        isPriceAxisDragRef.current = true;
      }
    };

    const onAxisMove = () => {
      if (isPriceAxisDragRef.current) {
        syncAutoScaleFlag();
      }
    };

    const onAxisUp = () => {
      if (isPriceAxisDragRef.current) {
        syncAutoScaleFlag();
        isPriceAxisDragRef.current = false;
      }
    };

    const onAxisWheel = (ev: WheelEvent) => {
      const rect = el.getBoundingClientRect();
      if (ev.clientX - rect.left >= rect.width - getRightAxisWidth()) {
        queueMicrotask(syncAutoScaleFlag);
      }
    };

    el.addEventListener("pointerdown", onAxisDown, true);
    window.addEventListener("pointermove", onAxisMove, true);
    window.addEventListener("pointerup", onAxisUp, true);
    el.addEventListener("wheel", onAxisWheel, { passive: true });
    return () => {
      el.removeEventListener("pointerdown", onAxisDown, true);
      window.removeEventListener("pointermove", onAxisMove, true);
      window.removeEventListener("pointerup", onAxisUp, true);
      el.removeEventListener("wheel", onAxisWheel);
    };
  }, [hasCandles]);

  // Sync DrawingOverlayPrimitive state (cross-TF anchors + draft + selected handle)
  useEffect(() => {
    drawingPrimRef.current?.setOptions({
      visible: drawingsVisible,
      drawings,
      draft: draftDrawing,
      selectedId: selectedDrawingId,
      candles,
    });
  }, [drawingsVisible, drawings, draftDrawing, selectedDrawingId, candles]);

  // Cursor-mode selection & 60fps handle dragging (single Undo commit on pointerup)
  useEffect(() => {
    const el = containerRef.current;
    if (!el || activeTool !== "cursor" || replayCutMode || !drawingsVisible) return;

    const onDown = (ev: PointerEvent) => {
      if (ev.button !== 0 || drawingsRef.current.length === 0) return;
      const rect = el.getBoundingClientRect();
      const px = ev.clientX - rect.left;
      const py = ev.clientY - rect.top;
      const hit = drawingPrimRef.current?.hitTestDrawing(px, py) ?? null;
      if (!hit) {
        onSelectDrawingRef.current?.(null);
        return;
      }
      onSelectDrawingRef.current?.(hit.id);
      if (hit.handleIndex !== null) {
        const found = drawingsRef.current.find((d) => d.id === hit.id);
        if (found) {
          ev.stopPropagation();
          ev.preventDefault();
          dragRef.current = {
            drawing: found,
            handleIndex: hit.handleIndex,
            preview: found,
            moved: false,
          };
        }
      }
    };

    const onMove = (ev: PointerEvent) => {
      const drag = dragRef.current;
      if (!drag) return;
      const chart = chartRef.current;
      const series = seriesRef.current?.candles;
      const list = candlesListRef.current;
      if (!chart || !series || list.length === 0) return;
      const rect = el.getBoundingClientRect();
      const x = Math.max(0, Math.min(rect.width, ev.clientX - rect.left));
      const y = Math.max(0, Math.min(rect.height, ev.clientY - rect.top));
      const rawPrice = series.coordinateToPrice(y);
      if (rawPrice === null || !Number.isFinite(rawPrice)) return;
      const rawLogical = chart.timeScale().coordinateToLogical(x);
      let candle: ChartCandlePoint | null = null;
      if (rawLogical !== null && Number.isFinite(rawLogical)) {
        const idx = Math.max(0, Math.min(list.length - 1, Math.round(rawLogical)));
        candle = list[idx] ?? null;
      }
      const nextTime = candle ? candle.time : list[list.length - 1].time;
      const nextPrice = magnetEnabledRef.current
        ? snapToOhlc(rawPrice, candle)
        : Math.round(rawPrice * 20) / 20;
      ev.stopPropagation();
      ev.preventDefault();

      let nextPreview: ChartDrawingRecord;
      if (
        drag.handleIndex === 2 &&
        (drag.drawing.type === "long_pos" || drag.drawing.type === "short_pos")
      ) {
        if (drag.preview.targetPrice === nextPrice) return;
        nextPreview = { ...drag.drawing, targetPrice: nextPrice };
      } else {
        const curAnchor = drag.preview.anchors[drag.handleIndex];
        if (curAnchor && curAnchor.time === nextTime && curAnchor.price === nextPrice) return;
        const nextAnchors = drag.drawing.anchors.map((a, idx) =>
          idx === drag.handleIndex ? { time: nextTime, price: nextPrice } : a,
        );
        nextPreview = { ...drag.drawing, anchors: nextAnchors };
      }
      drag.preview = nextPreview;
      drag.moved = true;
      drawingPrimRef.current?.setOptions({
        visible: true,
        drawings: drawingsRef.current.map((d) => (d.id === nextPreview.id ? nextPreview : d)),
        draft: null,
        selectedId: nextPreview.id,
        candles: list,
      });
    };

    const onUp = () => {
      const drag = dragRef.current;
      dragRef.current = null;
      if (drag && drag.moved) {
        onUpdateDrawingRef.current?.(drag.preview);
      }
    };

    el.addEventListener("pointerdown", onDown, true);
    window.addEventListener("pointermove", onMove, true);
    window.addEventListener("pointerup", onUp, true);
    return () => {
      el.removeEventListener("pointerdown", onDown, true);
      window.removeEventListener("pointermove", onMove, true);
      window.removeEventListener("pointerup", onUp, true);
    };
  }, [activeTool, replayCutMode, drawingsVisible]);

  const rsiPoints = useMemo(
    () =>
      fxConfig.rsi
        ? candles
            .filter((c): c is ChartCandlePoint & { rsi5: number } => c.rsi5 !== null)
            .map((c) => ({ time: c.time, value: c.rsi5 }))
        : [],
    [candles, fxConfig.rsi],
  );

  const filteredDivs = useMemo(() => {
    if (candles.length === 0) return [];
    const minT = candles[0].time;
    const maxT = candles[candles.length - 1].time;
    return rsiDivergences.filter(
      (ev) => ev.start_time >= minT && ev.end_time <= maxT && ev.start_time < ev.end_time,
    );
  }, [candles, rsiDivergences]);

  // Lifecycle Effect 2: Synchronize series data, visibility toggles & trade price lines (no style churn)
  useEffect(() => {
    const bundle = seriesRef.current;
    const chart = chartRef.current;
    if (!bundle || !chart || candles.length === 0) return;

    bundle.candles.setData(
      candles.map((c) => ({
        time: c.time as UTCTimestamp,
        open: c.open,
        high: c.high,
        low: c.low,
        close: c.close,
      })),
    );

    const showVolume = fxConfig.volume !== false;
    bundle.volume.applyOptions({ visible: showVolume });
    bundle.volume.setData(
      showVolume
        ? candles
            .filter((c): c is ChartCandlePoint & { volume: number } => c.volume !== null)
            .map((c) => ({
              time: c.time as UTCTimestamp,
              value: c.volume,
              color:
                c.close >= c.open
                  ? "rgba(16, 185, 129, 0.28)"
                  : "rgba(239, 68, 68, 0.28)",
            }))
        : [],
    );

    bundle.ema20.applyOptions({ visible: fxConfig.ema20 });
    bundle.ema20.setData(
      fxConfig.ema20
        ? candles
            .filter((c): c is ChartCandlePoint & { ema20: number } => c.ema20 !== null)
            .map((c) => ({ time: c.time as UTCTimestamp, value: c.ema20 }))
        : [],
    );

    bundle.ema50.applyOptions({ visible: fxConfig.ema50 });
    bundle.ema50.setData(
      fxConfig.ema50
        ? candles
            .filter((c): c is ChartCandlePoint & { ema50: number } => c.ema50 !== null)
            .map((c) => ({ time: c.time as UTCTimestamp, value: c.ema50 }))
        : [],
    );

    bundle.ema200.applyOptions({ visible: fxConfig.ema200 });
    bundle.ema200.setData(
      fxConfig.ema200
        ? candles
            .filter(
              (c): c is ChartCandlePoint & { ema200: number } =>
                c.ema200 !== null && c.ema200 !== undefined,
            )
            .map((c) => ({ time: c.time as UTCTimestamp, value: c.ema200 }))
        : [],
    );

    bundle.sma20.applyOptions({ visible: fxConfig.sma20 });
    bundle.sma20.setData(
      fxConfig.sma20
        ? candles
            .filter(
              (c): c is ChartCandlePoint & { sma20: number } =>
                c.sma20 !== null && c.sma20 !== undefined,
            )
            .map((c) => ({ time: c.time as UTCTimestamp, value: c.sma20 }))
        : [],
    );

    bundle.bbUp.applyOptions({ visible: fxConfig.bbMod });
    bundle.bbLow.applyOptions({ visible: fxConfig.bbMod });
    bundle.bbUp.setData(
      fxConfig.bbMod
        ? candles
            .filter((c): c is ChartCandlePoint & { bb_upper: number } => c.bb_upper !== null)
            .map((c) => ({ time: c.time as UTCTimestamp, value: c.bb_upper }))
        : [],
    );
    bundle.bbLow.setData(
      fxConfig.bbMod
        ? candles
            .filter((c): c is ChartCandlePoint & { bb_lower: number } => c.bb_lower !== null)
            .map((c) => ({ time: c.time as UTCTimestamp, value: c.bb_lower }))
        : [],
    );

    // Replace price lines cleanly
    for (const oldLine of priceLinesRef.current) {
      try {
        bundle.candles.removePriceLine(oldLine);
      } catch {
        // Ignore stale price line
      }
    }
    const nextLines: IPriceLine[] = [];
    if (levels?.entryPrice) {
      nextLines.push(
        bundle.candles.createPriceLine({
          price: levels.entryPrice,
          color: "#06B6D4",
          lineWidth: 1,
          lineStyle: LineStyle.Dashed,
          axisLabelVisible: true,
          title: levels.direction === "SHORT" ? "Sell Stop" : "Buy Stop",
        }),
      );
    }
    if (levels?.stopLoss) {
      nextLines.push(
        bundle.candles.createPriceLine({
          price: levels.stopLoss,
          color: "#EF4444",
          lineWidth: 1,
          lineStyle: LineStyle.Dashed,
          axisLabelVisible: true,
          title: "Initial SL",
        }),
      );
    }
    if (levels?.lot1Target) {
      nextLines.push(
        bundle.candles.createPriceLine({
          price: levels.lot1Target,
          color: "#10B981",
          lineWidth: 1,
          lineStyle: LineStyle.Dotted,
          axisLabelVisible: true,
          title: "Lot 1 Target",
        }),
      );
    }
    if (levels?.breakevenTrail) {
      nextLines.push(
        bundle.candles.createPriceLine({
          price: levels.breakevenTrail,
          color: "#F59E0B",
          lineWidth: 1,
          lineStyle: LineStyle.Solid,
          axisLabelVisible: true,
          title: "Breakeven-Trailed",
        }),
      );
    }
    if (fxConfig.fib && candles.length >= 10) {
      const win = candles.slice(-60);
      let hi = -Infinity;
      let lo = Infinity;
      for (const b of win) {
        if (b.high > hi) hi = b.high;
        if (b.low < lo) lo = b.low;
      }
      const span = hi - lo;
      if (span > 0) {
        nextLines.push(
          bundle.candles.createPriceLine({
            price: hi - 0.382 * span,
            color: "#A855F7",
            lineWidth: 1,
            lineStyle: LineStyle.Dotted,
            axisLabelVisible: true,
            title: "Fib 38.2%",
          }),
          bundle.candles.createPriceLine({
            price: hi - 0.618 * span,
            color: "#F59E0B",
            lineWidth: 1,
            lineStyle: LineStyle.Dotted,
            axisLabelVisible: true,
            title: "Fib 61.8%",
          }),
        );
      }
    }
    priceLinesRef.current = nextLines;

    // Ranked candlestick pattern overlay markers (V2.2a Pillar 4 — compact non-overlapping codes)
    if (candleMarkersApiRef.current) {
      const showPatterns = fxConfig.candlePatterns !== false;
      if (showPatterns && candleMarkers.length > 0) {
        const shortTag: Record<string, string> = {
          MORNING_STAR: "MS",
          EVENING_STAR: "ES",
          BULLISH_ENGULFING: "BE",
          BEARISH_ENGULFING: "BR",
          DRAGONFLY_DOJI: "DD",
          GRAVESTONE_DOJI: "GD",
          HAMMER: "H",
          SHOOTING_STAR: "SS",
          PIERCING: "P",
          DARK_CLOUD: "DC",
          TWEEZER_BOTTOM: "TB",
          TWEEZER_TOP: "TT",
          BULLISH_MARUBOZU: "BM",
          BEARISH_MARUBOZU: "BM",
          DOJI_GAP_UP: "DG",
          DOJI_GAP_DOWN: "DG",
          BULLISH_HARAMI: "HR",
          BEARISH_HARAMI: "HR",
          INVERTED_HAMMER: "IH",
          HANGING_MAN: "HM",
        };
        const minT = candles[0].time;
        const maxT = candles[candles.length - 1].time;
        const pMarkers: SeriesMarker<Time>[] = candleMarkers
          .filter((m) => m.time >= minT && m.time <= maxT)
          .slice(-14)
          .sort((a, b) => a.time - b.time)
          .map((m) => ({
            time: m.time as UTCTimestamp,
            position: m.direction === "LONG" ? "belowBar" : "aboveBar",
            shape: m.direction === "LONG" ? "arrowUp" : "arrowDown",
            color: m.direction === "LONG" ? "#10B981" : "#EF4444",
            text: `T${m.tier} ${shortTag[m.tag] ?? m.tag.slice(0, 2)}`,
          }));
        candleMarkersApiRef.current.setMarkers(pMarkers);
      } else {
        candleMarkersApiRef.current.setMarkers([]);
      }
    }

    const showDiv = fxConfig.rsiDivergence !== false;

    if (bundle.rsi) {
      bundle.rsi.applyOptions({ visible: fxConfig.rsi });
      bundle.rsi.setData(
        rsiPoints.map((pt) => ({ time: pt.time as UTCTimestamp, value: pt.value })),
      );
    }

    if (bundle.rsiMa) {
      const showRsiMa = fxConfig.rsi && fxConfig.showRsiMa !== false;
      bundle.rsiMa.applyOptions({ visible: showRsiMa });
      bundle.rsiMa.setData(
        showRsiMa
          ? candles
              .filter(
                (c): c is ChartCandlePoint & { rsi_ma: number } =>
                  c.rsi_ma !== null && c.rsi_ma !== undefined,
              )
              .map((c) => ({ time: c.time as UTCTimestamp, value: c.rsi_ma }))
          : [],
      );
    }

    const useRsi14Ref =
      multiPane &&
      showDiv &&
      fxConfig.divRsiSource === "rsi14" &&
      fxConfig.rsiPeriod !== 14;
    if (bundle.rsi14) {
      const hasRsi14 = candles.some((c) => c.rsi14 !== null && c.rsi14 !== undefined);
      bundle.rsi14.applyOptions({ visible: useRsi14Ref && hasRsi14 });
      bundle.rsi14.setData(
        useRsi14Ref && hasRsi14
          ? candles
              .filter(
                (c): c is ChartCandlePoint & { rsi14: number } =>
                  c.rsi14 !== null && c.rsi14 !== undefined,
              )
              .map((c) => ({ time: c.time as UTCTimestamp, value: c.rsi14 }))
          : [],
      );
    }
    if (bundle.stoch) {
      const showStoch = Boolean(fxConfig.stoch);
      bundle.stoch.applyOptions({ visible: showStoch });
      bundle.stoch.setData(
        showStoch
          ? candles
              .filter(
                (c): c is ChartCandlePoint & { stoch5: number } =>
                  c.stoch5 !== null && c.stoch5 !== undefined,
              )
              .map((c) => ({ time: c.time as UTCTimestamp, value: c.stoch5 }))
          : [],
      );
    }

    const showAdx = fxConfig.adxDmi;
    const showObv = pane2Indicator === "obv" && fxConfig.obv && !showAdx;
    const showAtr = Boolean(fxConfig.atr);
    if (bundle.adx && bundle.plusDi && bundle.minusDi) {
      bundle.adx.applyOptions({ visible: showAdx });
      bundle.plusDi.applyOptions({ visible: showAdx });
      bundle.minusDi.applyOptions({ visible: showAdx });
      bundle.adx.setData(
        showAdx
          ? candles
              .filter((c): c is ChartCandlePoint & { adx14: number } => c.adx14 !== null)
              .map((c) => ({ time: c.time as UTCTimestamp, value: c.adx14 }))
          : [],
      );
      bundle.plusDi.setData(
        showAdx
          ? candles
              .filter(
                (c): c is ChartCandlePoint & { plus_di: number } =>
                  c.plus_di !== null && c.plus_di !== undefined,
              )
              .map((c) => ({ time: c.time as UTCTimestamp, value: c.plus_di }))
          : [],
      );
      bundle.minusDi.setData(
        showAdx
          ? candles
              .filter(
                (c): c is ChartCandlePoint & { minus_di: number } =>
                  c.minus_di !== null && c.minus_di !== undefined,
              )
              .map((c) => ({ time: c.time as UTCTimestamp, value: c.minus_di }))
          : [],
      );
    }
    if (bundle.obv) {
      bundle.obv.applyOptions({ visible: showObv });
      bundle.obv.setData(
        showObv
          ? candles
              .filter((c): c is ChartCandlePoint & { obv: number } => c.obv !== null)
              .map((c) => ({ time: c.time as UTCTimestamp, value: c.obv }))
          : [],
      );
    }
    if (bundle.atr) {
      bundle.atr.applyOptions({ visible: showAtr });
      bundle.atr.setData(
        showAtr
          ? candles
              .filter(
                (c): c is ChartCandlePoint & { atr_val: number } =>
                  c.atr_val !== null && c.atr_val !== undefined,
              )
              .map((c) => ({ time: c.time as UTCTimestamp, value: c.atr_val }))
          : [],
      );
    }

    const fitKey = `${candles.length}:${candles[0].time}:${candles[candles.length - 1].time}`;
    if (lastFitKeyRef.current !== fitKey) {
      lastFitKeyRef.current = fitKey;
      chart.timeScale().fitContent();
    }
  }, [
    candles,
    candleMarkers,
    rsiPoints,
    multiPane,
    pane2Indicator,
    fxConfig.volume,
    fxConfig.ema20,
    fxConfig.ema50,
    fxConfig.ema200,
    fxConfig.sma20,
    fxConfig.bbMod,
    fxConfig.fib,
    fxConfig.candlePatterns,
    fxConfig.rsi,
    fxConfig.showRsiMa,
    fxConfig.rsiDivergence,
    fxConfig.divRsiSource,
    fxConfig.rsiPeriod,
    fxConfig.stoch,
    fxConfig.adxDmi,
    fxConfig.obv,
    fxConfig.atr,
    levels?.direction,
    levels?.entryPrice,
    levels?.stopLoss,
    levels?.lot1Target,
    levels?.breakevenTrail,
  ]);

  // Lifecycle Effect 3: Lightweight style-only & primitive updates (60fps color/width edits, zero setData)
  useEffect(() => {
    const bundle = seriesRef.current;
    if (!bundle) return;

    const emaFastStyle = getIndicatorStyle(fxConfig, "emaFast");
    const emaSlowStyle = getIndicatorStyle(fxConfig, "emaSlow");
    const ema200Style = getIndicatorStyle(fxConfig, "ema200");
    const smaStyle = getIndicatorStyle(fxConfig, "sma");
    const bbStyle = getIndicatorStyle(fxConfig, "bb");
    const rsiStyle = getIndicatorStyle(fxConfig, "rsi");
    const rsiMaStyle = getIndicatorStyle(fxConfig, "rsiMa");
    const divBullStyle = getIndicatorStyle(fxConfig, "divBull");
    const divBearStyle = getIndicatorStyle(fxConfig, "divBear");
    const adxStyle = getIndicatorStyle(fxConfig, "adx");
    const plusDiStyle = getIndicatorStyle(fxConfig, "plusDi");
    const minusDiStyle = getIndicatorStyle(fxConfig, "minusDi");
    const atrStyle = getIndicatorStyle(fxConfig, "atr");

    bundle.ema20.applyOptions({ color: emaFastStyle.color, lineWidth: emaFastStyle.lineWidth });
    bundle.ema50.applyOptions({ color: emaSlowStyle.color, lineWidth: emaSlowStyle.lineWidth });
    bundle.ema200.applyOptions({ color: ema200Style.color, lineWidth: ema200Style.lineWidth });
    bundle.sma20.applyOptions({ color: smaStyle.color, lineWidth: smaStyle.lineWidth });
    bundle.bbUp.applyOptions({ color: bbStyle.color, lineWidth: bbStyle.lineWidth });
    bundle.bbLow.applyOptions({ color: bbStyle.color, lineWidth: bbStyle.lineWidth });
    bundle.rsi?.applyOptions({ color: rsiStyle.color, lineWidth: rsiStyle.lineWidth });
    bundle.rsiMa?.applyOptions({ color: rsiMaStyle.color, lineWidth: rsiMaStyle.lineWidth });
    bundle.adx?.applyOptions({ color: adxStyle.color, lineWidth: adxStyle.lineWidth });
    bundle.plusDi?.applyOptions({ color: plusDiStyle.color, lineWidth: plusDiStyle.lineWidth });
    bundle.minusDi?.applyOptions({ color: minusDiStyle.color, lineWidth: minusDiStyle.lineWidth });
    bundle.atr?.applyOptions({ color: atrStyle.color, lineWidth: atrStyle.lineWidth });

    const showDiv = fxConfig.rsiDivergence !== false;
    const showHiddenDivs = fxConfig.showHiddenDivergences !== false;
    priceDivPrimRef.current?.setOptions({
      visible: showDiv && Boolean(fxConfig.showPriceDivLines),
      showHidden: showHiddenDivs,
      bullColor: divBullStyle.color,
      bearColor: divBearStyle.color,
      bullLineWidth: divBullStyle.lineWidth,
      bearLineWidth: divBearStyle.lineWidth,
      events: filteredDivs,
    });
    rsiBandPrimRef.current?.setOptions({
      visible: multiPane && fxConfig.rsi,
      showBands: fxConfig.showRsiBands !== false,
      showShading: fxConfig.rsiShading !== false,
      upperBand: fxConfig.rsiUpperBand ?? 60,
      lowerBand: fxConfig.rsiLowerBand ?? 40,
      points: rsiPoints,
    });
    rsiDivPrimRef.current?.setOptions({
      visible: multiPane && showDiv && fxConfig.rsi,
      showHidden: showHiddenDivs,
      bullColor: divBullStyle.color,
      bearColor: divBearStyle.color,
      bullLineWidth: divBullStyle.lineWidth,
      bearLineWidth: divBearStyle.lineWidth,
      events: filteredDivs,
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [
    multiPane,
    rsiPoints,
    filteredDivs,
    fxConfig.rsi,
    fxConfig.rsiDivergence,
    fxConfig.indicatorStyles,
    fxConfig.rsiUpperBand,
    fxConfig.rsiLowerBand,
    fxConfig.showRsiBands,
    fxConfig.rsiShading,
    fxConfig.showHiddenDivergences,
    fxConfig.showPriceDivLines,
  ]);

  if (isLoading && candles.length === 0) {
    return (
      <div
        data-testid="chart-loading-skeleton"
        aria-busy="true"
        className="animate-pulse rounded-lg border border-[#1E2430] bg-[#0B0F17]"
        style={{ height }}
      />
    );
  }

  if (candles.length === 0) {
    return (
      <div
        className="flex items-center justify-center rounded-lg border border-dashed border-[#1E2430] bg-[#0B0F17] p-6 text-center text-xs text-slate-400"
        style={{ height }}
      >
        <div>
          <p className="font-semibold text-slate-200">No historical candles in Parquet lake yet</p>
          <p className="mt-1 text-slate-400">
            Ingest candles for this symbol or select a populated symbol to render Lightweight Charts v5.
          </p>
        </div>
      </div>
    );
  }

  const activeLegendBar = hoveredCandle ?? candles[candles.length - 1];
  const isUp = activeLegendBar ? activeLegendBar.close >= activeLegendBar.open : true;
  const activeBarMeta = activeLegendBar
    ? formatTriggerDateMeta({
        barCloseUtc: activeLegendBar.bar_close_time_utc,
        triggerDateIst: activeLegendBar.trigger_date_ist,
        triggerTimeIst: activeLegendBar.trigger_time_ist,
        epochSec: activeLegendBar.time,
      })
    : null;

  const interactive = Boolean(onUpdateFx);
  const emaFastCol = getIndicatorStyle(fxConfig, "emaFast").color;
  const emaSlowCol = getIndicatorStyle(fxConfig, "emaSlow").color;
  const ema200Col = getIndicatorStyle(fxConfig, "ema200").color;
  const smaCol = getIndicatorStyle(fxConfig, "sma").color;
  const bbCol = getIndicatorStyle(fxConfig, "bb").color;
  const rsiCol = getIndicatorStyle(fxConfig, "rsi").color;
  const rsiMaCol = getIndicatorStyle(fxConfig, "rsiMa").color;
  const adxCol = getIndicatorStyle(fxConfig, "adx").color;
  const plusDiCol = getIndicatorStyle(fxConfig, "plusDi").color;
  const minusDiCol = getIndicatorStyle(fxConfig, "minusDi").color;
  const atrCol = getIndicatorStyle(fxConfig, "atr").color;
  const bullDivCol = getIndicatorStyle(fxConfig, "divBull").color;
  const bearDivCol = getIndicatorStyle(fxConfig, "divBear").color;
  const toggleOpenSettings = (id: EditableIndicatorId) => {
    setOpenSettingsId((prev) => (prev === id ? null : id));
  };

  const resolvePointerAnchor = (
    clientX: number,
    clientY: number,
  ): { x: number; y: number; time: number; price: number; candle: ChartCandlePoint | null } | null => {
    const el = containerRef.current;
    const chart = chartRef.current;
    const series = seriesRef.current?.candles;
    if (!el || !chart || !series || candles.length === 0) return null;
    const rect = el.getBoundingClientRect();
    const x = Math.max(0, Math.min(rect.width, clientX - rect.left));
    const y = Math.max(0, Math.min(rect.height, clientY - rect.top));
    const rawPrice = series.coordinateToPrice(y);
    if (rawPrice === null || !Number.isFinite(rawPrice)) return null;
    const ts = chart.timeScale();
    const rawLogical = ts.coordinateToLogical(x);
    let candle: ChartCandlePoint | null = null;
    if (rawLogical !== null && Number.isFinite(rawLogical)) {
      const idx = Math.max(0, Math.min(candles.length - 1, Math.round(rawLogical)));
      candle = candles[idx] ?? null;
    }
    const timeVal = candle ? candle.time : candles[candles.length - 1].time;
    const price = magnetEnabled ? snapToOhlc(rawPrice, candle) : Math.round(rawPrice * 20) / 20;
    return { x, y, time: timeVal, price, candle };
  };

  const handleOverlayPointerMove = (e: React.PointerEvent<HTMLDivElement>) => {
    const el = containerRef.current;
    if (!el) return;
    if (replayCutMode) {
      const rect = el.getBoundingClientRect();
      setCutGuideX(Math.max(0, Math.min(rect.width, e.clientX - rect.left)));
      return;
    }
    if (dragRef.current) {
      const pt = resolvePointerAnchor(e.clientX, e.clientY);
      if (!pt) return;
      const drag = dragRef.current;
      let nextPreview: ChartDrawingRecord;
      if (
        drag.handleIndex === 2 &&
        (drag.drawing.type === "long_pos" || drag.drawing.type === "short_pos")
      ) {
        nextPreview = { ...drag.drawing, targetPrice: pt.price };
      } else {
        const nextAnchors = drag.drawing.anchors.map((a, idx) =>
          idx === drag.handleIndex ? { time: pt.time, price: pt.price } : a,
        );
        nextPreview = { ...drag.drawing, anchors: nextAnchors };
      }
      drag.preview = nextPreview;
      drag.moved = true;
      drawingPrimRef.current?.setOptions({
        visible: true,
        drawings: drawingsRef.current.map((d) => (d.id === nextPreview.id ? nextPreview : d)),
        draft: null,
        selectedId: nextPreview.id,
        candles: candlesListRef.current,
      });
      return;
    }
    if (draftDrawing && draftDrawing.anchors.length >= 1) {
      const pt = resolvePointerAnchor(e.clientX, e.clientY);
      if (!pt) return;
      setDraftDrawing({
        ...draftDrawing,
        anchors: [draftDrawing.anchors[0], { time: pt.time, price: pt.price }],
      });
    }
  };

  const handleOverlayPointerDown = (e: React.PointerEvent<HTMLDivElement>) => {
    if (e.button !== 0) return;
    const pt = resolvePointerAnchor(e.clientX, e.clientY);
    if (!pt) return;

    if (replayCutMode) {
      if (pt.candle) onSelectReplayCut?.(pt.candle);
      setCutGuideX(null);
      return;
    }

    if (activeTool === "cursor") {
      const hit = drawingPrimRef.current?.hitTestDrawing(pt.x, pt.y) ?? null;
      if (hit) {
        e.stopPropagation();
        onSelectDrawing?.(hit.id);
        if (hit.handleIndex !== null) {
          const found = drawingsRef.current.find((d) => d.id === hit.id);
          if (found) {
            dragRef.current = {
              drawing: found,
              handleIndex: hit.handleIndex,
              preview: found,
              moved: false,
            };
          }
        }
      } else {
        onSelectDrawing?.(null);
      }
      return;
    }

    e.stopPropagation();
    if (activeTool === "hline") {
      const rec: ChartDrawingRecord = {
        id: generateDrawingId("hl"),
        type: "hline",
        anchors: [{ time: pt.time, price: pt.price }],
        color: DEFAULT_DRAWING_COLOR,
        lineWidth: 2,
      };
      onCommitDrawing?.(rec);
      onSelectDrawing?.(rec.id);
      return;
    }

    if (activeTool === "text") {
      e.preventDefault();
      textCommittedRef.current = false;
      textEscapedRef.current = false;
      const containerWidth = containerRef.current?.clientWidth || 320;
      setTextInput({
        x: pt.x,
        y: pt.y,
        containerWidth,
        anchor: { time: pt.time, price: pt.price },
        value: "",
      });
      return;
    }

    if (!draftDrawing) {
      setDraftDrawing({
        id: generateDrawingId("dw"),
        type: activeTool,
        anchors: [
          { time: pt.time, price: pt.price },
          { time: pt.time, price: pt.price },
        ],
        color: DEFAULT_DRAWING_COLOR,
        lineWidth: 2,
      });
      return;
    }

    const finalDrawing: ChartDrawingRecord = {
      ...draftDrawing,
      anchors: [draftDrawing.anchors[0], { time: pt.time, price: pt.price }],
    };
    setDraftDrawing(null);
    onCommitDrawing?.(finalDrawing);
    onSelectDrawing?.(finalDrawing.id);
    if (activeTool === "measure") {
      onToolAutoReset?.();
    }
  };

  const handleOverlayPointerUp = () => {
    const drag = dragRef.current;
    dragRef.current = null;
    if (drag && drag.moved) {
      onUpdateDrawingRef.current?.(drag.preview);
    }
  };

  const commitInlineText = (draft: NonNullable<typeof textInput>) => {
    if (textCommittedRef.current || textEscapedRef.current) return;
    textCommittedRef.current = true;
    const trimmed = draft.value.trim();
    setTextInput(null);
    if (trimmed) {
      onCommitDrawing?.({
        id: generateDrawingId("tx"),
        type: "text",
        anchors: [draft.anchor],
        color: DEFAULT_DRAWING_COLOR,
        text: trimmed,
      });
      onToolAutoReset?.();
    }
  };

  const hideOrRemoveIndicator = (id: EditableIndicatorId) => {
    if (!onUpdateFx) return;
    switch (id) {
      case "emaFast":
        onUpdateFx({ ema20: false });
        break;
      case "emaSlow":
        onUpdateFx({ ema50: false });
        break;
      case "ema200":
        onUpdateFx({ ema200: false });
        break;
      case "sma":
        onUpdateFx({ sma20: false });
        break;
      case "bb":
        onUpdateFx({ bbMod: false });
        break;
      case "rsi":
        onUpdateFx({ rsi: false });
        break;
      case "adxDmi":
        onUpdateFx({ adxDmi: false });
        break;
      case "atr":
        onUpdateFx({ atr: false });
        break;
      case "volume":
        onUpdateFx({ volume: false });
        break;
      case "candlePatterns":
        onUpdateFx({ candlePatterns: false });
        break;
      case "rsiDivergence":
        onUpdateFx({ rsiDivergence: false });
        break;
    }
  };

  const selectedRrDrawing = selectedDrawingId
    ? drawings.find(
        (d) =>
          d.id === selectedDrawingId &&
          (d.type === "long_pos" || d.type === "short_pos") &&
          d.anchors.length >= 2,
      ) ?? null
    : null;

  const overlayActive =
    replayCutMode || activeTool !== "cursor" || Boolean(selectedDrawingId && drawingsVisible);

  return (
    <div className="relative w-full rounded-lg border border-[#1E2430] bg-[#0B0F17]">
      {/* Pinned Top-Left Live Crosshair OHLC + Collapsible Interactive Indicator Legend */}
      <div
        data-testid="chart-crosshair-legend"
        className={`flex flex-wrap items-center justify-between gap-1.5 border-b border-[#1E2430] bg-[#0B0F17]/95 ${compactMode ? "px-2 py-1 text-[10px]" : "px-3 py-1.5 text-[11px]"}`}
      >
        <div className="flex flex-wrap items-center gap-1.5 text-slate-300 tabular-mono">
          <button
            type="button"
            data-testid="legend-collapse-btn"
            onClick={() => setLegendCollapsed((v) => !v)}
            aria-label={legendCollapsed ? "Expand legend" : "Collapse legend"}
            className="inline-flex h-4 w-4 items-center justify-center rounded border border-[#2A3142] text-slate-400 hover:text-white"
          >
            {legendCollapsed ? <ChevronDown className="h-3 w-3" /> : <ChevronUp className="h-3 w-3" />}
          </button>
          {activeBarMeta && (
            <span className="rounded bg-[#161F30] px-1.5 py-0.5 text-[10px] text-cyan-200">
              {activeBarMeta.dateLabel}
            </span>
          )}
          {activeLegendBar && (
            <span className={isUp ? "text-[#10B981]" : "text-[#EF4444]"}>
              O {fmtLegend(activeLegendBar.open)} H {fmtLegend(activeLegendBar.high)} L{" "}
              {fmtLegend(activeLegendBar.low)} C {fmtLegend(activeLegendBar.close)}{" "}
              {activeLegendBar.open > 0
                ? `(${(((activeLegendBar.close - activeLegendBar.open) / activeLegendBar.open) * 100).toFixed(2)}%)`
                : ""}
            </span>
          )}
          {!legendCollapsed && activeLegendBar?.volume !== null && activeLegendBar?.volume !== undefined && (
            <span className="text-slate-400">
              Vol {activeLegendBar.volume.toLocaleString("en-IN")}
            </span>
          )}
          {!legendCollapsed && (
            <>
              <LegendChip
                label={`EMA(${fxConfig.emaFastPeriod})`}
                valueText={fmtLegend(activeLegendBar?.ema20)}
                color={emaFastCol}
                visible={fxConfig.ema20}
                editableId="emaFast"
                interactive={interactive}
                onToggle={() => onUpdateFx?.({ ema20: !fxConfig.ema20 })}
                onOpenSettings={() => toggleOpenSettings("emaFast")}
                onRemove={() => hideOrRemoveIndicator("emaFast")}
              />
              <LegendChip
                label={`EMA(${fxConfig.emaSlowPeriod})`}
                valueText={fmtLegend(activeLegendBar?.ema50)}
                color={emaSlowCol}
                visible={fxConfig.ema50}
                editableId="emaSlow"
                interactive={interactive}
                onToggle={() => onUpdateFx?.({ ema50: !fxConfig.ema50 })}
                onOpenSettings={() => toggleOpenSettings("emaSlow")}
                onRemove={() => hideOrRemoveIndicator("emaSlow")}
              />
              {(fxConfig.ema200 || (interactive && !compactMode)) && (
                <LegendChip
                  label="EMA(200)"
                  valueText={fmtLegend(activeLegendBar?.ema200)}
                  color={ema200Col}
                  visible={fxConfig.ema200}
                  editableId="ema200"
                  interactive={interactive}
                  onToggle={() => onUpdateFx?.({ ema200: !fxConfig.ema200 })}
                  onOpenSettings={() => toggleOpenSettings("ema200")}
                  onRemove={() => hideOrRemoveIndicator("ema200")}
                />
              )}
              {(fxConfig.sma20 || (interactive && !compactMode)) && (
                <LegendChip
                  label={`SMA(${fxConfig.smaPeriod})`}
                  valueText={fmtLegend(activeLegendBar?.sma20)}
                  color={smaCol}
                  visible={fxConfig.sma20}
                  editableId="sma"
                  interactive={interactive}
                  onToggle={() => onUpdateFx?.({ sma20: !fxConfig.sma20 })}
                  onOpenSettings={() => toggleOpenSettings("sma")}
                  onRemove={() => hideOrRemoveIndicator("sma")}
                />
              )}
              {(fxConfig.bbMod || !compactMode) && (
                <LegendChip
                  label={`BB(${fxConfig.bbPeriod},${fxConfig.bbStd})`}
                  valueText={`${fmtLegend(activeLegendBar?.bb_upper)}/${fmtLegend(activeLegendBar?.bb_lower)}`}
                  color={bbCol}
                  visible={fxConfig.bbMod}
                  editableId="bb"
                  interactive={interactive}
                  onToggle={() => onUpdateFx?.({ bbMod: !fxConfig.bbMod })}
                  onOpenSettings={() => toggleOpenSettings("bb")}
                  onRemove={() => hideOrRemoveIndicator("bb")}
                />
              )}
              {multiPane && fxConfig.stoch && (
                <span className="text-sky-300">
                  Stoch(5) {fmtLegend(activeLegendBar?.stoch5, 1)}
                </span>
              )}
              {multiPane && (
                <LegendChip
                  label={`ADX(${fxConfig.adxPeriod})`}
                  valueText={fmtLegend(activeLegendBar?.adx14, 1)}
                  color={adxCol}
                  visible={fxConfig.adxDmi}
                  editableId="adxDmi"
                  interactive={interactive}
                  onToggle={() => onUpdateFx?.({ adxDmi: !fxConfig.adxDmi })}
                  onOpenSettings={() => toggleOpenSettings("adxDmi")}
                  onRemove={() => hideOrRemoveIndicator("adxDmi")}
                />
              )}
              {multiPane && fxConfig.adxDmi && (
                <span className="inline-flex items-center gap-1.5">
                  <span style={{ color: plusDiCol }}>
                    +DI {fmtLegend(activeLegendBar?.plus_di, 1)}
                  </span>
                  <span style={{ color: minusDiCol }}>
                    -DI {fmtLegend(activeLegendBar?.minus_di, 1)}
                  </span>
                </span>
              )}
              {multiPane && (fxConfig.atr || (interactive && !compactMode)) && (
                <LegendChip
                  label={`ATR(${fxConfig.atrPeriod ?? 5})`}
                  valueText={fmtLegend(activeLegendBar?.atr_val)}
                  color={atrCol}
                  visible={Boolean(fxConfig.atr)}
                  editableId="atr"
                  interactive={interactive}
                  onToggle={() => onUpdateFx?.({ atr: !fxConfig.atr })}
                  onOpenSettings={() => toggleOpenSettings("atr")}
                  onRemove={() => hideOrRemoveIndicator("atr")}
                />
              )}
              {multiPane && !fxConfig.adxDmi && fxConfig.obv && (
                <span className="text-[#06B6D4]">OBV {obvState}</span>
              )}
              {drawings.length > 0 && (
                <span
                  data-testid="legend-drawings-row"
                  className="pointer-events-auto inline-flex items-center gap-1 rounded border border-[#2A3142] bg-[#111827] px-1.5 py-0.5 text-[10px] text-slate-200"
                >
                  <span>My drawings ({drawings.length})</span>
                  {onToggleDrawingsVisible && (
                    <button
                      type="button"
                      data-testid="legend-drawings-eye"
                      aria-label={drawingsVisible ? "Hide drawings" : "Show drawings"}
                      onClick={onToggleDrawingsVisible}
                      className="rounded p-0.5 text-slate-400 hover:bg-[#1E2430] hover:text-white"
                    >
                      {drawingsVisible ? <Eye className="h-3 w-3" /> : <EyeOff className="h-3 w-3" />}
                    </button>
                  )}
                  {onClearDrawings && (
                    <button
                      type="button"
                      data-testid="legend-drawings-clear"
                      aria-label="Clear drawings"
                      onClick={onClearDrawings}
                      className="rounded p-0.5 text-slate-400 hover:bg-rose-500/20 hover:text-rose-300"
                    >
                      <Trash2 className="h-3 w-3" />
                    </button>
                  )}
                </span>
              )}
            </>
          )}
        </div>
        {obvState === "PENDING_CLOSE" && !replayActive && (
          <span
            data-testid="obv-pending-close-badge"
            className="rounded bg-[#F59E0B]/20 px-1.5 py-0.5 font-semibold text-[#F59E0B]"
          >
            OBV: PENDING CLOSE
          </span>
        )}
      </div>

      {/* Dedicated RSI Sub-Pane Legend Bar (TradingView-style inline controls) */}
      {multiPane && !legendCollapsed && (
        <div
          data-testid="chart-rsi-legend"
          className="flex flex-wrap items-center justify-between gap-2 border-b border-[#1E2430]/80 bg-[#0B0F17] px-3 py-1 text-[11px]"
        >
          <div className="flex flex-wrap items-center gap-1.5">
            <LegendChip
              label={`RSI ${fxConfig.rsiPeriod} close`}
              valueText={fmtLegend(activeLegendBar?.rsi5, 2)}
              color={rsiCol}
              visible={fxConfig.rsi}
              editableId="rsi"
              interactive={interactive}
              onToggle={() => onUpdateFx?.({ rsi: !fxConfig.rsi })}
              onOpenSettings={() => toggleOpenSettings("rsi")}
              onRemove={() => hideOrRemoveIndicator("rsi")}
            />
            {fxConfig.rsi && fxConfig.showRsiMa !== false && (
              <span className="tabular-mono text-[11px]" style={{ color: rsiMaCol }}>
                SMA({fxConfig.rsiMaPeriod ?? 14}) {fmtLegend(activeLegendBar?.rsi_ma, 2)}
              </span>
            )}
            <span className="text-[10px] text-slate-500">
              Band {fxConfig.rsiLowerBand ?? 40}–{fxConfig.rsiUpperBand ?? 60}
            </span>
          </div>
          <div className="flex items-center gap-1.5 text-[10px]">
            <span
              className="rounded px-1.5 py-0.5 font-bold text-white"
              style={{ backgroundColor: bullDivCol }}
            >
              Bull
            </span>
            <span
              className="rounded px-1.5 py-0.5 font-bold text-white"
              style={{ backgroundColor: bearDivCol }}
            >
              Bear
            </span>
            <span className="text-slate-400">
              ({fxConfig.divRsiSource === "rsi14" ? "RSI 14" : `RSI ${fxConfig.rsiPeriod}`})
            </span>
          </div>
        </div>
      )}

      {openSettingsId && onUpdateFx && (
        <IndicatorSettingsPopover
          indicatorId={openSettingsId}
          fxConfig={fxConfig}
          onUpdate={onUpdateFx}
          onClose={() => setOpenSettingsId(null)}
          onHide={() => hideOrRemoveIndicator(openSettingsId)}
          onRemove={() => hideOrRemoveIndicator(openSettingsId)}
        />
      )}

      {/* Selected Long/Short R/R Position inline Size Preview action */}
      {selectedRrDrawing && onPreviewRrSize && (
        <div
          data-testid="rr-size-preview-bar"
          className="absolute right-14 top-12 z-30 flex items-center gap-2 rounded-lg border border-[#2962ff]/60 bg-[#0E131D]/95 px-2.5 py-1 text-[10px] text-slate-100 shadow-lg"
        >
          <button
            type="button"
            data-testid="rr-size-preview-btn"
            onClick={() => {
              const dir = selectedRrDrawing.type === "long_pos" ? "LONG" : "SHORT";
              void onPreviewRrSize(
                selectedRrDrawing.anchors[0].price,
                selectedRrDrawing.anchors[1].price,
                dir,
              ).then((msg) => setSizePreviewMsg(msg));
            }}
            className="rounded bg-[#2962ff] px-2 py-0.5 font-semibold text-white hover:bg-[#1d4ed8]"
          >
            Size Preview
          </button>
          {sizePreviewMsg && <span className="tabular-mono text-cyan-200">{sizePreviewMsg}</span>}
        </div>
      )}

      {canvasUnavailable ? (
        <div
          className="flex flex-col justify-center gap-1 bg-[#0B0F17] px-4 py-3 text-xs text-slate-300 tabular-mono"
          style={{ height }}
        >
          <div className="font-semibold text-slate-100">
            Chart Fallback Preview ({candles.length} candles)
          </div>
          <div>
            Latest Close: {activeLegendBar ? activeLegendBar.close.toFixed(2) : "--"} • RSI(
            {fxConfig.rsiPeriod}):{" "}
            {activeLegendBar?.rsi5 !== null && activeLegendBar?.rsi5 !== undefined
              ? activeLegendBar.rsi5.toFixed(1)
              : "N/A"}
          </div>
        </div>
      ) : (
        <div
          className="relative overflow-hidden rounded-b-lg"
          style={{ height, width: "100%" }}
        >
          <div ref={containerRef} style={{ height, width: "100%" }} />

          {/* Interactive overlay for Replay cut guide & Drawing placement/dragging */}
          <div
            data-testid="chart-interaction-overlay"
            onPointerMove={handleOverlayPointerMove}
            onPointerDown={handleOverlayPointerDown}
            onPointerUp={handleOverlayPointerUp}
            onPointerLeave={() => setCutGuideX(null)}
            className={`absolute inset-0 z-10 ${
              replayCutMode
                ? "cursor-crosshair pointer-events-auto"
                : activeTool !== "cursor"
                  ? "cursor-crosshair pointer-events-auto"
                  : overlayActive
                    ? "pointer-events-none"
                    : "pointer-events-none"
            }`}
          >
            {replayCutMode && cutGuideX !== null && (
              <div
                className="pointer-events-none absolute top-0 bottom-0 w-px bg-[#2962ff]/80"
                style={{ left: cutGuideX }}
              />
            )}
          </div>

          {/* Inline Text Annotation Input */}
          {textInput && (
            <input
              autoFocus
              type="text"
              data-testid="chart-text-inline-input"
              value={textInput.value}
              placeholder="Type note & Enter…"
              onChange={(e) => setTextInput({ ...textInput, value: e.target.value })}
              onKeyDown={(e) => {
                if (e.key === "Enter") {
                  e.preventDefault();
                  commitInlineText(textInput);
                } else if (e.key === "Escape") {
                  e.preventDefault();
                  textEscapedRef.current = true;
                  setTextInput(null);
                }
              }}
              onBlur={() => {
                if (textEscapedRef.current) {
                  setTextInput(null);
                  return;
                }
                commitInlineText(textInput);
              }}
              style={{
                left: Math.max(8, Math.min(Math.max(8, textInput.containerWidth - 188), textInput.x)),
                top: Math.max(8, Math.min(Math.max(8, height - 36), textInput.y - 12)),
              }}
              className="absolute z-30 w-44 rounded border border-[#2962ff] bg-[#0E131D] px-2 py-1 text-xs text-white shadow-xl outline-none"
            />
          )}

          {/* Scale & Navigation Controls: >| Jump-to-Latest & Solid Blue Auto Y-scale pill */}
          <div className="pointer-events-auto absolute right-14 bottom-2 z-20 flex items-center gap-1.5">
            <JumpToLatestButton
              visible={isPannedLeft}
              onClick={() => {
                chartRef.current?.timeScale().scrollToRealTime();
                setIsPannedLeft(false);
              }}
            />
          </div>
          <div className="pointer-events-auto absolute right-2 bottom-2 z-20">
            <AutoScalePill
              visible={isManualYScale}
              onClick={() => {
                chartRef.current?.priceScale("right").applyOptions({ autoScale: true });
                setIsManualYScale(false);
              }}
            />
          </div>

          <ChartZoomControls
            className="absolute bottom-2 left-2 z-20"
            onZoomIn={() => zoomChartLogicalRange(chartRef.current, "in", candles.length)}
            onZoomOut={() => zoomChartLogicalRange(chartRef.current, "out", candles.length)}
            onReset={() => {
              resetChartView(chartRef.current);
              setIsManualYScale(false);
              setIsPannedLeft(false);
            }}
          />
        </div>
      )}
    </div>
  );
}
