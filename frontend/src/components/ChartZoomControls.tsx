import { ArrowRightToLine, RotateCcw, ZoomIn, ZoomOut } from "lucide-react";
import type { IChartApi } from "lightweight-charts";

export function zoomChartLogicalRange(
  chart: IChartApi | null,
  direction: "in" | "out",
  totalBars: number,
): void {
  if (!chart || totalBars <= 0) return;
  const ts = chart.timeScale();
  const range = ts.getVisibleLogicalRange();
  if (!range) return;
  const span = Math.max(4, range.to - range.from);
  // Narrow by ~25% when zooming in; expand by ~33% when zooming out (anchor right edge)
  const factor = direction === "in" ? 0.75 : 1.3333;
  const nextSpan = Math.min(Math.max(5, span * factor), Math.max(totalBars, 10));
  const anchorRight = Math.min(totalBars - 1, range.to);
  const nextFrom = Math.max(0, anchorRight - nextSpan);
  const nextTo = Math.min(totalBars - 1, nextFrom + nextSpan);
  try {
    ts.setVisibleLogicalRange({ from: nextFrom, to: nextTo });
  } catch {
    ts.fitContent();
  }
}

export function resetChartView(chart: IChartApi | null): void {
  if (!chart) return;
  try {
    chart.priceScale("right").applyOptions({ autoScale: true });
    chart.timeScale().fitContent();
  } catch {
    // Ignore reset errors during unmount
  }
}

interface ChartZoomControlsProps {
  onZoomIn: () => void;
  onZoomOut: () => void;
  onReset: () => void;
  className?: string;
}

export function ChartZoomControls({
  onZoomIn,
  onZoomOut,
  onReset,
  className = "",
}: ChartZoomControlsProps) {
  return (
    <div
      role="group"
      aria-label="Chart Zoom Controls"
      className={`inline-flex items-center gap-0.5 rounded-lg border border-[#2A3142]/90 bg-[#0B0F17]/85 p-0.5 shadow-md backdrop-blur-xs ${className}`}
    >
      <button
        type="button"
        data-testid="chart-zoom-in"
        title="Zoom In"
        aria-label="Zoom In"
        onClick={onZoomIn}
        className="rounded p-1 text-slate-300 transition hover:bg-[#161F30] hover:text-cyan-300"
      >
        <ZoomIn className="h-3.5 w-3.5" aria-hidden="true" />
      </button>
      <button
        type="button"
        data-testid="chart-zoom-out"
        title="Zoom Out"
        aria-label="Zoom Out"
        onClick={onZoomOut}
        className="rounded p-1 text-slate-300 transition hover:bg-[#161F30] hover:text-cyan-300"
      >
        <ZoomOut className="h-3.5 w-3.5" aria-hidden="true" />
      </button>
      <button
        type="button"
        data-testid="chart-zoom-reset"
        title="Reset View"
        aria-label="Reset View"
        onClick={onReset}
        className="rounded p-1 text-slate-300 transition hover:bg-[#161F30] hover:text-emerald-300"
      >
        <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
      </button>
    </div>
  );
}

interface JumpToLatestButtonProps {
  visible: boolean;
  onClick: () => void;
  className?: string;
}

export function JumpToLatestButton({
  visible,
  onClick,
  className = "",
}: JumpToLatestButtonProps) {
  if (!visible) return null;
  return (
    <button
      type="button"
      data-testid="chart-jump-latest-btn"
      title="Jump to latest bar"
      aria-label="Jump to latest bar"
      onClick={onClick}
      className={`flex h-7 w-7 items-center justify-center rounded-full border border-[#2A3142] bg-[#0B0F17]/90 text-slate-200 shadow-md backdrop-blur-xs transition hover:border-[#2962ff] hover:text-white ${className}`}
    >
      <ArrowRightToLine className="h-3.5 w-3.5" aria-hidden="true" />
    </button>
  );
}

interface AutoScalePillProps {
  visible: boolean;
  onClick: () => void;
  className?: string;
}

export function AutoScalePill({
  visible,
  onClick,
  className = "",
}: AutoScalePillProps) {
  if (!visible) return null;
  return (
    <button
      type="button"
      data-testid="chart-autoscale-pill"
      title="Reset Y-axis auto-scale"
      aria-label="Auto scale"
      onClick={onClick}
      className={`rounded bg-[#2962ff] px-2 py-0.5 text-[10px] font-bold text-white shadow-md transition hover:bg-[#1d4ed8] ${className}`}
    >
      Auto
    </button>
  );
}
