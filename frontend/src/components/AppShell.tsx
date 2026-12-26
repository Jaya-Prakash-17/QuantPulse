import type { ReactNode } from "react";
import {
  Activity,
  BarChart3,
  BookOpen,
  BookOpenCheck,
  Calculator,
  CandlestickChart,
  Compass,
  Database,
  LayoutGrid,
  Search,
} from "lucide-react";

import { STYLE_PROFILES } from "../constants/styles";
import type {
  CircuitState,
  Exchange,
  NavScreenId,
  Segment,
  StyleProfile,
  SystemHealthResponse,
} from "../types/api";

interface AppShellProps {
  activeScreen: NavScreenId;
  styleProfile: StyleProfile;
  exchange: Exchange;
  segment: Segment;
  executionMode: string;
  wsConnected: boolean;
  isFeedStale: boolean;
  brokerConnected?: boolean;
  circuitState: CircuitState | null;
  health: SystemHealthResponse | null;
  banners: ReactNode;
  children: ReactNode;
  strategyLabel?: string;
  onSelectScreen: (screen: NavScreenId) => void;
  onSelectStyle: (style: StyleProfile) => void;
  onSelectExchange: (exchange: Exchange) => void;
  onSelectSegment: (segment: Segment) => void;
  onOpenCommandPalette?: () => void;
  onOpenQuickCalc?: () => void;
}

const NAV_ITEMS: ReadonlyArray<{
  id: NavScreenId;
  label: string;
  icon: typeof LayoutGrid;
}> = [
  { id: "screener", label: "Screener", icon: LayoutGrid },
  { id: "advisor", label: "Setup Advisor", icon: Compass },
  { id: "charts", label: "Charts", icon: CandlestickChart },
  { id: "backtest", label: "Backtest", icon: BarChart3 },
  { id: "risk_journal", label: "Paper Book", icon: BookOpen },
  { id: "strategies", label: "Strategies", icon: BookOpenCheck },
  { id: "datalake", label: "Data Lake", icon: Database },
];

export function AppShell({
  activeScreen,
  styleProfile,
  exchange,
  segment,
  executionMode,
  wsConnected,
  isFeedStale,
  brokerConnected = false,
  circuitState,
  health,
  banners,
  children,
  strategyLabel = "MASTER 5-Param MTF",
  onSelectScreen,
  onSelectStyle,
  onSelectExchange,
  onSelectSegment,
  onOpenCommandPalette,
  onOpenQuickCalc,
}: AppShellProps) {
  return (
    <div className="flex min-h-screen bg-[#0B0F17] text-slate-100">
      {/* Left Navigation Rail */}
      <aside
        aria-label="Primary Navigation"
        className="flex w-20 shrink-0 flex-col items-center justify-between border-r border-[#1F2937] bg-[#0B0F17] py-4"
      >
        <div className="flex flex-col items-center gap-5">
          <div
            className="flex h-10 w-10 items-center justify-center rounded-xl border border-[#2a3142] bg-[#161f30] font-bold text-cyan-400 shadow-sm"
            title="QuantPulse"
          >
            QP
          </div>

          <nav className="flex flex-col gap-2">
            {NAV_ITEMS.map((item) => {
              const Icon = item.icon;
              const isActive = activeScreen === item.id;
              return (
                <button
                  key={item.id}
                  type="button"
                  aria-label={item.label}
                  aria-current={isActive ? "page" : undefined}
                  onClick={() => onSelectScreen(item.id)}
                  className={`relative flex w-16 flex-col items-center gap-1 rounded-xl px-1.5 py-2 text-[10px] font-medium transition ${
                    isActive
                      ? "bg-[#111827] text-[#10B981] ring-1 ring-[#10B981]/40"
                      : "text-slate-400 hover:bg-[#111827]/70 hover:text-slate-100"
                  }`}
                >
                  <Icon className="h-4 w-4" aria-hidden="true" />
                  <span>{item.label}</span>
                </button>
              );
            })}
          </nav>
        </div>

        <div className="flex flex-col items-center gap-1 text-center text-[10px] text-slate-400">
          <Activity
            className={`h-4 w-4 ${wsConnected && !isFeedStale ? "text-[#10B981]" : "text-[#F59E0B]"}`}
            aria-hidden="true"
          />
          <span className="tabular-mono">
            {health ? `${Math.round(health.process_rss_mb)}MB` : "—"}
          </span>
        </div>
      </aside>

      {/* Main Workspace */}
      <div className="flex min-w-0 flex-1 flex-col">
        {/* Top Control Header */}
        <header className="flex flex-wrap items-center justify-between gap-3 border-b border-[#1F2937] bg-[#0B0F17] px-5 py-3">
          <div className="flex flex-wrap items-center gap-3">
            {/* Persistent PAPER MODE Pill (UI-003 #1) */}
            <span
              data-testid="paper-mode-pill"
              className="inline-flex items-center gap-1.5 rounded-full border border-[#F59E0B]/60 bg-[#F59E0B]/15 px-3 py-1 text-xs font-bold tracking-wide text-[#F59E0B]"
            >
              PAPER MODE • {executionMode}
            </span>

            <span className="hidden rounded-lg border border-[#1E2430] bg-[#111827] px-2.5 py-1 text-xs font-medium text-slate-300 md:inline-block">
              Strategy: <strong className="text-slate-100">{strategyLabel}</strong>
            </span>

            {onOpenCommandPalette && (
              <button
                type="button"
                onClick={onOpenCommandPalette}
                aria-label="Global Symbol Search (Ctrl+K)"
                data-testid="global-search-btn"
                className="hidden items-center gap-1.5 rounded-lg border border-[#2A3142] bg-[#111827] px-2.5 py-1 text-xs text-slate-300 hover:border-cyan-500/50 hover:text-cyan-200 sm:inline-flex"
              >
                <Search className="h-3.5 w-3.5 text-cyan-400" aria-hidden="true" />
                <span>Search F&amp;O</span>
                <kbd className="rounded bg-[#0B0F17] px-1 py-0.5 text-[10px] tabular-mono text-slate-400">
                  Ctrl+K
                </kbd>
              </button>
            )}
            {onOpenQuickCalc && (
              <button
                type="button"
                onClick={onOpenQuickCalc}
                aria-label="Quick Risk & Size Calculator (Alt+C)"
                data-testid="quick-calc-btn"
                className="inline-flex items-center gap-1.5 rounded-lg border border-cyan-500/35 bg-cyan-500/10 px-2.5 py-1 text-xs font-semibold text-cyan-200 hover:bg-cyan-500/20"
              >
                <Calculator className="h-3.5 w-3.5" aria-hidden="true" />
                <span>Risk Calc</span>
                <kbd className="hidden rounded bg-[#0B0F17] px-1 py-0.5 text-[10px] tabular-mono text-cyan-300/80 sm:inline">
                  Alt+C
                </kbd>
              </button>
            )}

            {/* 5 Style Tabs */}
            <div
              role="tablist"
              aria-label="Trading Style Profile"
              className="flex flex-wrap items-center rounded-lg border border-[#1F2937] bg-[#111827] p-0.5"
            >
              {STYLE_PROFILES.map((item) => {
                const selected = item.id === styleProfile;
                return (
                  <button
                    key={item.id}
                    type="button"
                    role="tab"
                    aria-selected={selected}
                    onClick={() => onSelectStyle(item.id)}
                    className={`rounded-md px-2.5 py-1 text-xs font-semibold transition ${
                      selected
                        ? "bg-[#10B981]/20 text-[#10B981] ring-1 ring-[#10B981]/40"
                        : "text-slate-400 hover:text-slate-100"
                    }`}
                  >
                    {item.shortLabel}
                  </button>
                );
              })}
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2 text-xs">
            <select
              aria-label="Exchange"
              value={exchange}
              onChange={(e) => onSelectExchange(e.target.value as Exchange)}
              className="rounded-lg border border-[#1F2937] bg-[#111827] px-2 py-1 text-xs text-slate-200"
            >
              <option value="NSE">NSE</option>
              <option value="BSE">BSE</option>
            </select>

            <select
              aria-label="Market Segment"
              value={segment}
              onChange={(e) => onSelectSegment(e.target.value as Segment)}
              className="rounded-lg border border-[#1F2937] bg-[#111827] px-2 py-1 text-xs text-slate-200"
            >
              <option value="CASH">CASH</option>
              <option value="FNO">FNO</option>
            </select>

            <span
              className={`rounded-lg border px-2.5 py-1 font-semibold ${
                circuitState === "QUIT"
                  ? "border-[#EF4444]/60 bg-[#EF4444]/15 text-[#EF4444]"
                  : circuitState === "REACT"
                    ? "border-[#F97316]/50 bg-[#F97316]/15 text-[#F97316]"
                    : "border-[#1F2937] bg-[#111827] text-slate-200"
              }`}
            >
              Risk: {circuitState ?? "LOADING"}
            </span>

            <span
              className={`rounded-lg border px-2.5 py-1 font-semibold ${
                !brokerConnected
                  ? "border-[#06B6D4]/40 bg-[#06B6D4]/12 text-cyan-300"
                  : wsConnected && !isFeedStale
                    ? "border-[#10B981]/40 bg-[#10B981]/12 text-[#10B981]"
                    : "border-[#F59E0B]/50 bg-[#F59E0B]/12 text-[#F59E0B]"
              }`}
            >
              {!brokerConnected ? "EOD MODE" : wsConnected && !isFeedStale ? "WS LIVE" : "FEED STALE"}
            </span>
          </div>
        </header>

        {/* Main Scroll Container */}
        <main className="flex-1 space-y-4 p-5">
          {banners}
          {children}
        </main>
      </div>
    </div>
  );
}
