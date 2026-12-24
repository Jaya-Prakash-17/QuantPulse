import { useEffect, useMemo, useRef, useState } from "react";
import {
  CandlestickSeries,
  ColorType,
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

import {
  formatHoldingDuration,
  formatInr,
  formatIstDateShort,
  formatIstDateTime,
  formatNum,
} from "../constants/styles";
import type { ChartCandlePoint, ChartInterval, SimulatedBacktestTrade } from "../types/api";
import {
  ChartZoomControls,
  resetChartView,
  zoomChartLogicalRange,
} from "./ChartZoomControls";

const BACKTEST_CHART_INTERVALS: ReadonlyArray<ChartInterval> = ["1H", "1D", "1W", "1M"];

interface BacktestTradeChartProps {
  symbol: string;
  interval: ChartInterval;
  candles: ChartCandlePoint[];
  trades: SimulatedBacktestTrade[];
  selectedTrade: SimulatedBacktestTrade | null;
  height?: number;
  isLoading?: boolean;
  onIntervalChange?: (next: ChartInterval) => void;
}

function canCreate2dCanvas(): boolean {
  try {
    const canvas = document.createElement("canvas");
    return Boolean(canvas && typeof canvas.getContext === "function" && canvas.getContext("2d"));
  } catch {
    return false;
  }
}

function maxBarGapSeconds(interval: ChartInterval): number {
  if (interval === "1M") return 32 * 86_400;
  if (interval === "1W") return 8 * 86_400;
  if (interval === "1D") return 5 * 86_400;
  return 4 * 86_400;
}

function nearestBarTime(
  candles: ChartCandlePoint[],
  isoUtc: string | null | undefined,
  interval: ChartInterval,
): number | null {
  if (!isoUtc || candles.length === 0) return null;
  const targetSec = Math.floor(Date.parse(isoUtc) / 1000);
  if (!Number.isFinite(targetSec)) return null;
  const maxGapSec = maxBarGapSeconds(interval);
  if (targetSec < candles[0].time - maxGapSec || targetSec > candles[candles.length - 1].time + maxGapSec) {
    return null;
  }
  let best = candles[0].time;
  let bestDiff = Math.abs(candles[0].time - targetSec);
  for (let i = 1; i < candles.length; i += 1) {
    const diff = Math.abs(candles[i].time - targetSec);
    if (diff < bestDiff) {
      bestDiff = diff;
      best = candles[i].time;
    }
  }
  return best;
}

function findBarIndex(candles: ChartCandlePoint[], tSec: number | null): number {
  if (tSec === null) return -1;
  return candles.findIndex((c) => c.time === tSec);
}

export function BacktestTradeChart({
  symbol,
  interval,
  candles,
  trades,
  selectedTrade,
  height = 380,
  isLoading = false,
  onIntervalChange,
}: BacktestTradeChartProps) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const chartRef = useRef<IChartApi | null>(null);
  const candleSeriesRef = useRef<ISeriesApi<"Candlestick"> | null>(null);
  const connectorRef = useRef<ISeriesApi<"Line"> | null>(null);
  const markersApiRef = useRef<ISeriesMarkersPluginApi<Time> | null>(null);
  const priceLinesRef = useRef<IPriceLine[]>([]);
  const [canvasUnavailable, setCanvasUnavailable] = useState(false);

  const hasCandles = candles.length > 0;

  useEffect(() => {
    const el = containerRef.current;
    if (!el || !hasCandles) return;
    if (!canCreate2dCanvas()) {
      setCanvasUnavailable(true);
      return;
    }
    setCanvasUnavailable(false);
    el.innerHTML = "";

    const chart = createChart(el, {
      autoSize: true,
      height,
      layout: {
        background: { type: ColorType.Solid, color: "#0B0F17" },
        textColor: "#94A3B8",
        fontFamily: '"JetBrains Mono", Consolas, ui-monospace, monospace',
        fontSize: 11,
        attributionLogo: true,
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

    const candleSeries = chart.addSeries(CandlestickSeries, {
      upColor: "#10B981",
      downColor: "#EF4444",
      borderUpColor: "#10B981",
      borderDownColor: "#EF4444",
      wickUpColor: "#10B981",
      wickDownColor: "#EF4444",
    });

    const connector = chart.addSeries(LineSeries, {
      color: "#06B6D4",
      lineWidth: 2,
      lineStyle: LineStyle.Dotted,
      priceLineVisible: false,
      lastValueVisible: false,
    });

    chartRef.current = chart;
    candleSeriesRef.current = candleSeries;
    connectorRef.current = connector;
    markersApiRef.current = createSeriesMarkers(candleSeries, []);
    priceLinesRef.current = [];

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
      markersApiRef.current = null;
      candleSeriesRef.current = null;
      connectorRef.current = null;
      priceLinesRef.current = [];
      chartRef.current = null;
      chart.remove();
    };
  }, [hasCandles, height]);

  const markers = useMemo<SeriesMarker<Time>[]>(() => {
    if (candles.length === 0 || trades.length === 0) return [];
    const list: SeriesMarker<Time>[] = [];
    for (const tr of trades) {
      const entryT = nearestBarTime(candles, tr.entry_time_utc, interval);
      const exitT = nearestBarTime(candles, tr.exit_time_utc, interval);
      const l1T = tr.lot1_exit_time_utc ? nearestBarTime(candles, tr.lot1_exit_time_utc, interval) : null;
      const isSelected = selectedTrade?.trade_id === tr.trade_id;
      if (entryT !== null) {
        list.push({
          time: entryT as UTCTimestamp,
          position: tr.direction === "LONG" ? "belowBar" : "aboveBar",
          color: isSelected ? "#FACC15" : tr.direction === "LONG" ? "#10B981" : "#EF4444",
          shape: tr.direction === "LONG" ? "arrowUp" : "arrowDown",
          size: isSelected ? 2 : 1,
          text: `Entry #${tr.trade_id} · ${formatIstDateShort(tr.entry_time_utc)}`,
        });
      }
      if (l1T !== null && tr.lot1_exit_price !== null) {
        list.push({
          time: l1T as UTCTimestamp,
          position: tr.direction === "LONG" ? "aboveBar" : "belowBar",
          color: "#06B6D4",
          shape: "circle",
          text: `L1 · ${formatIstDateShort(tr.lot1_exit_time_utc)}`,
        });
      }
      if (exitT !== null) {
        const prefix = tr.lot1_exit_price !== null ? "L2" : "Exit";
        list.push({
          time: exitT as UTCTimestamp,
          position: tr.direction === "LONG" ? "aboveBar" : "belowBar",
          color: tr.net_pnl >= 0 ? "#10B981" : "#EF4444",
          shape: "square",
          text: `${prefix} · ${formatIstDateShort(tr.exit_time_utc)}`,
        });
      }
    }
    list.sort((a, b) => Number(a.time) - Number(b.time));
    return list;
  }, [candles, trades, selectedTrade?.trade_id, interval]);

  useEffect(() => {
    const chart = chartRef.current;
    const cSeries = candleSeriesRef.current;
    const connSeries = connectorRef.current;
    if (!chart || !cSeries || !connSeries || candles.length === 0) return;

    cSeries.setData(
      candles.map((c) => ({
        time: c.time as UTCTimestamp,
        open: c.open,
        high: c.high,
        low: c.low,
        close: c.close,
      })),
    );
    markersApiRef.current?.setMarkers(markers);

    for (const old of priceLinesRef.current) {
      try {
        cSeries.removePriceLine(old);
      } catch {
        // Ignore stale price line
      }
    }
    const nextLines: IPriceLine[] = [];

    if (selectedTrade) {
      const eT = nearestBarTime(candles, selectedTrade.entry_time_utc, interval);
      const xT = nearestBarTime(candles, selectedTrade.exit_time_utc, interval);
      const isWin = selectedTrade.net_pnl >= 0;
      connSeries.applyOptions({ color: isWin ? "#10B981" : "#EF4444" });
      if (eT !== null && xT !== null && xT >= eT) {
        connSeries.setData(
          eT === xT
            ? [{ time: eT as UTCTimestamp, value: selectedTrade.entry_price }]
            : [
                { time: eT as UTCTimestamp, value: selectedTrade.entry_price },
                { time: xT as UTCTimestamp, value: selectedTrade.lot2_exit_price },
              ],
        );
      } else {
        connSeries.setData([]);
      }

      nextLines.push(
        cSeries.createPriceLine({
          price: selectedTrade.entry_price,
          color: "#06B6D4",
          lineWidth: 1,
          lineStyle: LineStyle.Solid,
          axisLabelVisible: true,
          title: `Entry #${selectedTrade.trade_id}`,
        }),
        cSeries.createPriceLine({
          price: selectedTrade.initial_sl,
          color: "#EF4444",
          lineWidth: 1,
          lineStyle: LineStyle.Dashed,
          axisLabelVisible: true,
          title: "Initial SL",
        }),
        cSeries.createPriceLine({
          price: selectedTrade.lot1_target,
          color: "#10B981",
          lineWidth: 1,
          lineStyle: LineStyle.Dotted,
          axisLabelVisible: true,
          title: "Lot 1 Target",
        }),
      );

      // Smoothly pan & zoom to selected trade candle range
      const idxStart = findBarIndex(candles, eT);
      const idxEnd = findBarIndex(candles, xT);
      if (idxStart >= 0 && idxEnd >= 0) {
        try {
          chart.timeScale().setVisibleLogicalRange({
            from: Math.max(0, idxStart - 18),
            to: Math.min(candles.length - 1, Math.max(idxEnd, idxStart) + 18),
          });
        } catch {
          chart.timeScale().fitContent();
        }
      }
    } else {
      connSeries.setData([]);
      chart.timeScale().fitContent();
    }
    priceLinesRef.current = nextLines;
  }, [candles, markers, selectedTrade, interval]);

  const riskPts = selectedTrade
    ? Math.abs(selectedTrade.entry_price - selectedTrade.initial_sl)
    : 0;
  const rewardPts = selectedTrade
    ? Math.abs(selectedTrade.lot1_target - selectedTrade.entry_price)
    : 0;
  const rrRatio = riskPts > 0 ? rewardPts / riskPts : 0;

  return (
    <div
      className="flex h-full flex-col overflow-hidden rounded-lg border border-[#1E2430] bg-[#0B0F17]"
      data-testid="backtest-trade-chart"
    >
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[#1E2430] px-3 py-1.5 text-[11px]">
        <div className="flex flex-wrap items-center gap-2 tabular-mono">
          <span className="font-sans font-semibold text-white">
            {symbol} • {interval} Strategy Tester Chart
          </span>

          {onIntervalChange && (
            <div
              role="group"
              aria-label="Backtest Chart Timeframe"
              data-testid="backtest-chart-tf-switcher"
              className="inline-flex items-center rounded-md border border-[#2A3142] bg-[#111827] p-0.5 text-[10px]"
            >
              {BACKTEST_CHART_INTERVALS.map((iv) => {
                const active = iv === interval;
                return (
                  <button
                    key={iv}
                    type="button"
                    aria-pressed={active}
                    data-testid={`bt-tf-${iv}`}
                    disabled={isLoading && active}
                    onClick={() => onIntervalChange(iv)}
                    className={`rounded px-2 py-0.5 font-semibold transition ${
                      active
                        ? "bg-[#06B6D4] text-slate-950"
                        : "text-slate-300 hover:bg-[#161F30] hover:text-white"
                    }`}
                  >
                    {iv}
                  </button>
                );
              })}
            </div>
          )}

          <span className="rounded bg-[#161F30] px-1.5 py-0.5 text-[10px] text-slate-300">
            {trades.length} trade(s)
          </span>

          {candles.length > 0 && trades.length > 0 && (
            <button
              type="button"
              data-testid="bt-fit-all-trades"
              onClick={() => chartRef.current?.timeScale().fitContent()}
              className="rounded border border-[#2A3142] bg-[#111827] px-2 py-0.5 text-[10px] font-semibold text-cyan-300 hover:border-cyan-400 hover:text-white"
            >
              Fit All Trades
            </button>
          )}
          {selectedTrade && (
            <>
              <span
                className={`rounded px-1.5 py-0.5 text-[10px] font-bold ${
                  selectedTrade.direction === "LONG"
                    ? "bg-emerald-500/20 text-emerald-300"
                    : "bg-rose-500/20 text-rose-300"
                }`}
              >
                {selectedTrade.direction} #{selectedTrade.trade_id}
              </span>
              {selectedTrade.r2_trigger_tag && selectedTrade.r2_trigger_tag !== "NONE" && (
                <span className="rounded bg-cyan-500/15 px-1.5 py-0.5 text-[10px] text-cyan-300">
                  {selectedTrade.r2_trigger_tag}
                </span>
              )}
              {selectedTrade.r5_confluence_grade && (
                <span className="rounded bg-amber-500/15 px-1.5 py-0.5 text-[10px] text-amber-300">
                  R5 Grade {selectedTrade.r5_confluence_grade}
                </span>
              )}
            </>
          )}
        </div>

        {selectedTrade && (
          <div
            className="flex flex-wrap items-center gap-2 text-[10px] tabular-mono"
            data-testid="backtest-rr-bracket"
          >
            <span className="rounded border border-rose-500/40 bg-rose-500/15 px-2 py-0.5 text-rose-200">
              Risk: {formatNum(selectedTrade.entry_price)} → SL {formatNum(selectedTrade.initial_sl)} (-{formatNum(riskPts)})
            </span>
            <span className="rounded border border-emerald-500/40 bg-emerald-500/15 px-2 py-0.5 text-emerald-200">
              Reward: → T1 {formatNum(selectedTrade.lot1_target)} (+{formatNum(rewardPts)} | {formatNum(rrRatio, 2)}R)
            </span>
            <span
              className={`font-bold ${
                selectedTrade.net_pnl >= 0 ? "text-[#10B981]" : "text-[#EF4444]"
              }`}
            >
              {formatInr(selectedTrade.net_pnl)} ({formatNum(selectedTrade.realized_r)}R)
            </span>
          </div>
        )}
      </div>

      {selectedTrade && (
        <div
          data-testid="selected-trade-details-strip"
          className="flex flex-wrap items-center justify-between gap-2 border-b border-[#1E2430] bg-[#0E131D] px-3 py-1.5 text-[10px] tabular-mono text-slate-300"
        >
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
            <span>
              <span className="text-slate-400">Entry:</span>{" "}
              <strong className="text-slate-100">
                {formatIstDateTime(selectedTrade.entry_time_utc)}
              </strong>
            </span>
            {selectedTrade.lot1_exit_price !== null && selectedTrade.lot1_exit_time_utc && (
              <span>
                <span className="text-slate-400">Lot 1 Exit:</span>{" "}
                <strong className="text-cyan-300">
                  {formatIstDateTime(selectedTrade.lot1_exit_time_utc)}
                </strong>
              </span>
            )}
            <span>
              <span className="text-slate-400">Final Exit:</span>{" "}
              <strong className="text-slate-100">
                {formatIstDateTime(selectedTrade.exit_time_utc)}
              </strong>
            </span>
            <span>
              <span className="text-slate-400">Duration:</span>{" "}
              <strong className="text-amber-200">
                {formatHoldingDuration(selectedTrade.entry_time_utc, selectedTrade.exit_time_utc)}
              </strong>
            </span>
          </div>
          <span className="text-slate-400">
            R:R {formatNum(rrRatio, 2)} • Net{" "}
            <strong
              className={
                selectedTrade.net_pnl >= 0 ? "text-[#10B981]" : "text-[#EF4444]"
              }
            >
              {formatInr(selectedTrade.net_pnl)}
            </strong>{" "}
            ({formatNum(selectedTrade.realized_r)}R)
          </span>
        </div>
      )}

      {isLoading && candles.length === 0 ? (
        <div
          className="animate-pulse bg-[#0B0F17]"
          style={{ height }}
        />
      ) : candles.length === 0 ? (
        <div
          className="flex items-center justify-center p-6 text-xs text-slate-400"
          style={{ height }}
        >
          No {interval} candles available for {symbol}. Run a backtest or choose another timeframe ({BACKTEST_CHART_INTERVALS.join(" / ")}).
        </div>
      ) : canvasUnavailable ? (
        <div
          className="flex flex-col justify-center gap-1 px-4 py-3 text-xs text-slate-300 tabular-mono"
          style={{ height }}
          data-testid="backtest-chart-fallback"
        >
          <div className="font-semibold text-white">
            Trade Chart Preview ({symbol} • {candles.length} bars • {trades.length} markers)
          </div>
          {selectedTrade && (
            <div className="text-[11px] text-cyan-300">
              Focused Trade #{selectedTrade.trade_id}: {selectedTrade.direction}{" "}
              {formatNum(selectedTrade.entry_price)} → {formatNum(selectedTrade.lot2_exit_price)} •{" "}
              {formatInr(selectedTrade.net_pnl)}
            </div>
          )}
        </div>
      ) : (
        <div className="relative" style={{ height, width: "100%" }}>
          <div ref={containerRef} style={{ height, width: "100%" }} />
          <ChartZoomControls
            className="absolute bottom-2 left-1/2 z-10 -translate-x-1/2"
            onZoomIn={() => zoomChartLogicalRange(chartRef.current, "in", candles.length)}
            onZoomOut={() => zoomChartLogicalRange(chartRef.current, "out", candles.length)}
            onReset={() => resetChartView(chartRef.current)}
          />
        </div>
      )}
    </div>
  );
}
