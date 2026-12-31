import { useEffect, useState } from "react";

import type { QuantPulseApiClient } from "../api/client";
import { ApiError } from "../api/client";
import type {
  ChartCandlePoint,
  ChartDrawingRecord,
  ChartFxConfig,
  ChartInterval,
  ChartPaneConfig,
  ChartSeriesResponse,
  DrawingToolId,
  Exchange,
  Segment,
} from "../types/api";
import {
  LightweightChartPanel,
  type ChartPriceLevels,
  type SyncedVisibleRange,
} from "./LightweightChartPanel";

const PANE_INTERVALS: readonly ChartInterval[] = ["1M", "1W", "1D", "1H", "15m"];

interface ChartPaneBoxProps {
  pane: ChartPaneConfig;
  isActive: boolean;
  compact: boolean;
  height: number;
  api: QuantPulseApiClient;
  exchange: Exchange;
  segment: Segment;
  fxConfig: ChartFxConfig;
  pane2Indicator: "obv" | "adx14";
  levels?: ChartPriceLevels;
  refreshSeq?: number;
  asOf: string | null;
  replayActive: boolean;
  replayCutMode: boolean;
  drawings: ChartDrawingRecord[];
  drawingsVisible: boolean;
  activeTool: DrawingToolId;
  magnetEnabled: boolean;
  selectedDrawingId: string | null;
  syncedCrosshairTime: number | null;
  syncedVisibleRange: SyncedVisibleRange | null;
  onActivate: () => void;
  onChangeSymbol: (nextSymbol: string) => void;
  onChangeInterval: (nextInterval: ChartInterval) => void;
  onUpdateFx: (patch: Partial<ChartFxConfig>) => void;
  onSelectDrawing: (id: string | null) => void;
  onCommitDrawing: (drawing: ChartDrawingRecord) => void;
  onUpdateDrawing: (drawing: ChartDrawingRecord) => void;
  onToggleDrawingsVisible: () => void;
  onClearDrawings: () => void;
  onToolAutoReset: () => void;
  onPreviewRrSize: (
    entry: number,
    stop: number,
    direction: "LONG" | "SHORT",
  ) => Promise<string | null>;
  onSelectReplayCut: (candle: ChartCandlePoint) => void;
  onLocalCrosshairTime: (timeSec: number | null) => void;
  onLocalVisibleRange: (fromSec: number, toSec: number) => void;
  onDataLoaded?: (res: ChartSeriesResponse, wasReplayFetch: boolean) => void;
  onRegisterScreenshot: (getter: (() => HTMLCanvasElement | null) | null) => void;
}

export function ChartPaneBox({
  pane,
  isActive,
  compact,
  height,
  api,
  exchange,
  segment,
  fxConfig,
  pane2Indicator,
  levels,
  refreshSeq = 0,
  asOf,
  replayActive,
  replayCutMode,
  drawings,
  drawingsVisible,
  activeTool,
  magnetEnabled,
  selectedDrawingId,
  syncedCrosshairTime,
  syncedVisibleRange,
  onActivate,
  onChangeSymbol,
  onChangeInterval,
  onUpdateFx,
  onSelectDrawing,
  onCommitDrawing,
  onUpdateDrawing,
  onToggleDrawingsVisible,
  onClearDrawings,
  onToolAutoReset,
  onPreviewRrSize,
  onSelectReplayCut,
  onLocalCrosshairTime,
  onLocalVisibleRange,
  onDataLoaded,
  onRegisterScreenshot,
}: ChartPaneBoxProps) {
  const [chartData, setChartData] = useState<ChartSeriesResponse | null>(null);
  const [isLoading, setIsLoading] = useState<boolean>(true);
  const [error, setError] = useState<string | null>(null);
  const [symDraft, setSymDraft] = useState<string>(pane.symbol);

  useEffect(() => {
    setSymDraft(pane.symbol);
  }, [pane.symbol]);

  useEffect(() => {
    const controller = new AbortController();
    setIsLoading(true);
    setError(null);

    const timer = setTimeout(
      () => {
        api
          .fetchChartSeries(
            {
              exchange,
              segment,
              interval: pane.interval,
              symbol: pane.symbol,
              limit: 300,
              emaFast: fxConfig.emaFastPeriod,
              emaSlow: fxConfig.emaSlowPeriod,
              smaPeriod: fxConfig.smaPeriod,
              bbPeriod: fxConfig.bbPeriod,
              bbStd: fxConfig.bbStd,
              rsiPeriod: fxConfig.rsiPeriod,
              rsiMaPeriod: fxConfig.rsiMaPeriod ?? 14,
              divRsiSource: fxConfig.divRsiSource ?? "active",
              adxPeriod: fxConfig.adxPeriod,
              atrPeriod: fxConfig.atrPeriod ?? 5,
              asOf: asOf ?? undefined,
            },
            controller.signal,
          )
          .then((res) => {
            if (controller.signal.aborted) return;
            setChartData(res);
            onDataLoaded?.(res, Boolean(asOf));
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
      },
      asOf ? 60 : 0,
    );

    return () => {
      clearTimeout(timer);
      controller.abort();
    };
  }, [
    api,
    exchange,
    segment,
    pane.symbol,
    pane.interval,
    fxConfig.emaFastPeriod,
    fxConfig.emaSlowPeriod,
    fxConfig.smaPeriod,
    fxConfig.bbPeriod,
    fxConfig.bbStd,
    fxConfig.rsiPeriod,
    fxConfig.rsiMaPeriod,
    fxConfig.divRsiSource,
    fxConfig.adxPeriod,
    fxConfig.atrPeriod,
    asOf,
    refreshSeq,
  ]);

  return (
    <div
      data-testid={`chart-pane-${pane.id}`}
      data-active={isActive ? "true" : "false"}
      onMouseDown={onActivate}
      className={`flex min-w-0 flex-col rounded-xl bg-[#0E131D] p-1.5 transition-colors ${
        isActive ? "border-[1.5px] border-[#2962ff]" : "border border-[#1E2430]"
      }`}
    >
      {/* Compact Per-Box Header (Symbol + Independent TF Selector) */}
      <div className="mb-1 flex flex-wrap items-center justify-between gap-1 px-1">
        <form
          onSubmit={(e) => {
            e.preventDefault();
            const clean = symDraft.trim().toUpperCase();
            if (clean) onChangeSymbol(clean);
          }}
          className="flex items-center gap-1"
        >
          <input
            type="text"
            aria-label={`Symbol for pane ${pane.id}`}
            data-testid={`pane-symbol-input-${pane.id}`}
            value={symDraft}
            onChange={(e) => setSymDraft(e.target.value.toUpperCase())}
            onBlur={() => {
              const clean = symDraft.trim().toUpperCase();
              if (clean && clean !== pane.symbol) onChangeSymbol(clean);
            }}
            className="tabular-mono w-24 rounded border border-[#2A3142] bg-[#0B0F17] px-1.5 py-0.5 text-[11px] font-bold text-slate-100 uppercase focus:border-[#2962ff] focus:outline-none"
          />
          {replayActive && asOf && (
            <span className="rounded bg-[#2962ff]/20 px-1.5 py-0.5 text-[9px] font-bold text-blue-300">
              REPLAY
            </span>
          )}
        </form>

        <div className="flex items-center rounded border border-[#1F2937] bg-[#0B0F17] p-0.5">
          {PANE_INTERVALS.map((tf) => (
            <button
              key={tf}
              type="button"
              data-testid={`pane-tf-${pane.id}-${tf}`}
              onClick={() => onChangeInterval(tf)}
              className={`tabular-mono rounded px-1.5 py-0.5 text-[10px] font-semibold transition ${
                pane.interval === tf
                  ? "bg-[#2962ff] text-white"
                  : "text-slate-400 hover:text-slate-100"
              }`}
            >
              {tf}
            </button>
          ))}
        </div>
      </div>

      {error && (
        <div
          role="alert"
          className="mb-1 rounded border border-red-500/40 bg-red-950/40 px-2 py-1 text-[11px] text-red-200"
        >
          {error}
        </div>
      )}

      <LightweightChartPanel
        candles={chartData?.candles ?? []}
        candleMarkers={chartData?.candle_markers ?? []}
        rsiDivergences={chartData?.rsi_divergences ?? []}
        multiPane={!compact}
        pane2Indicator={pane2Indicator}
        levels={levels}
        height={height}
        obvState={chartData?.obv_state ?? "CLOSED"}
        isLoading={isLoading}
        fxConfig={fxConfig}
        onUpdateFx={onUpdateFx}
        compactMode={compact}
        drawings={drawings}
        drawingsVisible={drawingsVisible}
        activeTool={isActive ? activeTool : "cursor"}
        magnetEnabled={magnetEnabled}
        selectedDrawingId={isActive ? selectedDrawingId : null}
        onSelectDrawing={onSelectDrawing}
        onCommitDrawing={onCommitDrawing}
        onUpdateDrawing={onUpdateDrawing}
        onToggleDrawingsVisible={onToggleDrawingsVisible}
        onClearDrawings={onClearDrawings}
        onToolAutoReset={onToolAutoReset}
        onPreviewRrSize={onPreviewRrSize}
        replayActive={replayActive}
        replayCutMode={isActive && replayCutMode}
        onSelectReplayCut={onSelectReplayCut}
        syncedCrosshairTime={syncedCrosshairTime}
        onLocalCrosshairTime={onLocalCrosshairTime}
        syncedVisibleRange={syncedVisibleRange}
        onLocalVisibleRange={onLocalVisibleRange}
        onRegisterScreenshot={onRegisterScreenshot}
      />
    </div>
  );
}
