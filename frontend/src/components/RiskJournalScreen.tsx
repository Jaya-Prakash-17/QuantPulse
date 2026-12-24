import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { FormEvent } from "react";
import { Download, Search, ShieldCheck, Unlock, Upload } from "lucide-react";

import type { QuantPulseApiClient } from "../api/client";
import { ApiError } from "../api/client";
import { formatInr, formatNum } from "../constants/styles";
import type {
  CircuitState,
  CsvImportResponse,
  PaperTradeRow,
  RiskStateResponse,
  StyleProfile,
} from "../types/api";

interface RiskJournalScreenProps {
  api: QuantPulseApiClient;
  styleProfile: StyleProfile;
  onRiskStateChange?: (state: CircuitState, lossStreak: number) => void;
}

const STAGES: ReadonlyArray<{ id: CircuitState; label: string; desc: string; colorClass: string }> = [
  { id: "INDIFFERENT", label: "INDIFFERENT", desc: "1.0R Full", colorClass: "bg-[#10B981]/20 text-[#10B981] border-[#10B981]/50" },
  { id: "ALERT", label: "ALERT", desc: "1.0R Audit", colorClass: "bg-[#F59E0B]/20 text-[#F59E0B] border-[#F59E0B]/50" },
  { id: "REACT", label: "REACT", desc: "0.5R Half-Risk", colorClass: "bg-[#F97316]/20 text-[#F97316] border-[#F97316]/50" },
  { id: "QUIT", label: "QUIT", desc: "0.0R Hard Lock", colorClass: "bg-[#EF4444]/20 text-[#EF4444] border-[#EF4444]/60" },
];

export function RiskJournalScreen({
  api,
  styleProfile,
  onRiskStateChange,
}: RiskJournalScreenProps) {
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  const [riskData, setRiskData] = useState<RiskStateResponse | null>(null);
  const [trades, setTrades] = useState<PaperTradeRow[]>([]);
  const [fillBadge, setFillBadge] = useState<string>("PAPER TRADING — SIMULATED FILLS");
  const [selectedTradeId, setSelectedTradeId] = useState<number | null>(null);
  const [searchQuery, setSearchQuery] = useState<string>("");
  const [showMatrix, setShowMatrix] = useState<boolean>(false);

  const [isLoading, setIsLoading] = useState<boolean>(true);
  const [error, setError] = useState<string | null>(null);
  const [actionMsg, setActionMsg] = useState<string | null>(null);

  // CAPA Unlock state (UI-006 #4: strictly empty guided input — never pre-filled placeholder text)
  const [capaNote, setCapaNote] = useState<string>("");
  const [capaConfirmed, setCapaConfirmed] = useState<boolean>(false);
  const [empiricalAccStr, setEmpiricalAccStr] = useState<string>("21");
  const [isUnlocking, setIsUnlocking] = useState<boolean>(false);

  // Close trade & CSV import states
  const [closePriceStr, setClosePriceStr] = useState<string>("");
  const [isGapEvent, setIsGapEvent] = useState<boolean>(false);
  const [csvImportSummary, setCsvImportSummary] = useState<CsvImportResponse | null>(null);

  const loadAll = useCallback(async () => {
    setIsLoading(true);
    setError(null);
    try {
      const [rState, pTrades] = await Promise.all([
        api.fetchRiskState({ strategyKey: "sahil_5param", styleProfile }),
        api.fetchPaperTrades(200),
      ]);
      setRiskData(rState);
      onRiskStateChange?.(rState.state.circuit_state, rState.state.current_loss_streak);
      setTrades(pTrades.trades);
      setFillBadge(pTrades.fill_badge);
      if (pTrades.trades.length > 0 && selectedTradeId === null) {
        setSelectedTradeId(pTrades.trades[0].id);
      }
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Failed to load Risk & Journal data");
    } finally {
      setIsLoading(false);
    }
  }, [api, onRiskStateChange, selectedTradeId, styleProfile]);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  const filteredTrades = useMemo(() => {
    const q = searchQuery.trim().toUpperCase();
    return trades.filter((t) => !q || t.symbol.toUpperCase().includes(q));
  }, [trades, searchQuery]);

  const selectedTrade = useMemo(
    () => filteredTrades.find((t) => t.id === selectedTradeId) ?? filteredTrades[0] ?? null,
    [filteredTrades, selectedTradeId],
  );

  async function handleUnlockCapa(event: FormEvent) {
    event.preventDefault();
    if (!capaNote.trim() || capaNote.trim().length < 5 || !capaConfirmed) {
      return;
    }
    setIsUnlocking(true);
    setError(null);
    setActionMsg(null);
    try {
      const acc = Math.min(100, Math.max(0, Number.parseFloat(empiricalAccStr || "21")));
      await api.unlockCapa({
        strategy_key: "sahil_5param",
        style_profile: styleProfile,
        capa_note: capaNote.trim(),
        operator_confirmed: capaConfirmed,
        empirical_accuracy_pct: acc,
      });
      setCapaNote("");
      setCapaConfirmed(false);
      setActionMsg("CAPA review logged and circuit breaker unlocked to INDIFFERENT.");
      await loadAll();
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Failed to unlock CAPA state");
    } finally {
      setIsUnlocking(false);
    }
  }

  async function handleExportExcel() {
    setError(null);
    try {
      const blob = await api.exportPaperExcelBlob();
      const url = window.URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = "quantpulse_paper_journal.xlsx";
      document.body.appendChild(link);
      link.click();
      link.remove();
      window.URL.revokeObjectURL(url);
      setActionMsg("Exported formula-safe 4-sheet Excel workbook (.xlsx).");
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Excel export failed");
    }
  }

  async function handleCsvUpload(file: File | null) {
    if (!file) return;
    setError(null);
    setActionMsg(null);
    try {
      const res = await api.importGrowwCsv(file);
      setCsvImportSummary(res);
      setActionMsg(`Imported ${res.imported_count} sanitized Groww CSV rows.`);
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "CSV import rejected");
    }
  }

  async function handleCloseSelectedTrade() {
    if (!selectedTrade) return;
    const px = Number.parseFloat(closePriceStr);
    if (!Number.isFinite(px) || px <= 0) return;
    setError(null);
    try {
      const updated = await api.closePaperTrade(selectedTrade.id, {
        exit_price: px,
        is_gap_event: isGapEvent,
      });
      setClosePriceStr("");
      setActionMsg(
        `Trade #${updated.trade_id} closed (Realized ${formatNum(updated.realized_r)}R, Penalty=${updated.behavior_penalty}).`,
      );
      await loadAll();
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Failed to close paper trade");
    }
  }

  const snap = riskData?.state;

  return (
    <div className="space-y-4" data-testid="screen-risk-journal">
      {error && (
        <div role="alert" className="rounded-lg border border-red-500/40 bg-red-950/40 px-4 py-2.5 text-xs text-red-200">
          {error}
        </div>
      )}
      {actionMsg && (
        <div role="status" className="rounded-lg border border-[#10B981]/40 bg-[#10B981]/12 px-4 py-2 text-xs text-emerald-100">
          {actionMsg}
        </div>
      )}

      {/* Top Bento: 4-Stage Statistical Risk Circuit Breaker */}
      <section className="bento-card p-4" data-testid="risk-circuit-breaker-card">
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-[#1F2937] pb-3">
          <div>
            <h1 className="text-base font-semibold text-slate-100">
              Statistical Risk Circuit Breaker (13-Tier Matrix)
            </h1>
            <p className="text-xs text-slate-400">
              Style: <strong className="text-slate-200">{styleProfile}</strong> • 30-Loss Accuracy Lock
              ({snap ? `${snap.logged_losses_count}/30 closed losses` : "—"})
            </p>
          </div>

          <button
            type="button"
            onClick={() => setShowMatrix((prev) => !prev)}
            className="rounded-lg border border-[#1F2937] bg-[#0B0F17] px-3 py-1.5 text-xs font-semibold text-cyan-300 hover:border-cyan-500/40"
          >
            {showMatrix ? "Hide 13-Tier Matrix" : "View 13-Tier Matrix"}
          </button>
        </div>

        {isLoading && !snap ? (
          <div className="mt-4 h-24 animate-pulse rounded-lg bg-[#0B0F17]" aria-busy="true" />
        ) : (
          <>
            <div className="mt-3 grid grid-cols-2 gap-2 md:grid-cols-4">
              {STAGES.map((stage) => {
                const isActive = snap?.circuit_state === stage.id;
                return (
                  <div
                    key={stage.id}
                    className={`rounded-lg border px-3 py-2.5 text-xs transition ${
                      isActive
                        ? stage.colorClass
                        : "border-[#1F2937] bg-[#0B0F17] text-slate-400"
                    }`}
                  >
                    <div className="flex items-center justify-between font-bold">
                      <span>{stage.label}</span>
                      {isActive && <span className="text-[10px]">ACTIVE</span>}
                    </div>
                    <div className="mt-0.5 text-[11px] opacity-90">{stage.desc}</div>
                  </div>
                );
              })}
            </div>

            {snap && (
              <div className="tabular-mono mt-3 grid grid-cols-2 gap-2 text-xs md:grid-cols-5">
                <div className="rounded border border-[#1F2937] bg-[#0B0F17] p-2.5">
                  <div className="text-[11px] text-slate-400">Loss Streak</div>
                  <div className="mt-0.5 font-bold text-slate-100">{snap.current_loss_streak}</div>
                </div>
                <div className="rounded border border-[#1F2937] bg-[#0B0F17] p-2.5">
                  <div className="text-[11px] text-slate-400">System Accuracy</div>
                  <div className="mt-0.5 font-bold text-[#F59E0B]">
                    {formatNum(snap.system_accuracy_pct, 0)}%
                  </div>
                </div>
                <div className="rounded border border-[#1F2937] bg-[#0B0F17] p-2.5">
                  <div className="text-[11px] text-slate-400">OBS / OAS</div>
                  <div className="mt-0.5 font-bold text-slate-100">
                    {formatNum(snap.current_obs_pct, 2)}% (OAS {snap.current_oas})
                  </div>
                </div>
                <div className="rounded border border-[#1F2937] bg-[#0B0F17] p-2.5">
                  <div className="text-[11px] text-slate-400">1R Value</div>
                  <div className="mt-0.5 font-bold text-[#10B981]">
                    {formatInr(snap.current_r_value, 0)}
                  </div>
                </div>
                <div className="rounded border border-[#1F2937] bg-[#0B0F17] p-2.5">
                  <div className="text-[11px] text-slate-400">Size Multiplier</div>
                  <div className="mt-0.5 font-bold text-cyan-300">{snap.size_multiplier}R</div>
                </div>
              </div>
            )}

            {showMatrix && riskData?.matrix_13_tiers && (
              <div className="mt-3 overflow-x-auto rounded-lg border border-[#1F2937] bg-[#0B0F17] p-2">
                <table className="tabular-mono w-full text-left text-[11px]">
                  <thead>
                    <tr className="border-b border-[#1F2937] text-slate-400">
                      <th scope="col" className="px-2 py-1">
                        Acc %
                      </th>
                      <th scope="col" className="px-2 py-1">
                        Indiff
                      </th>
                      <th scope="col" className="px-2 py-1">
                        Alert
                      </th>
                      <th scope="col" className="px-2 py-1">
                        React
                      </th>
                      <th scope="col" className="px-2 py-1">
                        Quit
                      </th>
                      <th scope="col" className="px-2 py-1">
                        OBS %
                      </th>
                      <th scope="col" className="px-2 py-1">
                        OAS
                      </th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-[#1F2937]/60">
                    {riskData.matrix_13_tiers.map((row) => (
                      <tr key={row.accuracy_pct}>
                        <td className="px-2 py-1 font-bold text-slate-100">{row.accuracy_pct}%</td>
                        <td className="px-2 py-1 text-slate-300">&lt;={row.indifferent_max}</td>
                        <td className="px-2 py-1 text-[#F59E0B]">{row.alert_at}</td>
                        <td className="px-2 py-1 text-[#F97316]">{row.react_at}</td>
                        <td className="px-2 py-1 text-[#EF4444]">{row.quit_at}</td>
                        <td className="px-2 py-1 text-slate-300">{row.table_obs_pct}%</td>
                        <td className="px-2 py-1 text-cyan-300">{row.oas}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </>
        )}
      </section>

      {/* Bottom Split: Trade Journal (8 cols) + Selected Trade & CAPA Box (4 cols) */}
      <div className="grid grid-cols-1 gap-4 xl:grid-cols-12">
        <section className="bento-card p-4 xl:col-span-8">
          <div className="flex flex-wrap items-center justify-between gap-3 border-b border-[#1F2937] pb-3">
            <div>
              <h2 className="text-sm font-semibold text-slate-100">Paper Trade Journal</h2>
              <p className="text-[11px] text-[#F59E0B]">{fillBadge}</p>
            </div>

            <div className="flex flex-wrap items-center gap-2">
              <div className="relative">
                <Search
                  className="pointer-events-none absolute top-2 left-2.5 h-3.5 w-3.5 text-slate-400"
                  aria-hidden="true"
                />
                <input
                  type="search"
                  aria-label="Filter journal trades"
                  placeholder="Filter symbol…"
                  value={searchQuery}
                  onChange={(e) => setSearchQuery(e.target.value)}
                  className="w-36 rounded-lg border border-[#1F2937] bg-[#0B0F17] py-1.5 pr-2 pl-8 text-xs text-slate-100"
                />
              </div>

              <input
                ref={fileInputRef}
                type="file"
                accept=".csv"
                className="hidden"
                aria-label="Upload Groww CSV"
                onChange={(e) => void handleCsvUpload(e.target.files?.[0] ?? null)}
              />
              <button
                type="button"
                onClick={() => fileInputRef.current?.click()}
                className="inline-flex items-center gap-1.5 rounded-lg border border-[#1F2937] bg-[#0B0F17] px-3 py-1.5 text-xs font-semibold text-slate-200 hover:border-cyan-500/40"
              >
                <Upload className="h-3.5 w-3.5" aria-hidden="true" />
                Import CSV
              </button>

              <button
                type="button"
                onClick={handleExportExcel}
                data-testid="export-excel-btn"
                className="inline-flex items-center gap-1.5 rounded-lg bg-[#10B981] px-3 py-1.5 text-xs font-bold text-slate-950 hover:bg-emerald-400"
              >
                <Download className="h-3.5 w-3.5" aria-hidden="true" />
                Export Excel (.xlsx)
              </button>
            </div>
          </div>

          {csvImportSummary && (
            <div className="mt-3 rounded border border-cyan-500/40 bg-cyan-950/30 px-3 py-2 text-xs text-cyan-100">
              Parsed <strong>{csvImportSummary.imported_count}</strong> sanitized Groww CSV ledger row(s).
            </div>
          )}

          {isLoading ? (
            <div className="mt-4 space-y-2" aria-busy="true">
              <div className="h-10 animate-pulse rounded bg-[#0B0F17]" />
              <div className="h-10 animate-pulse rounded bg-[#0B0F17]" />
            </div>
          ) : filteredTrades.length === 0 ? (
            <div
              data-testid="empty-journal-cta"
              className="mt-6 rounded-xl border border-dashed border-[#1F2937] bg-[#0B0F17] p-8 text-center text-xs text-slate-400"
            >
              <p className="font-semibold text-slate-200">No paper trades logged yet.</p>
              <p className="mt-1">
                Stage a paper trade from the Opportunity Screener or Chart Inspector to build your R
                audit &amp; behavioral discipline log.
              </p>
            </div>
          ) : (
            <div className="mt-3 overflow-x-auto">
              <table className="w-full border-collapse text-left text-xs">
                <thead>
                  <tr className="border-b border-[#1F2937] text-[11px] uppercase text-slate-400">
                    <th scope="col" className="py-2 pr-3">
                      Symbol
                    </th>
                    <th scope="col" className="py-2 pr-3">
                      Dir / Status
                    </th>
                    <th scope="col" className="py-2 pr-3">
                      Entry / SL
                    </th>
                    <th scope="col" className="py-2 pr-3">
                      Lot 2 Trail
                    </th>
                    <th scope="col" className="py-2 pr-3">
                      Net P&amp;L
                    </th>
                    <th scope="col" className="py-2 pr-3">
                      Realized R
                    </th>
                    <th scope="col" className="py-2">
                      Behavior Flag
                    </th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-[#1F2937]/70">
                  {filteredTrades.map((tr) => {
                    const isBreakevenTrailed =
                      (tr.lot1_exit_price !== null ||
                        tr.lot1_status === "MILESTONE_HIT" ||
                        tr.lot1_status === "CLOSED") &&
                      tr.entry_price !== null &&
                      tr.current_sl !== null &&
                      (tr.direction === "LONG"
                        ? tr.current_sl >= tr.entry_price
                        : tr.current_sl <= tr.entry_price);
                    return (
                      <tr
                        key={tr.id}
                        onClick={() => setSelectedTradeId(tr.id)}
                        className={`cursor-pointer ${
                          selectedTrade?.id === tr.id ? "bg-[#06B6D4]/12" : "hover:bg-slate-800/40"
                        }`}
                      >
                        <td className="py-2.5 pr-3 font-semibold text-slate-100">
                          <div>{tr.symbol}</div>
                          <div className="text-[10px] font-normal text-slate-400">
                            {tr.segment} • #{tr.id}
                          </div>
                        </td>
                        <td className="py-2.5 pr-3">
                          <span className="font-bold text-slate-200">{tr.direction}</span>
                          <div className="text-[10px] text-slate-400">{tr.status}</div>
                        </td>
                        <td className="tabular-mono py-2.5 pr-3 text-slate-200">
                          <div>{formatNum(tr.entry_price)}</div>
                          <div className="text-[10px] text-slate-400">SL {formatNum(tr.initial_sl)}</div>
                        </td>
                        <td className="py-2.5 pr-3">
                          {isBreakevenTrailed ? (
                            <span className="rounded bg-[#06B6D4]/20 px-1.5 py-0.5 text-[10px] font-semibold text-[#06B6D4]">
                              Breakeven-Trailed
                            </span>
                          ) : (
                            <span className="text-[11px] text-slate-400">Initial Stop</span>
                          )}
                        </td>
                        <td
                          className={`tabular-mono py-2.5 pr-3 font-semibold ${
                            (tr.net_pnl ?? 0) >= 0 ? "text-[#10B981]" : "text-[#EF4444]"
                          }`}
                        >
                          {formatInr(tr.net_pnl)}
                        </td>
                        <td className="tabular-mono py-2.5 pr-3 text-slate-100">
                          {tr.realized_r !== null ? `${formatNum(tr.realized_r)}R` : "—"}
                        </td>
                        <td className="py-2.5">
                          {tr.behavior_penalty < 0 ? (
                            <span className="rounded bg-[#EF4444]/20 px-1.5 py-0.5 text-[10px] font-bold text-[#EF4444]">
                              -1 SL PENALTY
                            </span>
                          ) : (
                            <span className="inline-flex items-center gap-1 rounded bg-[#10B981]/15 px-1.5 py-0.5 text-[10px] font-bold text-[#10B981]">
                              <ShieldCheck className="h-3 w-3" aria-hidden="true" />
                              PASS
                            </span>
                          )}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
        </section>

        {/* Right 4 cols: Selected Trade Actions + Guided CAPA Unlock Form (UI-006 #4) */}
        <aside className="space-y-4 xl:col-span-4">
          {selectedTrade &&
            (selectedTrade.status === "OPEN" || selectedTrade.status === "PARTIAL") && (
            <div className="bento-card space-y-2.5 p-4">
              <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-200">
                Close Trade #{selectedTrade.id} ({selectedTrade.symbol})
              </h3>
              <div className="flex gap-2">
                <input
                  type="number"
                  step="0.05"
                  min="0.05"
                  aria-label="Manual Exit Price"
                  placeholder="Exit Price"
                  value={closePriceStr}
                  onChange={(e) => setClosePriceStr(e.target.value)}
                  className="tabular-mono w-full rounded border border-[#1F2937] bg-[#0B0F17] px-2.5 py-1.5 text-xs text-slate-100"
                />
                <button
                  type="button"
                  onClick={handleCloseSelectedTrade}
                  className="rounded bg-[#06B6D4] px-3 py-1.5 text-xs font-bold text-slate-950"
                >
                  Close
                </button>
              </div>
              <label className="flex items-center gap-2 text-[11px] text-slate-300">
                <input
                  type="checkbox"
                  checked={isGapEvent}
                  onChange={(e) => setIsGapEvent(e.target.checked)}
                />
                Documented Gap Event (waives -1 SL discipline penalty)
              </label>
            </div>
          )}

          <form onSubmit={handleUnlockCapa} className="bento-card space-y-3 p-4">
            <div className="flex items-center justify-between border-b border-[#1F2937] pb-2">
              <h2 className="text-sm font-semibold text-slate-100">CAPA Review &amp; QUIT Unlock</h2>
              <Unlock className="h-4 w-4 text-[#06B6D4]" aria-hidden="true" />
            </div>

            <div>
              <label htmlFor="capa-unlock-textarea" className="block text-[11px] text-slate-400">
                Corrective &amp; Preventive Action (CAPA) Note
              </label>
              <textarea
                id="capa-unlock-textarea"
                data-testid="capa-unlock-textarea"
                rows={4}
                required
                minLength={5}
                value={capaNote}
                onChange={(e) => setCapaNote(e.target.value)}
                placeholder="Enter root-cause diagnosis and corrective action rule before unlocking circuit breaker (minimum 5 characters)…"
                className="mt-1 w-full rounded-lg border border-[#1F2937] bg-[#0B0F17] p-2.5 text-xs text-slate-100 placeholder:text-slate-500"
              />
            </div>

            <div>
              <label htmlFor="capa-empirical-acc" className="block text-[11px] text-slate-400">
                Updated Empirical Accuracy (%)
              </label>
              <input
                id="capa-empirical-acc"
                type="number"
                min="0"
                max="100"
                value={empiricalAccStr}
                onChange={(e) => setEmpiricalAccStr(e.target.value)}
                className="tabular-mono mt-1 w-full rounded border border-[#1F2937] bg-[#0B0F17] px-2.5 py-1.5 text-xs text-slate-100"
              />
            </div>

            <label className="flex items-center gap-2 text-xs text-slate-300">
              <input
                type="checkbox"
                checked={capaConfirmed}
                onChange={(e) => setCapaConfirmed(e.target.checked)}
              />
              Operator confirms post-loss-streak CAPA review complete
            </label>

            <button
              type="submit"
              disabled={isUnlocking || capaNote.trim().length < 5 || !capaConfirmed}
              data-testid="capa-unlock-submit"
              className="w-full rounded-lg bg-[#06B6D4] px-3 py-2 text-xs font-bold text-slate-950 transition hover:bg-cyan-400 disabled:cursor-not-allowed disabled:bg-slate-800 disabled:text-slate-500"
            >
              {isUnlocking ? "Logging CAPA…" : "Log CAPA & Unlock Circuit Breaker"}
            </button>
          </form>

          {riskData && riskData.audit_log.length > 0 && (
            <div className="bento-card p-4">
              <h3 className="mb-2 text-xs font-semibold uppercase tracking-wider text-slate-300">
                Recent Risk Audit Log
              </h3>
              <ul className="space-y-2 text-[11px]">
                {riskData.audit_log.slice(0, 5).map((entry) => (
                  <li key={entry.id} className="rounded border border-[#1F2937] bg-[#0B0F17] p-2">
                    <div className="font-semibold text-slate-200">
                      {entry.prev_state} → {entry.new_state}
                    </div>
                    <div className="text-slate-400">{entry.trigger_reason}</div>
                    {entry.capa_note && <div className="mt-1 text-cyan-300">CAPA: {entry.capa_note}</div>}
                  </li>
                ))}
              </ul>
            </div>
          )}
        </aside>
      </div>
    </div>
  );
}
