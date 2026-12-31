import {
  ArrowUpRight,
  Eraser,
  Magnet,
  Minus,
  MousePointer2,
  MoveRight,
  Redo2,
  Ruler,
  SlidersHorizontal,
  Square,
  Trash2,
  TrendingDown,
  TrendingUp,
  Type,
  Undo2,
} from "lucide-react";

import type { DrawingToolId } from "../types/api";

interface ChartDrawingRailProps {
  activeTool: DrawingToolId;
  magnetEnabled: boolean;
  canUndo: boolean;
  canRedo: boolean;
  hasSelection: boolean;
  hasDrawings: boolean;
  onSelectTool: (tool: DrawingToolId) => void;
  onToggleMagnet: () => void;
  onUndo: () => void;
  onRedo: () => void;
  onDeleteSelected: () => void;
  onClearAll: () => void;
}

const TOOLS: ReadonlyArray<{
  id: DrawingToolId;
  label: string;
  shortcut?: string;
  icon: typeof MousePointer2;
}> = [
  { id: "cursor", label: "Cursor", shortcut: "Esc", icon: MousePointer2 },
  { id: "trendline", label: "Trend line", icon: ArrowUpRight },
  { id: "ray", label: "Ray", icon: MoveRight },
  { id: "hline", label: "Horizontal line", icon: Minus },
  { id: "rect", label: "Rectangle", icon: Square },
  { id: "fib", label: "Fib retracement", icon: SlidersHorizontal },
  { id: "long_pos", label: "Long Position (R/R)", icon: TrendingUp },
  { id: "short_pos", label: "Short Position (R/R)", icon: TrendingDown },
  { id: "measure", label: "Measure", icon: Ruler },
  { id: "text", label: "Text", icon: Type },
];

export function ChartDrawingRail({
  activeTool,
  magnetEnabled,
  canUndo,
  canRedo,
  hasSelection,
  hasDrawings,
  onSelectTool,
  onToggleMagnet,
  onUndo,
  onRedo,
  onDeleteSelected,
  onClearAll,
}: ChartDrawingRailProps) {
  return (
    <aside
      aria-label="Chart Drawing Tools"
      data-testid="chart-drawing-rail"
      className="flex w-[46px] shrink-0 flex-col items-center gap-1 rounded-lg border border-[#1E2430] bg-[#0B0F17] py-1.5"
    >
      {TOOLS.map((tool) => {
        const Icon = tool.icon;
        const active = activeTool === tool.id;
        return (
          <button
            key={tool.id}
            type="button"
            data-testid={`draw-tool-${tool.id}`}
            title={tool.shortcut ? `${tool.label} (${tool.shortcut})` : tool.label}
            aria-label={tool.label}
            aria-pressed={active}
            onClick={() => onSelectTool(tool.id)}
            className={`flex h-[34px] w-[36px] items-center justify-center rounded-md transition ${
              active
                ? "bg-[#2962ff] text-white shadow-sm"
                : "text-slate-400 hover:bg-[#161F30] hover:text-slate-100"
            }`}
          >
            <Icon className="h-4 w-4" aria-hidden="true" />
          </button>
        );
      })}

      <div className="my-1 h-px w-7 bg-[#1E2430]" />

      <button
        type="button"
        data-testid="draw-tool-magnet"
        title="Magnet: snap to OHLC"
        aria-label="Magnet snap to OHLC"
        aria-pressed={magnetEnabled}
        onClick={onToggleMagnet}
        className={`flex h-[34px] w-[36px] items-center justify-center rounded-md transition ${
          magnetEnabled
            ? "bg-[#2962ff] text-white shadow-sm"
            : "text-slate-400 hover:bg-[#161F30] hover:text-slate-100"
        }`}
      >
        <Magnet className="h-4 w-4" aria-hidden="true" />
      </button>

      <button
        type="button"
        data-testid="draw-undo-btn"
        title="Undo (Ctrl+Z)"
        aria-label="Undo drawing"
        disabled={!canUndo}
        onClick={onUndo}
        className="flex h-[34px] w-[36px] items-center justify-center rounded-md text-slate-300 transition hover:bg-[#161F30] hover:text-white disabled:cursor-not-allowed disabled:opacity-35"
      >
        <Undo2 className="h-4 w-4" aria-hidden="true" />
      </button>

      <button
        type="button"
        data-testid="draw-redo-btn"
        title="Redo (Ctrl+Y)"
        aria-label="Redo drawing"
        disabled={!canRedo}
        onClick={onRedo}
        className="flex h-[34px] w-[36px] items-center justify-center rounded-md text-slate-300 transition hover:bg-[#161F30] hover:text-white disabled:cursor-not-allowed disabled:opacity-35"
      >
        <Redo2 className="h-4 w-4" aria-hidden="true" />
      </button>

      <button
        type="button"
        data-testid="draw-delete-selected-btn"
        title="Delete Selected (Del/Backspace)"
        aria-label="Delete selected drawing"
        disabled={!hasSelection}
        onClick={onDeleteSelected}
        className="flex h-[34px] w-[36px] items-center justify-center rounded-md text-slate-300 transition hover:bg-rose-500/20 hover:text-rose-300 disabled:cursor-not-allowed disabled:opacity-35"
      >
        <Trash2 className="h-4 w-4" aria-hidden="true" />
      </button>

      <button
        type="button"
        data-testid="draw-clear-all-btn"
        title="Clear All Drawings"
        aria-label="Clear all drawings"
        disabled={!hasDrawings}
        onClick={onClearAll}
        className="flex h-[34px] w-[36px] items-center justify-center rounded-md text-slate-400 transition hover:bg-rose-500/20 hover:text-rose-300 disabled:cursor-not-allowed disabled:opacity-35"
      >
        <Eraser className="h-4 w-4" aria-hidden="true" />
      </button>
    </aside>
  );
}
