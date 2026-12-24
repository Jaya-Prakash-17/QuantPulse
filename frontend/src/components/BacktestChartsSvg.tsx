import { formatInr, formatNum } from "../constants/styles";
import type { MonteCarloResult } from "../types/api";

export type EquityCurvePoint =
  | number
  | {
      time?: string;
      equity: number;
      drawdown_pct?: number;
    };

interface EquityCurveSvgProps {
  equityCurve: EquityCurvePoint[];
  initialCapital: number;
}

export function EquityCurveSvg({ equityCurve, initialCapital }: EquityCurveSvgProps) {
  const numericCurve = equityCurve
    .map((pt) => (typeof pt === "number" ? pt : pt?.equity))
    .filter((v): v is number => typeof v === "number" && Number.isFinite(v));

  if (numericCurve.length < 2) {
    return (
      <div className="flex h-44 items-center justify-center rounded-lg border border-dashed border-[#1F2937] bg-[#0B0F17] text-xs text-slate-400">
        Run a backtest with executed trades to plot the Equity Curve.
      </div>
    );
  }

  const width = 640;
  const height = 180;
  const padX = 12;
  const padY = 14;
  const minVal = Math.min(initialCapital, ...numericCurve);
  const maxVal = Math.max(initialCapital, ...numericCurve);
  const span = Math.max(1, maxVal - minVal);

  const points = numericCurve.map((val, idx) => {
    const x = padX + (idx / Math.max(1, numericCurve.length - 1)) * (width - padX * 2);
    const y = padY + (1 - (val - minVal) / span) * (height - padY * 2);
    return { x, y };
  });

  const linePath = points
    .map((pt, idx) => `${idx === 0 ? "M" : "L"} ${pt.x.toFixed(1)} ${pt.y.toFixed(1)}`)
    .join(" ");
  const baselineY = padY + (1 - (initialCapital - minVal) / span) * (height - padY * 2);

  return (
    <div className="rounded-lg border border-[#1F2937] bg-[#0B0F17] p-3">
      <div className="mb-1.5 flex items-center justify-between text-xs">
        <span className="font-semibold text-slate-200">Equity Curve</span>
        <span className="tabular-mono text-[11px] text-slate-400">
          Start {formatInr(initialCapital, 0)} → End{" "}
          <strong className="text-[#10B981]">
            {formatInr(numericCurve[numericCurve.length - 1], 0)}
          </strong>
        </span>
      </div>
      <svg
        viewBox={`0 0 ${width} ${height}`}
        className="h-44 w-full"
        role="img"
        aria-label="Backtest Equity Curve"
      >
        <line
          x1={padX}
          y1={baselineY}
          x2={width - padX}
          y2={baselineY}
          stroke="#334155"
          strokeDasharray="4 4"
          strokeWidth="1"
        />
        <path d={linePath} fill="none" stroke="#10B981" strokeWidth="2.2" />
      </svg>
    </div>
  );
}

interface MonteCarloFanSvgProps {
  mc: MonteCarloResult;
}

export function MonteCarloFanSvg({ mc }: MonteCarloFanSvgProps) {
  const p5 = mc.equity_band_p5 ?? [];
  const p50 = mc.equity_band_p50 ?? [];
  const p95 = mc.equity_band_p95 ?? [];

  const len = Math.min(p5.length, p50.length, p95.length);
  const width = 640;
  const height = 180;
  const padX = 12;
  const padY = 14;

  const toPath = (arr: number[], minVal: number, span: number) =>
    arr
      .slice(0, len)
      .map((val, idx) => {
        const x = padX + (idx / Math.max(1, len - 1)) * (width - padX * 2);
        const y = padY + (1 - (val - minVal) / span) * (height - padY * 2);
        return `${idx === 0 ? "M" : "L"} ${x.toFixed(1)} ${y.toFixed(1)}`;
      })
      .join(" ");

  const allVals = [...p5.slice(0, len), ...p95.slice(0, len), mc.initial_capital];
  const minVal = Math.min(...allVals);
  const maxVal = Math.max(...allVals);
  const span = Math.max(1, maxVal - minVal);

  const quitPct = (mc.sim_p_quit_streak * 100).toFixed(2);

  return (
    <div className="rounded-lg border border-[#1F2937] bg-[#0B0F17] p-3">
      <div className="mb-2 flex flex-wrap items-center justify-between gap-2 text-xs">
        <span className="font-semibold text-slate-200">
          Monte Carlo ({mc.n_runs.toLocaleString("en-IN")} Runs • {mc.mode})
        </span>
        <span
          data-testid="mc-quit-streak-callout"
          className="tabular-mono rounded border border-[#06B6D4]/40 bg-[#06B6D4]/12 px-2 py-0.5 text-[11px] font-bold text-[#06B6D4]"
        >
          Sim. P(Quit Streak): {quitPct}%
        </span>
      </div>

      {len >= 2 ? (
        <svg
          viewBox={`0 0 ${width} ${height}`}
          className="h-44 w-full"
          role="img"
          aria-label="Monte Carlo Percentile Fan"
        >
          <path d={toPath(p95, minVal, span)} fill="none" stroke="#10B981" strokeWidth="1.8" />
          <path
            d={toPath(p50, minVal, span)}
            fill="none"
            stroke="#06B6D4"
            strokeDasharray="5 3"
            strokeWidth="2"
          />
          <path d={toPath(p5, minVal, span)} fill="none" stroke="#F59E0B" strokeWidth="1.8" />
        </svg>
      ) : (
        <div className="flex h-36 items-center justify-center text-xs text-slate-400">
          Insufficient closed trades ({mc.horizon_trades}) for percentile curve bands.
        </div>
      )}

      <div className="tabular-mono mt-2 grid grid-cols-3 gap-2 border-t border-[#1F2937] pt-2 text-[11px] text-slate-300">
        <div>
          5th Pct: <strong className="text-[#F59E0B]">{formatInr(mc.terminal_p5, 0)}</strong>
        </div>
        <div>
          50th Pct: <strong className="text-[#06B6D4]">{formatInr(mc.terminal_p50, 0)}</strong>
        </div>
        <div>
          95th Pct: <strong className="text-[#10B981]">{formatInr(mc.terminal_p95, 0)}</strong>
        </div>
      </div>

      <p className="mt-1.5 text-[10px] text-slate-400">
        {mc.methodology_note} (DD p95: {formatNum(mc.max_drawdown_p95_pct, 2)}%, p99:{" "}
        {formatNum(mc.max_drawdown_p99_pct, 2)}%)
      </p>
    </div>
  );
}
