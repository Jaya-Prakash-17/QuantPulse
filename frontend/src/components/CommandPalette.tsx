import { useEffect, useState } from "react";
import { Command } from "cmdk";
import { BarChart3, BookOpenCheck, CandlestickChart, LayoutGrid, Search, SlidersHorizontal, X } from "lucide-react";

import type { QuantPulseApiClient } from "../api/client";
import { DEFAULT_SCAN_SYMBOLS } from "../constants/styles";
import { useQuantStore } from "../store/useQuantStore";
import type { CatalogStrategyItem, NavScreenId } from "../types/api";

interface CommandPaletteProps {
  api: QuantPulseApiClient;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onRunBacktestSymbol?: (symbol: string) => void;
}

export function CommandPalette({
  api,
  open,
  onOpenChange,
  onRunBacktestSymbol,
}: CommandPaletteProps) {
  const {
    universeSymbols,
    setUniverseSymbols,
    setActiveScreen,
    setInspectedSymbol,
    setStrategyKey,
    setFxDrawerOpen,
  } = useQuantStore();
  const [search, setSearch] = useState("");
  const [strategies, setStrategies] = useState<CatalogStrategyItem[]>([]);

  useEffect(() => {
    if (!open) return;
    setSearch("");
    if (universeSymbols.length === 0) {
      api
        .fetchScreenerUniverse({
          exchange: "NSE",
          segment: "FNO",
          interval: "1D",
          preset: "ACTIVE_FNO",
          limit: 400,
        })
        .then((res) => {
          if (res.symbols?.length) {
            setUniverseSymbols(res.symbols);
          }
        })
        .catch(() => {});
    }
    if (strategies.length === 0) {
      api
        .fetchCatalogStrategies()
        .then((res) => {
          if (res.strategies?.length) setStrategies(res.strategies);
        })
        .catch(() => {});
    }
  }, [api, open, setUniverseSymbols, strategies.length, universeSymbols.length]);

  const symbolList = universeSymbols.length > 0 ? universeSymbols : DEFAULT_SCAN_SYMBOLS.FNO;

  const navigate = (screen: NavScreenId) => {
    setActiveScreen(screen);
    onOpenChange(false);
  };

  const inspectStock = (sym: string) => {
    setInspectedSymbol(sym, null);
    setActiveScreen("charts");
    onOpenChange(false);
  };

  return (
    <Command.Dialog
      open={open}
      onOpenChange={onOpenChange}
      label="QuantPulse Global Command Palette"
      className="fixed inset-0 z-50 flex items-start justify-center bg-black/70 pt-20 px-4"
    >
      <div className="w-full max-w-xl overflow-hidden rounded-xl border border-[#2a3142] bg-[#0e131d] text-slate-100 shadow-2xl">
        <div className="flex items-center border-b border-[#1e2430] px-3">
          <Search className="mr-2 h-4 w-4 text-cyan-400" />
          <Command.Input
            value={search}
            onValueChange={setSearch}
            placeholder="Search NSE F&O stock (MCX, KALYANKJIL, RELIANCE...), strategy, or view..."
            className="w-full bg-transparent py-3 text-sm text-white outline-none placeholder:text-slate-500"
          />
          <button
            type="button"
            onClick={() => onOpenChange(false)}
            aria-label="Close global search"
            className="rounded p-1 text-slate-400 hover:text-white"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <Command.List className="max-h-80 overflow-y-auto p-2 text-xs">
          <Command.Empty className="py-6 text-center text-slate-400">
            No matching symbols, strategies, or views.
          </Command.Empty>

          <Command.Group
            heading="NSE F&O Symbols (Inspect Chart)"
            className="px-2 py-1 text-[11px] font-semibold uppercase tracking-wide text-slate-400"
          >
            {symbolList.slice(0, 60).map((sym) => (
              <Command.Item
                key={`chart-${sym}`}
                value={`symbol ${sym}`}
                onSelect={() => inspectStock(sym)}
                className="flex cursor-pointer items-center justify-between rounded-md px-2.5 py-2 text-slate-200 aria-selected:bg-[#1e2430] aria-selected:text-cyan-300"
              >
                <span className="flex items-center gap-2 font-medium tabular-mono">
                  <CandlestickChart className="h-3.5 w-3.5 text-cyan-400" />
                  {sym}
                </span>
                <span className="text-[10px] text-slate-400">Open MTF Chart →</span>
              </Command.Item>
            ))}
          </Command.Group>

          {search.trim().length > 0 && onRunBacktestSymbol && (
            <Command.Group
              heading="Backtest Symbol"
              className="mt-1 px-2 py-1 text-[11px] font-semibold uppercase tracking-wide text-slate-400"
            >
              {symbolList
                .filter((s) => s.includes(search.trim().toUpperCase()))
                .slice(0, 5)
                .map((sym) => (
                  <Command.Item
                    key={`bt-${sym}`}
                    value={`backtest ${sym}`}
                    onSelect={() => {
                      onRunBacktestSymbol(sym);
                      onOpenChange(false);
                    }}
                    className="flex cursor-pointer items-center justify-between rounded-md px-2.5 py-2 text-slate-200 aria-selected:bg-[#1e2430] aria-selected:text-emerald-300"
                  >
                    <span className="flex items-center gap-2 tabular-mono">
                      <BarChart3 className="h-3.5 w-3.5 text-emerald-400" />
                      Backtest {sym}
                    </span>
                    <span className="text-[10px] text-slate-400">2020→Now</span>
                  </Command.Item>
                ))}
            </Command.Group>
          )}

          <Command.Group
            heading="Strategies & fx"
            className="mt-1 px-2 py-1 text-[11px] font-semibold uppercase tracking-wide text-slate-400"
          >
            <Command.Item
              value="fx indicators drawer settings"
              onSelect={() => {
                onOpenChange(false);
                setFxDrawerOpen(true);
              }}
              className="flex cursor-pointer items-center justify-between rounded-md px-2.5 py-2 text-slate-200 aria-selected:bg-[#1e2430]"
            >
              <span className="flex items-center gap-2">
                <SlidersHorizontal className="h-3.5 w-3.5 text-cyan-400" />
                Open fx Indicators &amp; Parameters Drawer
              </span>
            </Command.Item>
            {strategies.map((st) => (
              <Command.Item
                key={st.key}
                value={`strategy ${st.name} ${st.key}`}
                onSelect={() => {
                  setStrategyKey(st.key);
                  navigate("screener");
                }}
                className="flex cursor-pointer items-center justify-between rounded-md px-2.5 py-2 text-slate-200 aria-selected:bg-[#1e2430]"
              >
                <span className="flex items-center gap-2">
                  <BookOpenCheck className="h-3.5 w-3.5 text-amber-400" />
                  Activate {st.name}
                </span>
                <span className="text-[10px] tabular-mono text-slate-400">{st.key}</span>
              </Command.Item>
            ))}
          </Command.Group>

          <Command.Group
            heading="Workspaces"
            className="mt-1 px-2 py-1 text-[11px] font-semibold uppercase tracking-wide text-slate-400"
          >
            <Command.Item
              value="screen screener dashboard"
              onSelect={() => navigate("screener")}
              className="flex cursor-pointer items-center gap-2 rounded-md px-2.5 py-2 text-slate-200 aria-selected:bg-[#1e2430]"
            >
              <LayoutGrid className="h-3.5 w-3.5 text-cyan-400" />
              Screener Workspace
            </Command.Item>
            <Command.Item
              value="screen charts terminal"
              onSelect={() => navigate("charts")}
              className="flex cursor-pointer items-center gap-2 rounded-md px-2.5 py-2 text-slate-200 aria-selected:bg-[#1e2430]"
            >
              <CandlestickChart className="h-3.5 w-3.5 text-cyan-400" />
              Chart Terminal
            </Command.Item>
            <Command.Item
              value="screen backtester lab"
              onSelect={() => navigate("backtest")}
              className="flex cursor-pointer items-center gap-2 rounded-md px-2.5 py-2 text-slate-200 aria-selected:bg-[#1e2430]"
            >
              <BarChart3 className="h-3.5 w-3.5 text-emerald-400" />
              Backtester
            </Command.Item>
            <Command.Item
              value="screen strategies fx catalog"
              onSelect={() => navigate("strategies")}
              className="flex cursor-pointer items-center gap-2 rounded-md px-2.5 py-2 text-slate-200 aria-selected:bg-[#1e2430]"
            >
              <BookOpenCheck className="h-3.5 w-3.5 text-amber-400" />
              Strategies (fx) Guide
            </Command.Item>
          </Command.Group>
        </Command.List>
      </div>
    </Command.Dialog>
  );
}
