import { useEffect, useRef, useState } from "react";
import {
  AreaSeries,
  CandlestickSeries,
  ColorType,
  createChart,
  LineSeries,
  LineStyle,
} from "lightweight-charts";
import type { IChartApi, UTCTimestamp } from "lightweight-charts";

import type { ChartCandlePoint } from "../types/api";

export interface ChartPriceLevels {
  entryPrice?: number | null;
  stopLoss?: number | null;
  lot1Target?: number | null;
  breakevenTrail?: number | null;
  direction?: "LONG" | "SHORT";
}

interface LightweightChartPanelProps {
  candles: ChartCandlePoint[];
  multiPane?: boolean;
  pane2Indicator?: "obv" | "adx14";
  levels?: ChartPriceLevels;
  height?: number;
  obvState?: string;
  isLoading?: boolean;
}

function canCreate2dCanvas(): boolean {
  try {
    const canvas = document.createElement("canvas");
    return Boolean(canvas && typeof canvas.getContext === "function" && canvas.getContext("2d"));
  } catch {
    return false;
  }
}

export function LightweightChartPanel({
  candles,
  multiPane = false,
  pane2Indicator = "obv",
  levels,
  height = 520,
  obvState = "CLOSED",
  isLoading = false,
}: LightweightChartPanelProps) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const chartRef = useRef<IChartApi | null>(null);
  const [canvasUnavailable, setCanvasUnavailable] = useState(false);

  useEffect(() => {
    const el = containerRef.current;
    if (!el || candles.length === 0) {
      return;
    }

    if (!canCreate2dCanvas()) {
      setCanvasUnavailable(true);
      return;
    }

    setCanvasUnavailable(false);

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
          separatorColor: "#1F2937",
          separatorHoverColor: "rgba(6, 182, 212, 0.35)",
        },
      },
      grid: {
        vertLines: { color: "#1F2937" },
        horzLines: { color: "#1F2937" },
      },
      crosshair: {
        vertLine: { color: "#334155", labelBackgroundColor: "#1E293B" },
        horzLine: { color: "#334155", labelBackgroundColor: "#1E293B" },
      },
      rightPriceScale: {
        borderColor: "#1F2937",
      },
      timeScale: {
        borderColor: "#1F2937",
        timeVisible: true,
        secondsVisible: false,
      },
    });
    chartRef.current = chart;

    // Pane 0: OHLC Candles + EMA(20/50) + Modified BB (20, 1.0 SD)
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
    candleSeries.setData(
      candles.map((c) => ({
        time: c.time as UTCTimestamp,
        open: c.open,
        high: c.high,
        low: c.low,
        close: c.close,
      })),
    );

    const ema20Series = chart.addSeries(
      LineSeries,
      { color: "#06B6D4", lineWidth: 2, priceLineVisible: false, lastValueVisible: false },
      0,
    );
    ema20Series.setData(
      candles
        .filter((c): c is ChartCandlePoint & { ema20: number } => c.ema20 !== null)
        .map((c) => ({ time: c.time as UTCTimestamp, value: c.ema20 })),
    );

    const ema50Series = chart.addSeries(
      LineSeries,
      { color: "#F59E0B", lineWidth: 2, priceLineVisible: false, lastValueVisible: false },
      0,
    );
    ema50Series.setData(
      candles
        .filter((c): c is ChartCandlePoint & { ema50: number } => c.ema50 !== null)
        .map((c) => ({ time: c.time as UTCTimestamp, value: c.ema50 })),
    );

    const bbUpperSeries = chart.addSeries(
      LineSeries,
      {
        color: "rgba(148, 163, 184, 0.55)",
        lineWidth: 1,
        lineStyle: LineStyle.Dotted,
        priceLineVisible: false,
        lastValueVisible: false,
      },
      0,
    );
    bbUpperSeries.setData(
      candles
        .filter((c): c is ChartCandlePoint & { bb_upper: number } => c.bb_upper !== null)
        .map((c) => ({ time: c.time as UTCTimestamp, value: c.bb_upper })),
    );

    const bbLowerSeries = chart.addSeries(
      LineSeries,
      {
        color: "rgba(148, 163, 184, 0.55)",
        lineWidth: 1,
        lineStyle: LineStyle.Dotted,
        priceLineVisible: false,
        lastValueVisible: false,
      },
      0,
    );
    bbLowerSeries.setData(
      candles
        .filter((c): c is ChartCandlePoint & { bb_lower: number } => c.bb_lower !== null)
        .map((c) => ({ time: c.time as UTCTimestamp, value: c.bb_lower })),
    );

    if (levels?.entryPrice) {
      candleSeries.createPriceLine({
        price: levels.entryPrice,
        color: "#10B981",
        lineWidth: 1,
        lineStyle: LineStyle.Dashed,
        axisLabelVisible: true,
        title: levels.direction === "SHORT" ? "Sell Stop" : "Buy Stop",
      });
    }
    if (levels?.stopLoss) {
      candleSeries.createPriceLine({
        price: levels.stopLoss,
        color: "#EF4444",
        lineWidth: 1,
        lineStyle: LineStyle.Dashed,
        axisLabelVisible: true,
        title: "Initial SL",
      });
    }
    if (levels?.lot1Target) {
      candleSeries.createPriceLine({
        price: levels.lot1Target,
        color: "#06B6D4",
        lineWidth: 1,
        lineStyle: LineStyle.Solid,
        axisLabelVisible: true,
        title: "Lot 1 Target",
      });
    }
    if (levels?.breakevenTrail) {
      candleSeries.createPriceLine({
        price: levels.breakevenTrail,
        color: "#F59E0B",
        lineWidth: 1,
        lineStyle: LineStyle.Dotted,
        axisLabelVisible: true,
        title: "Breakeven-Trailed",
      });
    }

    // Pane 1: RSI(5)
    const pane1 = chart.addPane();
    const rsiSeries = chart.addSeries(
      LineSeries,
      { color: "#10B981", lineWidth: 2, priceLineVisible: false },
      1,
    );
    rsiSeries.setData(
      candles
        .filter((c): c is ChartCandlePoint & { rsi5: number } => c.rsi5 !== null)
        .map((c) => ({ time: c.time as UTCTimestamp, value: c.rsi5 })),
    );
    rsiSeries.createPriceLine({
      price: 70,
      color: "rgba(239, 68, 68, 0.45)",
      lineWidth: 1,
      lineStyle: LineStyle.Dashed,
      axisLabelVisible: true,
      title: "70",
    });
    rsiSeries.createPriceLine({
      price: 30,
      color: "rgba(16, 185, 129, 0.45)",
      lineWidth: 1,
      lineStyle: LineStyle.Dashed,
      axisLabelVisible: true,
      title: "30",
    });

    if (multiPane) {
      // Pane 2: OBV (closed bars only) or ADX(14)
      const pane2 = chart.addPane();
      if (pane2Indicator === "adx14") {
        const adxSeries = chart.addSeries(
          LineSeries,
          { color: "#F59E0B", lineWidth: 2, priceLineVisible: false },
          2,
        );
        adxSeries.setData(
          candles
            .filter((c): c is ChartCandlePoint & { adx14: number } => c.adx14 !== null)
            .map((c) => ({ time: c.time as UTCTimestamp, value: c.adx14 })),
        );
        adxSeries.createPriceLine({
          price: 25,
          color: "rgba(6, 182, 212, 0.55)",
          lineWidth: 1,
          lineStyle: LineStyle.Dashed,
          axisLabelVisible: true,
          title: "ADX 25",
        });
      } else {
        const obvSeries = chart.addSeries(
          AreaSeries,
          {
            lineColor: "#06B6D4",
            topColor: "rgba(6, 182, 212, 0.25)",
            bottomColor: "rgba(6, 182, 212, 0.02)",
            lineWidth: 2,
            priceLineVisible: false,
          },
          2,
        );
        obvSeries.setData(
          candles
            .filter((c): c is ChartCandlePoint & { obv: number } => c.obv !== null)
            .map((c) => ({ time: c.time as UTCTimestamp, value: c.obv })),
        );
      }

      const panes = chart.panes();
      panes[0]?.setStretchFactor(3);
      pane1.setStretchFactor(1);
      pane2.setStretchFactor(1);
    } else {
      const panes = chart.panes();
      panes[0]?.setStretchFactor(3);
      pane1.setStretchFactor(1);
    }

    chart.timeScale().fitContent();

    return () => {
      chartRef.current = null;
      chart.remove();
    };
  }, [candles, height, levels?.breakevenTrail, levels?.direction, levels?.entryPrice, levels?.lot1Target, levels?.stopLoss, multiPane, pane2Indicator]);

  if (isLoading && candles.length === 0) {
    return (
      <div
        data-testid="chart-loading-skeleton"
        aria-busy="true"
        className="animate-pulse rounded-lg border border-[#1F2937] bg-[#0B0F17]"
        style={{ height }}
      />
    );
  }

  if (candles.length === 0) {
    return (
      <div
        className="flex items-center justify-center rounded-lg border border-dashed border-[#1F2937] bg-[#0B0F17] p-6 text-center text-xs text-slate-400"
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

  return (
    <div className="relative w-full overflow-hidden rounded-lg border border-[#1F2937] bg-[#0B0F17]">
      <div className="pointer-events-none flex flex-wrap items-center justify-between gap-2 border-b border-[#1F2937] bg-[#0B0F17]/95 px-3 py-1.5 text-[11px]">
        <div className="flex flex-wrap items-center gap-3 text-slate-300">
          <span className="font-semibold text-slate-100">TradingView Lightweight Charts v5</span>
          <span className="text-[#06B6D4]">20 EMA</span>
          <span className="text-[#F59E0B]">50 EMA</span>
          <span className="text-slate-400">Modified BB (20, 1.0 SD)</span>
          <span className="text-[#10B981]">RSI(5)</span>
        </div>
        {obvState === "PENDING_CLOSE" && (
          <span
            data-testid="obv-pending-close-badge"
            className="rounded border border-[#F59E0B]/50 bg-[#F59E0B]/15 px-2 py-0.5 font-semibold text-[#F59E0B]"
          >
            OBV: PENDING CLOSE
          </span>
        )}
      </div>

      {canvasUnavailable ? (
        <div
          data-testid="chart-fallback-summary"
          className="flex flex-col justify-center gap-2 px-4 text-xs text-slate-300"
          style={{ height }}
        >
          <p className="font-semibold text-slate-100">
            Chart canvas unavailable in headless test DOM ({candles.length} bars loaded)
          </p>
          <p className="tabular-mono text-slate-400">
            Latest close: {candles[candles.length - 1]?.close.toFixed(2)} • Multi-pane:{" "}
            {multiPane ? `3 panes (Candles / RSI5 / ${pane2Indicator.toUpperCase()})` : "2 panes"}
          </p>
        </div>
      ) : (
        <div ref={containerRef} style={{ height }} className="w-full" />
      )}
    </div>
  );
}
