import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { LineChart, Plus, RefreshCw, Search } from "lucide-react";

import type { QuantPulseApiClient } from "../api/client";
import { ApiError } from "../api/client";
import { DEFAULT_SCAN_SYMBOLS, formatNum, getStyleMeta } from "../constants/styles";
import { useSafeShortcuts } from "../hooks/useSafeShortcuts";
import type {
  ChartSeriesResponse,
  CircuitState,
  Direction,
  Exchange,
  LiveTickItem,
  ScreenerSignalRow,
  Segment,
  StyleProfile,
  WatchlistRecord,
} from "../types/api";
import { LightweightChartPanel } from "./LightweightChartPanel";
import { PaperTradeTicket } from "./PaperTradeTicket";

interface ScreenerDashboardProps {
  api: QuantPulseApiClient;
  exchange: Exchange;
  segment: Segment;
  styleProfile: StyleProfile;
  isFeedStale: boolean;
  circuitState: CircuitState | null;
  latestTicks: Record<string, LiveTickItem>;
  onSelectStyle: (style: StyleProfile) => void;
  onInspectSymbol: (symbol: string, row?: ScreenerSignalRow) => void;
  onOptionsAlertChange?: (alert: ScreenerSignalRow["options_regime_alert"]) => void;
}

function renderStatusBadge(status: string) {
  switch (status) {
    case "SIGNAL_FIRED":
      return (
        <span className="rounded bg-[#10B981]/20 px-2 py-0.5 text-[11px] font-bold text-[#10B981]">
          SIGNAL FIRED (PASS)
        </span>
      );
    case "PULLBACK_READY":
      return (
        <span className="rounded bg-[#F59E0B]/20 px-2 py-0.5 text-[11px] font-bold text-[#F59E0B]">
          PULLBACK READY
        </span>
      );
    case "WATCHING":
      return (
        <span className="rounded bg-slate-700/60 px-2 py-0.5 text-[11px] font-semibold text-slate-200">
          WATCHING
        </span>
      );
    case "PROVISIONAL_WAIT":
      return (
        <span className="rounded border border-[#F59E0B]/40 bg-[#F59E0B]/10 px-2 py-0.5 text-[11px] font-semibold text-[#F59E0B]">
          PROVISIONAL WAIT
        </span>
      );
    default:
      return (
        <span className="rounded bg-[#EF4444]/15 px-2 py-0.5 text-[11px] font-semibold text-[#EF4444]">
          {status || "REJECT"}
        </span>
      );
  }
}

export function ScreenerDashboard({
  api,
  exchange,
  segment,
  styleProfile,
  isFeedStale,
  circuitState,
  latestTicks,
  onSelectStyle,
  onInspectSymbol,
  onOptionsAlertChange,
}: ScreenerDashboardProps) {
  const searchInputRef = useRef<HTMLInputElement | null>(null);
  const ticketDrawerRef = useRef<HTMLDivElement | null>(null);

  const [watchlists, setWatchlists] = useState<WatchlistRecord[]>([]);
  const [selectedWatchlistId, setSelectedWatchlistId] = useState<string>("default");
  const [searchQuery, setSearchQuery] = useState("");
  const [signals, setSignals] = useState<ScreenerSignalRow[]>([]);
  const [selectedIndex, setSelectedIndex] = useState<number>(0);
  const [isLoadingSignals, setIsLoadingSignals] = useState<boolean>(true);
  const [isScanning, setIsScanning] = useState<boolean>(false);
  const [scanError, setScanError] = useState<string | null>(null);

  const [newWatchlistName, setNewWatchlistName] = useState("");
  const [showCreateWatchlist, setShowCreateWatchlist] = useState(false);

  const [ticketDirectionOverride, setTicketDirectionOverride] = useState<Direction | null>(null);
  const [miniChartData, setMiniChartData] = useState<ChartSeriesResponse | null>(null);
  const [isLoadingMiniChart, setIsLoadingMiniChart] = useState<boolean>(false);
  const [isSyncingCandles, setIsSyncingCandles] = useState<boolean>(false);
  const [isSyncingEod, setIsSyncingEod] = useState<boolean>(false);
  const [syncMessage, setSyncMessage] = useState<string | null>(null);
  const [strategyKey, setStrategyKey] = useState<string>("sahil_5param");
  const [routingFilter, setRoutingFilter] = useState<"ALL" | "FNO_AND_CASH" | "CASH_ONLY">("ALL");

  const styleMeta = getStyleMeta(styleProfile);

  // Hydrate initial watchlists & recent signals
  useEffect(() => {
    let cancelled = false;
    setIsLoadingSignals(true);
    Promise.all([api.fetchWatchlists(), api.fetchRecentSignals(100)])
      .then(([wls, recent]) => {
        if (cancelled) return;
        setWatchlists(wls);
        setSignals(recent);
        const alertRow = recent.find((r) => Boolean(r.options_regime_alert));
        onOptionsAlertChange?.(alertRow?.options_regime_alert ?? null);
      })
      .catch((err) => {
        if (!cancelled) {
          setScanError(err instanceof ApiError ? err.detail : "Failed to load screener state");
        }
      })
      .finally(() => {
        if (!cancelled) setIsLoadingSignals(false);
      });

    return () => {
      cancelled = true;
    };
  }, [api, onOptionsAlertChange]);

  const filteredSignals = useMemo(() => {
    const q = searchQuery.trim().toUpperCase();
    return signals.filter((row) => {
      if (q && !row.symbol.toUpperCase().includes(q)) {
        return false;
      }
      if (routingFilter === "FNO_AND_CASH" && row.tf_score < 3) {
        return false;
      }
      if (routingFilter === "CASH_ONLY" && (row.tf_score < 1 || row.tf_score > 2)) {
        return false;
      }
      return true;
    });
  }, [signals, searchQuery, routingFilter]);

  const selectedRow: ScreenerSignalRow | null =
    filteredSignals[Math.min(selectedIndex, Math.max(0, filteredSignals.length - 1))] ?? null;

  useEffect(() => {
    setTicketDirectionOverride(null);
  }, [selectedRow?.symbol, selectedRow?.direction]);

  // Keep selected index within bounds
  useEffect(() => {
    if (selectedIndex >= filteredSignals.length && filteredSignals.length > 0) {
      setSelectedIndex(0);
    }
  }, [filteredSignals.length, selectedIndex]);

  // Load mini-chart preview for selected row
  useEffect(() => {
    if (!selectedRow) {
      setMiniChartData(null);
      setIsLoadingMiniChart(false);
      return;
    }
    let cancelled = false;
    setIsLoadingMiniChart(true);
    api
      .fetchChartSeries({
        exchange,
        segment: selectedRow.segment ?? segment,
        interval: styleMeta.execTf,
        symbol: selectedRow.symbol,
        limit: 120,
      })
      .then((res) => {
        if (!cancelled) setMiniChartData(res);
      })
      .catch(() => {
        if (!cancelled) setMiniChartData(null);
      })
      .finally(() => {
        if (!cancelled) setIsLoadingMiniChart(false);
      });
    return () => {
      cancelled = true;
    };
  }, [api, exchange, segment, selectedRow, styleMeta.execTf]);

  const activeScanSymbols = useMemo(() => {
    if (selectedWatchlistId !== "default") {
      const wl = watchlists.find((item) => String(item.id) === selectedWatchlistId);
      if (wl) return wl.symbols;
    }
    return DEFAULT_SCAN_SYMBOLS[segment];
  }, [segment, selectedWatchlistId, watchlists]);

  const handleRunScan = useCallback(async () => {
    const cleanQuery = searchQuery.trim().toUpperCase();
    setIsScanning(true);
    setScanError(null);
    try {
      let symbolsToScan: string[];
      if (selectedWatchlistId === "universe:FNO" || selectedWatchlistId === "universe:CASH") {
        const uSeg: Segment = selectedWatchlistId === "universe:FNO" ? "FNO" : "CASH";
        const univ = await api.fetchScreenerUniverse({
          exchange,
          segment: uSeg,
          interval: "1D",
          limit: uSeg === "FNO" ? 350 : 200,
        });
        symbolsToScan = univ.symbols.length > 0 ? univ.symbols : DEFAULT_SCAN_SYMBOLS[segment];
      } else {
        symbolsToScan =
          cleanQuery && !activeScanSymbols.includes(cleanQuery)
            ? [cleanQuery]
            : activeScanSymbols.length > 0
              ? activeScanSymbols
              : DEFAULT_SCAN_SYMBOLS[segment];
      }

      const res = await api.scanScreener({
        symbols: symbolsToScan,
        exchange,
        segment:
          selectedWatchlistId === "universe:FNO"
            ? "FNO"
            : selectedWatchlistId === "universe:CASH"
              ? "CASH"
              : segment,
        strategy_key: strategyKey,
        style_profile: styleProfile,
        directions: ["LONG", "SHORT"],
      });
      setSignals(res.signals);
      setSelectedIndex(0);
      const alertRow = res.signals.find((r) => Boolean(r.options_regime_alert));
      onOptionsAlertChange?.(alertRow?.options_regime_alert ?? null);
    } catch (err) {
      setScanError(err instanceof ApiError ? err.detail : "Screener scan failed");
    } finally {
      setIsScanning(false);
    }
  }, [
    activeScanSymbols,
    api,
    exchange,
    onOptionsAlertChange,
    searchQuery,
    segment,
    selectedWatchlistId,
    strategyKey,
    styleProfile,
  ]);

  const handleSyncBhavcopyEod = useCallback(async () => {
    setIsSyncingEod(true);
    setScanError(null);
    setSyncMessage(null);
    try {
      const res = await api.syncBhavcopyEod({
        days_back: 5,
        segment: "BOTH",
        rebuild_htf: true,
      });
      setSyncMessage(
        `NSE Bhavcopy EOD synced (${res.rows_written_cm} CM, ${res.rows_written_fo} FO rows).`,
      );
    } catch (err) {
      setScanError(err instanceof ApiError ? err.detail : "NSE Bhavcopy EOD sync failed");
    } finally {
      setIsSyncingEod(false);
    }
  }, [api]);

  const handleSyncGrowwCandles = useCallback(async () => {
    const cleanQuery = searchQuery.trim().toUpperCase();
    const targetSymbols =
      activeScanSymbols.length > 0
        ? activeScanSymbols.slice(0, 20)
        : cleanQuery
          ? [cleanQuery]
          : DEFAULT_SCAN_SYMBOLS[segment];
    setIsSyncingCandles(true);
    setScanError(null);
    setSyncMessage(null);
    try {
      const res = await api.backfillCandles({
        symbols: targetSymbols,
        exchange,
        segment,
      });
      setSyncMessage(`Synced ${res.total_bars_saved} Groww candles (${res.broker_mode}).`);
      await handleRunScan();
    } catch (err) {
      setScanError(err instanceof ApiError ? err.detail : "Groww candle sync failed");
    } finally {
      setIsSyncingCandles(false);
    }
  }, [activeScanSymbols, api, exchange, handleRunScan, searchQuery, segment]);

  async function handleCreateDefaultWatchlist() {
    const name = newWatchlistName.trim() || `NSE ${segment} Core`;
    try {
      const created = await api.createWatchlist({
        name,
        segment,
        symbols: DEFAULT_SCAN_SYMBOLS[segment],
      });
      const updated = await api.fetchWatchlists();
      setWatchlists(updated);
      setSelectedWatchlistId(String(created.id));
      setNewWatchlistName("");
      setShowCreateWatchlist(false);
    } catch (err) {
      setScanError(err instanceof ApiError ? err.detail : "Failed to save watchlist");
    }
  }

  useSafeShortcuts({
    enabled: true,
    rowCount: filteredSignals.length,
    selectedIndex,
    onSelectIndex: setSelectedIndex,
    onSelectStyle,
    onToggleTicket: () => {
      ticketDrawerRef.current?.focus();
    },
    searchInputRef,
  });

  const isEmptyWatchlist = selectedWatchlistId !== "default" && activeScanSymbols.length === 0;

  return (
    <div className="grid grid-cols-1 gap-4 xl:grid-cols-12" data-testid="screen-screener">
      {/* Left 8-col Bento: Opportunity Screener Table */}
      <section className="bento-card flex flex-col justify-between p-4 xl:col-span-8">
        <div>
          <div className="flex flex-wrap items-center justify-between gap-3 border-b border-[#1F2937] pb-3">
            <div>
              <h1 className="text-base font-semibold text-slate-100">Opportunity Screener</h1>
              <p className="text-xs text-slate-400">
                {styleMeta.label} ({styleMeta.trendTf} / {styleMeta.momentumTf} / {styleMeta.execTf}) •
                Shortcuts: <span className="tabular-mono text-slate-300">J/K</span> select,{" "}
                <span className="tabular-mono text-slate-300">1-5</span> style,{" "}
                <span className="tabular-mono text-slate-300">/</span> search,{" "}
                <span className="tabular-mono text-slate-300">T</span> ticket
              </p>
            </div>

            <div className="flex flex-wrap items-center gap-2">
              <div className="relative">
                <Search
                  className="pointer-events-none absolute top-2 left-2.5 h-3.5 w-3.5 text-slate-400"
                  aria-hidden="true"
                />
                <input
                  ref={searchInputRef}
                  type="search"
                  aria-label="Filter screener symbols"
                  placeholder="Filter symbol… (/)"
                  value={searchQuery}
                  onChange={(e) => setSearchQuery(e.target.value)}
                  className="w-40 rounded-lg border border-[#1F2937] bg-[#0B0F17] py-1.5 pr-2.5 pl-8 text-xs text-slate-100 placeholder:text-slate-500"
                />
              </div>

              <select
                aria-label="Select watchlist"
                value={selectedWatchlistId}
                onChange={(e) => setSelectedWatchlistId(e.target.value)}
                className="rounded-lg border border-[#1F2937] bg-[#0B0F17] px-2.5 py-1.5 text-xs text-slate-200"
              >
                <option value="default">
                  NSE {segment} Core ({DEFAULT_SCAN_SYMBOLS[segment].length})
                </option>
                <option value="universe:FNO">Lake F&amp;O Universe (1D)</option>
                <option value="universe:CASH">Lake Cash EQ Top 200 (1D)</option>
                {watchlists.map((wl) => (
                  <option key={wl.id} value={String(wl.id)}>
                    {wl.name} ({wl.symbols.length})
                  </option>
                ))}
              </select>

              <select
                aria-label="Scanner strategy"
                data-testid="scanner-strategy-select"
                value={strategyKey}
                onChange={(e) => setStrategyKey(e.target.value)}
                className="rounded-lg border border-[#1F2937] bg-[#0B0F17] px-2.5 py-1.5 text-xs text-slate-200"
              >
                <option value="sahil_5param">Sahil 5-Param MTF</option>
                <option value="adx_3atr_swing">ADX + 3×ATR Swing</option>
                <option value="mod_bb_pullback">Mod BB (20, 1.0 SD)</option>
                <option value="range_retest">Range Breakout Retest</option>
                <option value="ema_score_leader">3-TF EMA Score (0–3)</option>
              </select>

              <button
                type="button"
                aria-label="Create watchlist"
                onClick={() => setShowCreateWatchlist((prev) => !prev)}
                className="rounded-lg border border-[#1F2937] bg-[#0B0F17] p-1.5 text-slate-300 hover:border-cyan-500/40 hover:text-cyan-300"
              >
                <Plus className="h-4 w-4" aria-hidden="true" />
              </button>

              <button
                type="button"
                onClick={handleSyncBhavcopyEod}
                disabled={isSyncingEod}
                data-testid="sync-bhavcopy-btn"
                className="inline-flex items-center gap-1.5 rounded-lg border border-amber-500/40 bg-amber-500/10 px-3 py-1.5 text-xs font-semibold text-amber-300 transition hover:bg-amber-500/20 disabled:opacity-60"
              >
                {isSyncingEod ? "Syncing EOD…" : "Sync EOD"}
              </button>

              <button
                type="button"
                onClick={handleSyncGrowwCandles}
                disabled={isSyncingCandles}
                data-testid="sync-candles-btn"
                className="inline-flex items-center gap-1.5 rounded-lg border border-[#1F2937] bg-[#0B0F17] px-3 py-1.5 text-xs font-semibold text-emerald-300 transition hover:border-emerald-500/40 disabled:opacity-60"
              >
                {isSyncingCandles ? "Syncing…" : "Sync Candles"}
              </button>

              <button
                type="button"
                onClick={handleRunScan}
                disabled={isScanning}
                data-testid="run-scan-btn"
                className="inline-flex items-center gap-1.5 rounded-lg bg-[#06B6D4] px-3 py-1.5 text-xs font-bold text-slate-950 transition hover:bg-cyan-400 disabled:opacity-60"
              >
                <RefreshCw
                  className={`h-3.5 w-3.5 ${isScanning ? "animate-spin" : ""}`}
                  aria-hidden="true"
                />
                {isScanning ? "Scanning…" : "Scan MTF"}
              </button>
            </div>
          </div>

          {syncMessage && (
            <div role="status" className="mt-3 rounded-lg border border-[#10B981]/40 bg-[#10B981]/12 px-3 py-2 text-xs text-emerald-100">
              {syncMessage}
            </div>
          )}

          {/* Routing filter tabs (STRAT-005) */}
          <div className="mt-2.5 flex flex-wrap items-center gap-1.5 text-[11px]">
            {(
              [
                ["ALL", "All Ranked"],
                ["FNO_AND_CASH", "F&O + Cash (Score 3)"],
                ["CASH_ONLY", "Cash Only (Score 1–2)"],
              ] as const
            ).map(([key, label]) => (
              <button
                key={key}
                type="button"
                onClick={() => setRoutingFilter(key)}
                className={`rounded px-2 py-0.5 font-semibold transition ${
                  routingFilter === key
                    ? "bg-[#06B6D4]/20 text-[#06B6D4] ring-1 ring-[#06B6D4]/40"
                    : "bg-[#0B0F17] text-slate-400 hover:text-slate-200"
                }`}
              >
                {label}
              </button>
            ))}
          </div>

          {showCreateWatchlist && (
            <div className="mt-3 flex flex-wrap items-center gap-2 rounded-lg border border-[#1F2937] bg-[#0B0F17] p-2.5">
              <input
                type="text"
                aria-label="New watchlist name"
                placeholder={`New ${segment} Watchlist Name`}
                value={newWatchlistName}
                onChange={(e) => setNewWatchlistName(e.target.value)}
                className="rounded border border-[#1F2937] bg-[#111827] px-2.5 py-1 text-xs text-slate-100"
              />
              <button
                type="button"
                onClick={handleCreateDefaultWatchlist}
                className="rounded bg-[#10B981] px-3 py-1 text-xs font-bold text-slate-950"
              >
                Save Seeded Watchlist
              </button>
            </div>
          )}

          {scanError && (
            <div role="alert" className="mt-3 rounded-lg border border-red-500/40 bg-red-950/40 px-3 py-2 text-xs text-red-200">
              {scanError}
            </div>
          )}

          {/* Loading Skeletons (UI-003 #4) */}
          {isLoadingSignals || isScanning ? (
            <div className="mt-4 space-y-2" aria-busy="true" data-testid="screener-skeleton">
              {Array.from({ length: 5 }).map((_, idx) => (
                <div
                  key={idx}
                  className="h-10 animate-pulse rounded-md border border-[#1F2937] bg-[#0B0F17]"
                />
              ))}
            </div>
          ) : isEmptyWatchlist || filteredSignals.length === 0 ? (
            /* Empty Watchlist / Zero Signals CTA (UI-003 #4) */
            <div
              data-testid="empty-screener-cta"
              className="mt-6 flex flex-col items-center justify-center rounded-xl border border-dashed border-[#1F2937] bg-[#0B0F17] p-8 text-center"
            >
              <p className="text-sm font-semibold text-slate-100">
                {isEmptyWatchlist
                  ? "This watchlist has no symbols configured."
                  : "No Sahil 5-Parameter screener rows loaded yet."}
              </p>
              <p className="mt-1 max-w-md text-xs text-slate-400">
                Scan the Parquet candle store with Sahil 5-Param MTF ({styleMeta.label}) or save the
                default NSE universe watchlist to begin inspecting LONG & SHORT setups.
              </p>
              <div className="mt-4 flex flex-wrap justify-center gap-2">
                <button
                  type="button"
                  onClick={handleRunScan}
                  className="rounded-lg bg-[#10B981] px-4 py-2 text-xs font-bold text-slate-950 hover:bg-emerald-400"
                >
                  Run Sahil 5-Param Scan
                </button>
                <button
                  type="button"
                  onClick={handleSyncGrowwCandles}
                  disabled={isSyncingCandles}
                  className="rounded-lg border border-emerald-500/40 bg-emerald-500/10 px-4 py-2 text-xs font-semibold text-emerald-300 hover:bg-emerald-500/20 disabled:opacity-60"
                >
                  {isSyncingCandles ? "Syncing Groww Candles…" : "Sync Groww Candles"}
                </button>
                <button
                  type="button"
                  onClick={handleCreateDefaultWatchlist}
                  className="rounded-lg border border-[#1F2937] bg-[#111827] px-4 py-2 text-xs font-semibold text-slate-200 hover:border-cyan-500/40"
                >
                  Create Default Watchlist
                </button>
              </div>
            </div>
          ) : (
            <div className="mt-3 overflow-x-auto">
              <table className="w-full border-collapse text-left text-xs">
                <thead>
                  <tr className="border-b border-[#1F2937] text-[11px] uppercase tracking-wider text-slate-400">
                    <th scope="col" className="py-2 pr-3 font-medium">
                      Symbol
                    </th>
                    <th scope="col" className="py-2 pr-3 font-medium">
                      Dir
                    </th>
                    <th scope="col" className="py-2 pr-3 font-medium">
                      3-TF
                    </th>
                    <th scope="col" className="py-2 pr-3 font-medium">
                      ADX(14)
                    </th>
                    <th scope="col" className="py-2 pr-3 font-medium">
                      RSI(5)
                    </th>
                    <th scope="col" className="py-2 pr-3 font-medium">
                      OBV Filter
                    </th>
                    <th scope="col" className="py-2 pr-3 font-medium">
                      Signal Status
                    </th>
                    <th scope="col" className="py-2 pr-3 font-medium">
                      Entry / SL
                    </th>
                    <th scope="col" className="py-2 pr-3 font-medium">
                      Live LTP
                    </th>
                    <th scope="col" className="py-2 text-right font-medium">
                      Chart
                    </th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-[#1F2937]/70">
                  {filteredSignals.map((row, idx) => {
                    const isSelected = idx === selectedIndex;
                    const liveTick = latestTicks[row.symbol];
                    return (
                      <tr
                        key={`${row.symbol}-${row.direction}-${idx}`}
                        onClick={() => setSelectedIndex(idx)}
                        className={`cursor-pointer transition ${
                          isSelected
                            ? "bg-[#06B6D4]/12 ring-1 ring-inset ring-[#06B6D4]/40"
                            : "hover:bg-slate-800/40"
                        }`}
                      >
                        <td className="py-2.5 pr-3 font-semibold text-slate-100">
                          <div className="flex items-center gap-1.5">
                            <span>{row.symbol}</span>
                            {row.corporate_action_warning && (
                              <span
                                title={row.corporate_action_warning.message}
                                className="rounded border border-amber-500/50 bg-amber-500/15 px-1 py-0.5 text-[9px] font-bold text-amber-300"
                              >
                                SPLIT?
                              </span>
                            )}
                          </div>
                          <div className="text-[10px] font-normal text-slate-400">
                            {row.segment} • {row.bar_state}
                            {row.data_mode === "EOD_FALLBACK" ? " • EOD" : ""}
                            {row.segment === "FNO" && row.lot_size && row.lot_size > 1
                              ? ` • Lot ${row.lot_size}`
                              : ""}
                            {row.segment === "FNO" &&
                            row.next_lot_size &&
                            row.lot_size &&
                            row.next_lot_size !== row.lot_size
                              ? ` (Next ${row.next_lot_size})`
                              : ""}
                          </div>
                        </td>
                        <td className="py-2.5 pr-3">
                          <span
                            className={`rounded px-1.5 py-0.5 text-[10px] font-bold ${
                              row.direction === "SHORT"
                                ? "bg-[#EF4444]/15 text-[#EF4444]"
                                : "bg-[#10B981]/15 text-[#10B981]"
                            }`}
                          >
                            {row.direction}
                          </span>
                        </td>
                        <td className="tabular-mono py-2.5 pr-3 font-semibold text-[#10B981]">
                          {row.tf_score}/3
                        </td>
                        <td className="tabular-mono py-2.5 pr-3 text-slate-200">
                          {formatNum(row.adx_14, 1)}
                        </td>
                        <td className="tabular-mono py-2.5 pr-3 text-slate-200">
                          {formatNum(row.rsi_5, 1)}
                        </td>
                        <td className="py-2.5 pr-3">
                          <span
                            className={`text-[11px] font-semibold ${
                              row.obv_status.includes("PASS")
                                ? "text-[#10B981]"
                                : row.obv_status.includes("PENDING")
                                  ? "text-[#F59E0B]"
                                  : "text-slate-300"
                            }`}
                          >
                            {row.obv_status}
                          </span>
                        </td>
                        <td className="py-2.5 pr-3">{renderStatusBadge(row.status)}</td>
                        <td className="tabular-mono py-2.5 pr-3 text-slate-200">
                          <div>{formatNum(row.entry_price)}</div>
                          <div className="text-[10px] text-slate-400">
                            SL {formatNum(row.stop_loss)}
                          </div>
                        </td>
                        <td className="tabular-mono py-2.5 pr-3 text-cyan-300">
                          {liveTick ? formatNum(liveTick.ltp) : "—"}
                        </td>
                        <td className="py-2.5 text-right">
                          <button
                            type="button"
                            aria-label={`Inspect ${row.symbol} MTF chart`}
                            onClick={(e) => {
                              e.stopPropagation();
                              onInspectSymbol(row.symbol, row);
                            }}
                            className="inline-flex items-center gap-1 rounded-md border border-[#1F2937] bg-[#0B0F17] px-2 py-1 text-[11px] font-semibold text-cyan-300 hover:border-cyan-500/50"
                          >
                            <LineChart className="h-3.5 w-3.5" aria-hidden="true" />
                            Inspect
                          </button>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
        </div>
      </section>

      {/* Right 4-col Bento: Mini Chart Preview + Paper Trade Ticket */}
      <aside className="flex flex-col gap-4 xl:col-span-4">
        <div className="bento-card p-3">
          <div className="mb-2 flex items-center justify-between text-xs">
            <span className="font-semibold text-slate-100">
              {selectedRow ? `${selectedRow.symbol} • ${styleMeta.execTf}` : "Mini Chart Preview"}
            </span>
            {selectedRow && (
              <button
                type="button"
                onClick={() => onInspectSymbol(selectedRow.symbol, selectedRow)}
                className="text-[11px] font-semibold text-[#06B6D4] hover:underline"
              >
                Open Full 3-Pane →
              </button>
            )}
          </div>
          <LightweightChartPanel
            candles={miniChartData?.candles ?? []}
            multiPane={false}
            height={230}
            obvState={miniChartData?.obv_state ?? "CLOSED"}
            isLoading={isLoadingMiniChart}
            levels={
              selectedRow
                ? {
                    direction: selectedRow.direction,
                    entryPrice: selectedRow.entry_price,
                    stopLoss: selectedRow.stop_loss,
                    lot1Target: selectedRow.lot1_target,
                  }
                : undefined
            }
          />
        </div>

        <PaperTradeTicket
          api={api}
          symbol={selectedRow?.symbol ?? DEFAULT_SCAN_SYMBOLS[segment][0]}
          segment={selectedRow?.segment ?? segment}
          styleProfile={styleProfile}
          direction={ticketDirectionOverride ?? selectedRow?.direction ?? "LONG"}
          entryPrice={selectedRow?.entry_price ?? null}
          stopLoss={selectedRow?.stop_loss ?? null}
          lot1Target={selectedRow?.lot1_target ?? null}
          lotSize={selectedRow?.lot_size ?? null}
          nextLotSize={selectedRow?.next_lot_size ?? null}
          barState={selectedRow?.bar_state ?? "CONFIRMED"}
          isFeedStale={isFeedStale}
          circuitState={circuitState}
          drawerRef={ticketDrawerRef}
          onDirectionChange={setTicketDirectionOverride}
        />
      </aside>
    </div>
  );
}
