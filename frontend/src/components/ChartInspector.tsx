import { useCallback, useEffect, useRef, useState } from "react";
import {
  ArrowLeft,
  Calendar,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Clock,
  SlidersHorizontal,
  XCircle,
} from "lucide-react";

import type { QuantPulseApiClient } from "../api/client";
import { ApiError } from "../api/client";
import { formatInr, formatIstDateTime, formatNum, formatTriggerDateMeta, getStyleMeta } from "../constants/styles";
import { useQuantStore } from "../store/useQuantStore";
import type {
  ChartInterval,
  ChartSeriesResponse,
  CircuitState,
  Direction,
  Exchange,
  LiveTickItem,
  PaperTradeRow,
  ScreenerSignalRow,
  Segment,
  StyleProfile,
} from "../types/api";
import { LightweightChartPanel } from "./LightweightChartPanel";
import { PaperTradeTicket } from "./PaperTradeTicket";

const INTERVALS: readonly ChartInterval[] = ["1m", "3m", "5m", "15m", "30m", "1H", "1D", "1W", "1M"];

interface ChartInspectorProps {
  api: QuantPulseApiClient;
  symbol: string;
  exchange: Exchange;
  segment: Segment;
  styleProfile: StyleProfile;
  selectedSignal: ScreenerSignalRow | null;
  isFeedStale: boolean;
  circuitState: CircuitState | null;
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

export function ChartInspector({
  api,
  symbol,
  exchange,
  segment,
  styleProfile,
  selectedSignal,
  isFeedStale,
  circuitState,
  latestTick,
  preservedCount = 0,
  onBackToScreener,
  onSymbolChange,
  onStepSymbol,
}: ChartInspectorProps) {
  const { chartFx, updateChartFx, fxDrawerOpen, setFxDrawerOpen, strategyKey } = useQuantStore();
  const styleMeta = getStyleMeta(styleProfile);
  const [interval, setInterval] = useState<ChartInterval>(styleMeta.execTf);
  const [pane2Indicator, setPane2Indicator] = useState<"obv" | "adx14">("obv");
  const [chartData, setChartData] = useState<ChartSeriesResponse | null>(null);
  const [isLoading, setIsLoading] = useState<boolean>(true);
  const [error, setError] = useState<string | null>(null);
  const [symbolInput, setSymbolInput] = useState<string>(symbol);
  const [showTicketDrawer, setShowTicketDrawer] = useState<boolean>(true);
  const [directionOverride, setDirectionOverride] = useState<Direction | null>(null);
  const [isSyncingCandles, setIsSyncingCandles] = useState<boolean>(false);
  const [activePaperTrade, setActivePaperTrade] = useState<PaperTradeRow | null>(null);
  const paperReqIdRef = useRef(0);

  const refreshActivePaperTrades = useCallback(() => {
    const reqId = ++paperReqIdRef.current;
    return api
      .fetchPaperTrades(200)
      .then((res) => {
        if (reqId !== paperReqIdRef.current) return;
        const match = res.trades.find(
          (t) =>
            t.symbol.toUpperCase() === symbol.toUpperCase() &&
            (t.status === "PENDING" || t.status === "OPEN" || t.status === "PARTIAL"),
        );
        setActivePaperTrade(match ?? null);
      })
      .catch(() => {
        if (reqId !== paperReqIdRef.current) return;
        setActivePaperTrade(null);
      });
  }, [api, symbol]);

  useEffect(() => {
    void refreshActivePaperTrades();
    return () => {
      paperReqIdRef.current += 1;
    };
  }, [refreshActivePaperTrades]);
  const [syncNotice, setSyncNotice] = useState<string | null>(null);

  useEffect(() => {
    setSymbolInput(symbol);
  }, [symbol]);

  useEffect(() => {
    setInterval(styleMeta.execTf);
  }, [styleMeta.execTf]);

  useEffect(() => {
    const controller = new AbortController();
    setIsLoading(true);
    setError(null);

    api
      .fetchChartSeries(
        {
          exchange,
          segment,
          interval,
          symbol,
          limit: 300,
          emaFast: chartFx.emaFastPeriod,
          emaSlow: chartFx.emaSlowPeriod,
          smaPeriod: chartFx.smaPeriod,
          bbPeriod: chartFx.bbPeriod,
          bbStd: chartFx.bbStd,
          rsiPeriod: chartFx.rsiPeriod,
          rsiMaPeriod: chartFx.rsiMaPeriod ?? 14,
          divRsiSource: chartFx.divRsiSource ?? "active",
          adxPeriod: chartFx.adxPeriod,
          atrPeriod: chartFx.atrPeriod ?? 5,
        },
        controller.signal,
      )
      .then((res) => {
        if (!controller.signal.aborted) setChartData(res);
      })
      .catch((err) => {
        if (
          controller.signal.aborted ||
          (err instanceof DOMException && err.name === "AbortError") ||
          (err instanceof Error && err.name === "AbortError")
        ) {
          return;
        }
        setError(err instanceof ApiError ? err.detail : "Failed to load chart candles");
      })
      .finally(() => {
        if (!controller.signal.aborted) setIsLoading(false);
      });

    return () => {
      controller.abort();
    };
  }, [
    api,
    exchange,
    segment,
    interval,
    symbol,
    chartFx.emaFastPeriod,
    chartFx.emaSlowPeriod,
    chartFx.smaPeriod,
    chartFx.bbPeriod,
    chartFx.bbStd,
    chartFx.rsiPeriod,
    chartFx.rsiMaPeriod,
    chartFx.divRsiSource,
    chartFx.adxPeriod,
    chartFx.atrPeriod,
  ]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const target = e.target as HTMLElement | null;
      const tag = target?.tagName?.toLowerCase();
      if (tag === "input" || tag === "textarea" || tag === "select") return;
      if (e.key === "Escape" && !fxDrawerOpen) {
        e.preventDefault();
        onBackToScreener();
      } else if (e.key === "ArrowDown" && onStepSymbol && preservedCount > 1) {
        e.preventDefault();
        onStepSymbol(1);
      } else if (e.key === "ArrowUp" && onStepSymbol && preservedCount > 1) {
        e.preventDefault();
        onStepSymbol(-1);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [fxDrawerOpen, onBackToScreener, onStepSymbol, preservedCount]);

  const candles = chartData?.candles ?? [];
  const lastCandle = candles.length > 0 ? candles[candles.length - 1] : null;
  const obvPendingClose = chartData?.obv_state === "PENDING_CLOSE";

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
  const obvOk = obvPendingClose
    ? null
    : selectedSignal?.obv_status.includes("PASS")
      ? true
      : selectedSignal
        ? false
        : lastCandle?.obv !== null;
  const paTag = selectedSignal?.price_action_tag ?? "Closed-Bar Inspection";

  const latestClosedCandle =
    [...candles].reverse().find((c) => c.is_closed) ?? lastCandle;
  const chartTriggerMeta = formatTriggerDateMeta({
    barCloseUtc:
      selectedSignal?.bar_close_time_utc ??
      latestClosedCandle?.bar_close_time_utc ??
      null,
    triggerDateIst:
      selectedSignal?.trigger_date_ist ?? chartData?.latest_trigger_date_ist ?? null,
    triggerTimeIst:
      selectedSignal?.trigger_time_ist ?? chartData?.latest_trigger_time_ist ?? null,
    entryWindowLabel:
      selectedSignal?.entry_window_label ?? chartData?.entry_window_label ?? null,
    epochSec: latestClosedCandle?.time ?? null,
  });
  const triggerBarState =
    selectedSignal?.bar_state ?? chartData?.latest_bar_state ?? (obvPendingClose ? "PROVISIONAL" : "CONFIRMED");

  return (
    <div className="space-y-4" data-testid="screen-chart-inspector">
      {/* Inspector Header Bar */}
      <div className="bento-card flex flex-wrap items-center justify-between gap-3 px-4 py-3">
        <div className="flex flex-wrap items-center gap-3">
          <button
            type="button"
            onClick={onBackToScreener}
            data-testid="back-to-screener-btn"
            className="inline-flex items-center gap-1.5 rounded-lg border border-[#2A3142] bg-[#0B0F17] px-2.5 py-1.5 text-xs font-medium text-cyan-300 hover:border-cyan-500/50 hover:text-cyan-200"
          >
            <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
            {preservedCount > 0
              ? `Back to Screener (${preservedCount} picks preserved)`
              : "Back to Screener"}
          </button>

          {onStepSymbol && preservedCount > 1 && (
            <div className="inline-flex items-center rounded-lg border border-[#2A3142] bg-[#0B0F17]">
              <button
                type="button"
                aria-label="Previous screener pick"
                onClick={() => onStepSymbol(-1)}
                className="px-1.5 py-1.5 text-slate-300 hover:text-white"
              >
                <ChevronUp className="h-3.5 w-3.5" />
              </button>
              <button
                type="button"
                aria-label="Next screener pick"
                onClick={() => onStepSymbol(1)}
                className="border-l border-[#2A3142] px-1.5 py-1.5 text-slate-300 hover:text-white"
              >
                <ChevronDown className="h-3.5 w-3.5" />
              </button>
            </div>
          )}

          <form
            onSubmit={(e) => {
              e.preventDefault();
              const clean = symbolInput.trim().toUpperCase();
              if (clean) onSymbolChange(clean);
            }}
            className="flex items-center gap-2"
          >
            <input
              type="text"
              aria-label="Chart symbol"
              value={symbolInput}
              onChange={(e) => setSymbolInput(e.target.value)}
              className="tabular-mono w-36 rounded-lg border border-[#1F2937] bg-[#0B0F17] px-2.5 py-1 text-xs font-bold text-slate-100 uppercase"
            />
            <button
              type="submit"
              className="rounded-lg border border-[#1F2937] bg-[#0B0F17] px-2.5 py-1 text-xs font-semibold text-cyan-300 hover:border-cyan-500/50"
            >
              Load
            </button>
            <button
              type="button"
              disabled={isSyncingCandles}
              onClick={async () => {
                setIsSyncingCandles(true);
                setError(null);
                setSyncNotice(null);
                try {
                  const res = await api.backfillCandles({
                    symbols: [symbol],
                    exchange,
                    segment,
                  });
                  setSyncNotice(`Synced ${res.total_bars_saved} Groww candles (${symbol}).`);
                  const refreshed = await api.fetchChartSeries({
                    exchange,
                    segment,
                    interval,
                    symbol,
                    limit: 300,
                    emaFast: chartFx.emaFastPeriod,
                    emaSlow: chartFx.emaSlowPeriod,
                    smaPeriod: chartFx.smaPeriod,
                    bbPeriod: chartFx.bbPeriod,
                    bbStd: chartFx.bbStd,
                    rsiPeriod: chartFx.rsiPeriod,
                    rsiMaPeriod: chartFx.rsiMaPeriod ?? 14,
                    divRsiSource: chartFx.divRsiSource ?? "active",
                    adxPeriod: chartFx.adxPeriod,
                    atrPeriod: chartFx.atrPeriod ?? 5,
                  });
                  setChartData(refreshed);
                } catch (err) {
                  setError(err instanceof ApiError ? err.detail : "Candle sync failed");
                } finally {
                  setIsSyncingCandles(false);
                }
              }}
              className="rounded border border-[#1F2937] bg-[#0B0F17] px-2.5 py-1 text-xs font-semibold text-emerald-300 hover:border-emerald-500/40 disabled:opacity-60"
            >
              {isSyncingCandles ? "Syncing…" : "Sync Candles"}
            </button>
          </form>

          <span className="rounded border border-[#1F2937] bg-[#0B0F17] px-2 py-1 text-xs text-slate-300">
            {exchange} • {segment} • {styleMeta.trendTf} + {styleMeta.momentumTf} + {styleMeta.execTf} Synced
          </span>

          {latestTick && (
            <span className="tabular-mono rounded border border-[#10B981]/40 bg-[#10B981]/10 px-2 py-1 text-xs font-semibold text-[#10B981]">
              LTP {formatNum(latestTick.ltp)}
            </span>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <div className="flex items-center rounded-lg border border-[#1F2937] bg-[#0B0F17] p-0.5">
            {INTERVALS.map((tf) => (
              <button
                key={tf}
                type="button"
                onClick={() => setInterval(tf)}
                className={`tabular-mono rounded px-2 py-1 text-[11px] font-semibold transition ${
                  interval === tf
                    ? "bg-[#06B6D4] text-slate-950"
                    : "text-slate-400 hover:text-slate-100"
                }`}
              >
                {tf}
              </button>
            ))}
          </div>

          <div className="flex items-center rounded-lg border border-[#1F2937] bg-[#0B0F17] p-0.5 text-[11px]">
            <button
              type="button"
              onClick={() => setPane2Indicator("obv")}
              className={`rounded px-2.5 py-1 font-semibold ${
                pane2Indicator === "obv" ? "bg-slate-700 text-slate-100" : "text-slate-400"
              }`}
            >
              Pane 2: OBV
            </button>
            <button
              type="button"
              onClick={() => setPane2Indicator("adx14")}
              className={`rounded px-2.5 py-1 font-semibold ${
                pane2Indicator === "adx14" ? "bg-slate-700 text-slate-100" : "text-slate-400"
              }`}
            >
              Pane 2: ADX(14)
            </button>
          </div>

          <button
            type="button"
            data-testid="chart-toggle-patterns-btn"
            onClick={() =>
              updateChartFx({ candlePatterns: chartFx.candlePatterns === false })
            }
            className={`rounded-lg border px-2 py-1 text-[11px] font-semibold transition ${
              chartFx.candlePatterns !== false
                ? "border-emerald-500/45 bg-emerald-500/15 text-emerald-300"
                : "border-[#1F2937] bg-[#0B0F17] text-slate-400 hover:text-slate-200"
            }`}
          >
            Patterns
          </button>

          <button
            type="button"
            data-testid="chart-toggle-rsi-div-btn"
            onClick={() =>
              updateChartFx({ rsiDivergence: chartFx.rsiDivergence === false })
            }
            className={`rounded-lg border px-2 py-1 text-[11px] font-semibold transition ${
              chartFx.rsiDivergence !== false
                ? "border-cyan-500/45 bg-cyan-500/15 text-cyan-300"
                : "border-[#1F2937] bg-[#0B0F17] text-slate-400 hover:text-slate-200"
            }`}
          >
            RSI Div
          </button>

          <button
            type="button"
            onClick={() => setFxDrawerOpen(true)}
            data-testid="chart-fx-btn"
            className="inline-flex items-center gap-1.5 rounded-lg border border-cyan-500/40 bg-cyan-500/10 px-2.5 py-1 text-xs font-semibold text-cyan-300 hover:bg-cyan-500/20"
          >
            <SlidersHorizontal className="h-3.5 w-3.5" aria-hidden="true" />
            fx Indicators &amp; Strategies
          </button>
        </div>
      </div>

      {syncNotice && (
        <div role="status" className="rounded-lg border border-[#10B981]/40 bg-[#10B981]/12 px-4 py-2 text-xs text-emerald-100">
          {syncNotice}
        </div>
      )}

      {/* Main 3-Pane Chart + 5-Param HUD Bento */}
      <div className="grid grid-cols-1 gap-4 xl:grid-cols-12">
        <div className="bento-card p-3 xl:col-span-9">
          {/* Trade Trigger Date / Formation Day Banner Directly Above Chart */}
          {chartTriggerMeta && (
            <div
              data-testid="chart-trigger-date-banner"
              className="mb-2.5 flex flex-wrap items-center justify-between gap-2 rounded-lg border border-[#2A3142] bg-[#0B0F17] px-3 py-2 text-xs"
            >
              <div className="flex flex-wrap items-center gap-2.5">
                <span className="inline-flex items-center gap-1.5 text-slate-300">
                  <Calendar className="h-3.5 w-3.5 text-cyan-400" aria-hidden="true" />
                  Trade Trigger Date ({selectedSignal ? "Signal Identified" : "Latest Closed Bar"}):
                </span>
                <strong className="tabular-mono text-white">
                  {chartTriggerMeta.dateLabel} · {chartTriggerMeta.timeLabel}
                </strong>
                <span
                  className={`rounded px-1.5 py-0.5 text-[10px] font-bold ${
                    triggerBarState === "CONFIRMED"
                      ? "bg-[#10B981]/20 text-[#10B981]"
                      : "bg-[#F59E0B]/20 text-[#F59E0B]"
                  }`}
                >
                  {triggerBarState}
                </span>
                {selectedSignal?.entry_price && (
                  <span className="tabular-mono text-slate-300">
                    Trigger:{" "}
                    <strong className="text-cyan-300">
                      {effectiveDirection === "SHORT" ? "SELL STOP" : "BUY STOP"}{" "}
                      {formatNum(selectedSignal.entry_price)}
                    </strong>
                  </span>
                )}
              </div>
              <div className="tabular-mono font-semibold text-emerald-300">
                Plan Order: {chartTriggerMeta.nextSessionLabel}
              </div>
            </div>
          )}

          {error ? (
            <div role="alert" className="rounded-lg border border-red-500/40 bg-red-950/40 p-4 text-xs text-red-200">
              {error}
            </div>
          ) : isLoading ? (
            <div className="min-h-[540px] h-[560px] animate-pulse rounded-lg bg-[#0B0F17]" aria-busy="true" />
          ) : (
            <div className="min-h-[540px]">
              <LightweightChartPanel
                candles={candles}
                candleMarkers={chartData?.candle_markers ?? []}
                rsiDivergences={chartData?.rsi_divergences ?? []}
                multiPane={true}
                pane2Indicator={pane2Indicator}
                height={560}
                obvState={chartData?.obv_state ?? "CLOSED"}
                fxConfig={chartFx}
                onUpdateFx={updateChartFx}
                levels={{
                  direction: effectiveDirection,
                  entryPrice: selectedSignal?.entry_price ?? lastCandle?.close ?? null,
                  stopLoss: selectedSignal?.stop_loss ?? null,
                  lot1Target: selectedSignal?.lot1_target ?? null,
                }}
              />
            </div>
          )}
        </div>

        {/* MASTER 5-Parameter HUD + Docked Paper Ticket */}
        <aside className="flex flex-col gap-4 xl:col-span-3">
          <div className="bento-card p-4" data-testid="sahil-5param-hud">
            <h2 className="border-b border-[#1F2937] pb-2.5 text-sm font-semibold text-slate-100">
              MASTER 5-Parameter HUD
            </h2>

            <div className="mt-3 space-y-2.5 text-xs">
              <div className="rounded-lg border border-[#1F2937] bg-[#0B0F17] p-2.5">
                <div className="flex items-center justify-between">
                  <span className="font-medium text-slate-300">1. Trend</span>
                  <ParamStatusPill ok={adxOk} label={adxOk === true ? "PASS" : adxOk === false ? "REJECT" : "WAIT"} />
                </div>
                <p className="tabular-mono mt-1 text-slate-400">
                  ADX(14): <strong className="text-slate-100">{formatNum(adxVal, 1)}</strong>
                </p>
              </div>

              <div className="rounded-lg border border-[#1F2937] bg-[#0B0F17] p-2.5">
                <div className="flex items-center justify-between">
                  <span className="font-medium text-slate-300">2. Momentum</span>
                  <ParamStatusPill ok={rsiOk} label={rsiOk === true ? "PASS" : rsiOk === false ? "WATCH" : "WAIT"} />
                </div>
                <p className="tabular-mono mt-1 text-slate-400">
                  RSI(5): <strong className="text-slate-100">{formatNum(rsiVal, 1)}</strong>
                </p>
              </div>

              <div className="rounded-lg border border-[#1F2937] bg-[#0B0F17] p-2.5">
                <div className="flex items-center justify-between">
                  <span className="font-medium text-slate-300">3. Volatility</span>
                  <ParamStatusPill ok={lastCandle !== null} label="READY" />
                </div>
                <p className="tabular-mono mt-1 text-slate-400">
                  ATR({chartFx.atrPeriod ?? 5}):{" "}
                  <strong className="text-slate-100">{formatNum(atrVal, 2)}</strong>
                </p>
              </div>

              <div className="rounded-lg border border-[#1F2937] bg-[#0B0F17] p-2.5">
                <div className="flex items-center justify-between">
                  <span className="font-medium text-slate-300">4. Volume (OBV)</span>
                  <ParamStatusPill
                    ok={obvOk}
                    label={obvPendingClose ? "PENDING CLOSE" : obvOk ? "PASS" : "WAIT"}
                  />
                </div>
                <p className="mt-1 text-[11px] text-slate-400">
                  {obvPendingClose
                    ? "Forming bar live: OBV paused until closed-bar reconciliation."
                    : `Status: ${selectedSignal?.obv_status ?? "Closed bars synced"}`}
                </p>
              </div>

              <div className="rounded-lg border border-[#1F2937] bg-[#0B0F17] p-2.5">
                <div className="flex items-center justify-between">
                  <span className="font-medium text-slate-300">5. Price Action</span>
                  <ParamStatusPill
                    ok={
                      Boolean(selectedSignal?.price_action_tag) &&
                      !selectedSignal?.price_action_tag.includes("WAIT") &&
                      !selectedSignal?.price_action_tag.includes("NONE")
                        ? true
                        : null
                    }
                    label={
                      !selectedSignal?.price_action_tag ||
                      selectedSignal.price_action_tag.includes("WAIT") ||
                      selectedSignal.price_action_tag.includes("NONE")
                        ? "WATCH"
                        : "TAGGED"
                    }
                  />
                </div>
                <p className="mt-1 text-slate-200">{paTag}</p>
              </div>
            </div>

            <button
              type="button"
              onClick={() => setShowTicketDrawer((prev) => !prev)}
              className="mt-4 w-full rounded-lg bg-[#10B981] px-3 py-2 text-xs font-bold text-slate-950 transition hover:bg-emerald-400"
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
                <span
                  className={`rounded px-1.5 py-0.5 text-[10px] font-bold ${
                    activePaperTrade.status === "OPEN" || activePaperTrade.status === "PARTIAL"
                      ? "bg-[#10B981]/20 text-[#10B981]"
                      : "bg-[#F59E0B]/20 text-[#F59E0B]"
                  }`}
                >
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
                  activePaperTrade.mtm_unrealized_pnl !== undefined ? (
                    <span
                      className={
                        activePaperTrade.mtm_unrealized_pnl >= 0
                          ? "font-semibold text-[#10B981]"
                          : "font-semibold text-[#EF4444]"
                      }
                    >
                      MTM {formatInr(activePaperTrade.mtm_unrealized_pnl)}
                    </span>
                  ) : (
                    <span className="text-slate-400">L1: {activePaperTrade.lot1_status ?? "—"}</span>
                  )}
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
              symbol={symbol}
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
    </div>
  );
}
