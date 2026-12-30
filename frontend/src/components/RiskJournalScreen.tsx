import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { FormEvent } from "react";
import {
  Download,
  PlayCircle,
  Plus,
  Search,
  ShieldCheck,
  Trash2,
  Unlock,
  Upload,
} from "lucide-react";

import type { QuantPulseApiClient } from "../api/client";
import { ApiError } from "../api/client";
import { formatInr, formatIstDateTime, formatNum } from "../constants/styles";
import type {
  CircuitState,
  CsvImportResponse,
  Direction,
  LastPaperReconcileSummary,
  PaperTradeRow,
  RiskStateResponse,
  Segment,
  StyleProfile,
} from "../types/api";

interface RiskJournalScreenProps {
  api: QuantPulseApiClient;
  styleProfile: StyleProfile;
  onRiskStateChange?: (state: CircuitState, lossStreak: number) => void;
}

type StatusFilter = "ALL" | "PENDING" | "OPEN" | "CLOSED";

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
  const [lastReconcile, setLastReconcile] = useState<LastPaperReconcileSummary | null>(null);
  const [selectedTradeId, setSelectedTradeId] = useState<number | null>(null);
  const [checkedIds, setCheckedIds] = useState<number[]>([]);
  const [statusFilter, setStatusFilter] = useState<StatusFilter>("ALL");
  const [searchQuery, setSearchQuery] = useState<string>("");
  const [showMatrix, setShowMatrix] = useState<boolean>(false);

  const [isLoading, setIsLoading] = useState<boolean>(true);
  const [isSimulating, setIsSimulating] = useState<boolean>(false);
  const [isDeleting, setIsDeleting] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);
  const [actionMsg, setActionMsg] = useState<string | null>(null);

  // Delete confirmation modal state
  const [pendingDeleteIds, setPendingDeleteIds] = useState<number[] | null>(null);
  const [recalcRiskOnDelete, setRecalcRiskOnDelete] = useState<boolean>(false);
  const [deleteError, setDeleteError] = useState<string | null>(null);

  // CAPA Unlock state (UI-006 #4: strictly empty guided input)
  const [capaNote, setCapaNote] = useState<string>("");
  const [capaConfirmed, setCapaConfirmed] = useState<boolean>(false);
  const [empiricalAccStr, setEmpiricalAccStr] = useState<string>("21");
  const [isUnlocking, setIsUnlocking] = useState<boolean>(false);

  // Close trade & CSV import states
  const [closePriceStr, setClosePriceStr] = useState<string>("");
  const [isGapEvent, setIsGapEvent] = useState<boolean>(false);
  const [csvImportSummary, setCsvImportSummary] = useState<CsvImportResponse | null>(null);

  // Manual Trade Entry modal state (V2.9.4 A1)
  const [showManualModal, setShowManualModal] = useState<boolean>(false);
  const [manualMode, setManualMode] = useState<"OPEN" | "CLOSED">("OPEN");
  const [manualSymbol, setManualSymbol] = useState<string>("");
  const [manualSegment, setManualSegment] = useState<Segment>("CASH");
  const [manualDirection, setManualDirection] = useState<Direction>("LONG");
  const [manualStrategy, setManualStrategy] = useState<string>("sahil_5param");
  const [manualStyle, setManualStyle] = useState<StyleProfile>(styleProfile);
  const [manualEntryStr, setManualEntryStr] = useState<string>("");
  const [manualSlStr, setManualSlStr] = useState<string>("");
  const [manualTargetStr, setManualTargetStr] = useState<string>("");
  const [manualQtyStr, setManualQtyStr] = useState<string>("1");
  const [manualLotSize, setManualLotSize] = useState<number>(1);
  const [manualEntryAt, setManualEntryAt] = useState<string>(() =>
    new Date().toISOString().slice(0, 16),
  );
  const [manualExitStr, setManualExitStr] = useState<string>("");
  const [manualExitAt, setManualExitAt] = useState<string>(() =>
    new Date().toISOString().slice(0, 16),
  );
  const [manualGapEvent, setManualGapEvent] = useState<boolean>(false);
  const [manualUpdateRisk, setManualUpdateRisk] = useState<boolean>(true);
  const [manualNotes, setManualNotes] = useState<string>("");
  const [manualError, setManualError] = useState<string | null>(null);
  const [isSavingManual, setIsSavingManual] = useState<boolean>(false);

  useEffect(() => {
    if (!showManualModal || manualSegment !== "FNO") {
      if (manualSegment !== "FNO") setManualLotSize(1);
      return;
    }
    const clean = manualSymbol.trim().toUpperCase();
    if (!clean) return;
    let cancelled = false;
    api
      .fetchFnoLotSize(clean, "FNO")
      .then((info) => {
        if (!cancelled && info.lot_size > 0) {
          setManualLotSize(info.lot_size);
          setManualQtyStr((prev) => {
            const parsed = Number.parseInt(prev, 10);
            if (!Number.isFinite(parsed) || parsed < info.lot_size) {
              return String(info.lot_size);
            }
            const snapped = Math.max(info.lot_size, Math.round(parsed / info.lot_size) * info.lot_size);
            return String(snapped);
          });
        }
      })
      .catch(() => {
        // Keep current lot size if lookup unavailable
      });
    return () => {
      cancelled = true;
    };
  }, [api, showManualModal, manualSegment, manualSymbol]);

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
      setLastReconcile(pTrades.last_reconcile ?? null);
      if (pTrades.trades.length > 0 && selectedTradeId === null) {
        setSelectedTradeId(pTrades.trades[0].id);
      }
      setCheckedIds((prev) => prev.filter((id) => pTrades.trades.some((t) => t.id === id)));
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Failed to load Risk & Journal data");
    } finally {
      setIsLoading(false);
    }
  }, [api, onRiskStateChange, selectedTradeId, styleProfile]);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  const counts = useMemo(() => {
    let pending = 0;
    let open = 0;
    let closed = 0;
    let unrealized = 0;
    for (const t of trades) {
      if (t.status === "PENDING") pending += 1;
      else if (t.status === "OPEN" || t.status === "PARTIAL") {
        open += 1;
        unrealized += Number(t.mtm_unrealized_pnl ?? 0);
      } else if (t.status === "CLOSED") closed += 1;
    }
    return { pending, open, closed, unrealized };
  }, [trades]);

  const filteredTrades = useMemo(() => {
    const q = searchQuery.trim().toUpperCase();
    return trades.filter((t) => {
      if (q && !t.symbol.toUpperCase().includes(q)) return false;
      if (statusFilter === "PENDING") return t.status === "PENDING";
      if (statusFilter === "OPEN") return t.status === "OPEN" || t.status === "PARTIAL";
      if (statusFilter === "CLOSED") return t.status === "CLOSED";
      return true;
    });
  }, [trades, searchQuery, statusFilter]);

  const selectedTrade = useMemo(
    () => filteredTrades.find((t) => t.id === selectedTradeId) ?? filteredTrades[0] ?? null,
    [filteredTrades, selectedTradeId],
  );

  const modalTrades = useMemo(() => {
    if (!pendingDeleteIds) return [];
    const set = new Set(pendingDeleteIds);
    return trades.filter((t) => set.has(t.id));
  }, [pendingDeleteIds, trades]);

  const allVisibleChecked =
    filteredTrades.length > 0 && filteredTrades.every((t) => checkedIds.includes(t.id));

  function toggleRowChecked(id: number) {
    setCheckedIds((prev) =>
      prev.includes(id) ? prev.filter((item) => item !== id) : [...prev, id],
    );
  }

  function toggleSelectAllVisible() {
    if (allVisibleChecked) {
      const visibleSet = new Set(filteredTrades.map((t) => t.id));
      setCheckedIds((prev) => prev.filter((id) => !visibleSet.has(id)));
    } else {
      setCheckedIds((prev) => {
        const next = new Set(prev);
        for (const t of filteredTrades) next.add(t.id);
        return Array.from(next);
      });
    }
  }

  async function handleConfirmDelete() {
    if (!pendingDeleteIds || pendingDeleteIds.length === 0) return;
    setIsDeleting(true);
    setDeleteError(null);
    setError(null);
    setActionMsg(null);
    try {
      const res =
        pendingDeleteIds.length === 1
          ? await api.deletePaperTrade(pendingDeleteIds[0], recalcRiskOnDelete)
          : await api.bulkDeletePaperTrades(pendingDeleteIds, recalcRiskOnDelete);
      setActionMsg(`Deleted ${res.deleted_ids.length} paper trade(s).`);
      if (selectedTradeId !== null && res.deleted_ids.includes(selectedTradeId)) {
        setSelectedTradeId(null);
      }
      setCheckedIds((prev) => prev.filter((id) => !res.deleted_ids.includes(id)));
      setPendingDeleteIds(null);
      setRecalcRiskOnDelete(false);
      setDeleteError(null);
      await loadAll();
    } catch (err) {
      const msg = err instanceof ApiError ? err.detail : "Failed to delete paper trade(s)";
      setDeleteError(msg);
      setError(msg);
    } finally {
      setIsDeleting(false);
    }
  }

  async function handleSimulateEod() {
    setIsSimulating(true);
    setError(null);
    setActionMsg(null);
    try {
      const res = await api.simulatePaperEod("NSE");
      if (res.last_reconcile) {
        setLastReconcile(res.last_reconcile);
      }
      setActionMsg(
        `Simulated ${res.trades_checked} active trade(s): ${res.triggered_count} triggered, ${res.lot1_hit_count} L1 hit, ${res.closed_count} closed, ${res.expired_count} expired.`,
      );
      await loadAll();
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Candle simulation failed");
    } finally {
      setIsSimulating(false);
    }
  }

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

  async function handleSubmitManualTrade(event: FormEvent) {
    event.preventDefault();
    setManualError(null);
    const sym = manualSymbol.trim().toUpperCase();
    if (!sym) {
      setManualError("Enter a valid NSE symbol (e.g. RELIANCE).");
      return;
    }
    const entryPx = Number.parseFloat(manualEntryStr);
    const slPx = Number.parseFloat(manualSlStr);
    const targetPx = manualTargetStr.trim() ? Number.parseFloat(manualTargetStr) : null;
    const rawQty = Number.parseInt(manualQtyStr, 10);
    if (!Number.isFinite(entryPx) || entryPx <= 0 || !Number.isFinite(slPx) || slPx <= 0) {
      setManualError("Entry Price and Initial SL must be positive numbers.");
      return;
    }
    if (manualDirection === "LONG" && slPx >= entryPx) {
      setManualError("LONG Initial SL must be strictly below Entry Price.");
      return;
    }
    if (manualDirection === "SHORT" && slPx <= entryPx) {
      setManualError("SHORT Initial SL must be strictly above Entry Price.");
      return;
    }
    if (targetPx !== null) {
      if (!Number.isFinite(targetPx) || targetPx <= 0) {
        setManualError("Lot-1 Target must be a positive number.");
        return;
      }
      if (manualDirection === "LONG" && targetPx <= entryPx) {
        setManualError("LONG Lot-1 Target must be strictly above Entry Price.");
        return;
      }
      if (manualDirection === "SHORT" && targetPx >= entryPx) {
        setManualError("SHORT Lot-1 Target must be strictly below Entry Price.");
        return;
      }
    }
    if (!Number.isFinite(rawQty) || rawQty < 1) {
      setManualError("Quantity must be at least 1.");
      return;
    }
    if (manualSegment === "FNO" && manualLotSize > 1 && rawQty % manualLotSize !== 0) {
      setManualError(`F&O quantity must be a multiple of lot size ${manualLotSize}.`);
      return;
    }

    const entryIso = manualEntryAt ? new Date(manualEntryAt).toISOString() : new Date().toISOString();
    let exitPx: number | null = null;
    let exitIso: string | null = null;
    if (manualMode === "CLOSED") {
      exitPx = Number.parseFloat(manualExitStr);
      if (!Number.isFinite(exitPx) || exitPx <= 0) {
        setManualError("Closed trade requires a positive Exit Price.");
        return;
      }
      exitIso = manualExitAt ? new Date(manualExitAt).toISOString() : entryIso;
      if (new Date(exitIso).getTime() < new Date(entryIso).getTime()) {
        setManualError("Exit time must be on or after Entry time.");
        return;
      }
    }

    setIsSavingManual(true);
    setError(null);
    setActionMsg(null);
    try {
      const res = await api.addManualTrade({
        status_mode: manualMode,
        symbol: sym,
        segment: manualSegment,
        strategy_key: manualStrategy,
        style_profile: manualStyle,
        direction: manualDirection,
        entry_price: entryPx,
        initial_sl: slPx,
        lot1_target: targetPx,
        total_qty: rawQty,
        lot_size: manualSegment === "FNO" ? manualLotSize : 1,
        entry_time_utc: entryIso,
        exit_price: manualMode === "CLOSED" ? exitPx : null,
        exit_time_utc: manualMode === "CLOSED" ? exitIso : null,
        is_gap_event: manualMode === "CLOSED" ? manualGapEvent : false,
        update_risk_state: manualMode === "CLOSED" ? manualUpdateRisk : false,
        capa_notes: manualNotes.trim() || null,
      });
      setShowManualModal(false);
      setManualSymbol("");
      setManualEntryStr("");
      setManualSlStr("");
      setManualTargetStr("");
      setManualExitStr("");
      setManualNotes("");
      setManualGapEvent(false);
      setActionMsg(
        `Logged manual ${res.status} trade #${res.trade_id} (${res.symbol}${
          res.net_pnl !== null ? `, Net ${formatInr(res.net_pnl)}` : ""
        }).`,
      );
      await loadAll();
    } catch (err) {
      const msg = err instanceof ApiError ? err.detail : "Failed to save manual trade entry";
      setManualError(msg);
    } finally {
      setIsSavingManual(false);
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

      {/* Top KPI Strip + 4-Stage Statistical Risk Circuit Breaker */}
      <section className="bento-card p-4" data-testid="risk-circuit-breaker-card">
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-[#1F2937] pb-3">
          <div>
            <h1 className="text-base font-semibold text-slate-100">
              Paper Book &amp; Statistical Risk Circuit Breaker
            </h1>
            <p className="text-xs text-slate-400">
              MASTER 13-Tier Matrix • Style: <strong className="text-slate-200">{styleProfile}</strong> • 30-Loss Lock
              (
              <span title="Cumulative losses tracked in risk_state across closed paper trades and imported history">
                {snap ? `${snap.logged_losses_count}/30 cumulative logged losses` : "—"}
              </span>
              )
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            {lastReconcile && (
              <span
                data-testid="last-reconcile-pill"
                className={`rounded-full border px-2.5 py-1 text-[10px] font-semibold ${
                  lastReconcile.error
                    ? "border-amber-500/40 bg-amber-950/40 text-amber-200"
                    : "border-[#10B981]/40 bg-[#10B981]/10 text-emerald-200"
                }`}
              >
                {lastReconcile.error
                  ? `Reconcile error • ${lastReconcile.trigger}`
                  : `${
                      lastReconcile.trigger === "startup"
                        ? "Auto-reconciled on start"
                        : lastReconcile.trigger === "post_sync"
                          ? "Auto-reconciled post-sync"
                          : "Reconciled manually"
                    } • ${formatIstDateTime(lastReconcile.ran_at_utc)} • ${
                      lastReconcile.updated_trade_ids.length
                    } updated`}
              </span>
            )}
            <button
              type="button"
              data-testid="simulate-eod-btn"
              disabled={isSimulating}
              onClick={() => void handleSimulateEod()}
              className="inline-flex items-center gap-1.5 rounded-lg border border-cyan-500/40 bg-cyan-500/10 px-3 py-1.5 text-xs font-semibold text-cyan-200 hover:bg-cyan-500/20 disabled:opacity-60"
            >
              <PlayCircle className="h-3.5 w-3.5" aria-hidden="true" />
              {isSimulating ? "Simulating…" : "Simulate Against Latest Candles"}
            </button>
            <button
              type="button"
              onClick={() => setShowMatrix((prev) => !prev)}
              className="rounded-lg border border-[#1F2937] bg-[#0B0F17] px-3 py-1.5 text-xs font-semibold text-slate-200 hover:border-cyan-500/40"
            >
              {showMatrix ? "Hide 13-Tier Matrix" : "View 13-Tier Matrix"}
            </button>
          </div>
        </div>

        {/* Active Paper Book KPI Strip */}
        <div className="tabular-mono mt-3 grid grid-cols-2 gap-2 text-xs md:grid-cols-4">
          <div className="rounded-lg border border-[#1F2937] bg-[#0B0F17] px-3 py-2">
            <div className="text-[10px] uppercase text-slate-400">Pending Orders</div>
            <div className="mt-0.5 text-sm font-bold text-amber-300">{counts.pending}</div>
          </div>
          <div className="rounded-lg border border-[#1F2937] bg-[#0B0F17] px-3 py-2">
            <div className="text-[10px] uppercase text-slate-400">Open Positions</div>
            <div className="mt-0.5 text-sm font-bold text-cyan-300">{counts.open}</div>
          </div>
          <div className="rounded-lg border border-[#1F2937] bg-[#0B0F17] px-3 py-2">
            <div className="text-[10px] uppercase text-slate-400">Closed Trades</div>
            <div className="mt-0.5 text-sm font-bold text-slate-100">{counts.closed}</div>
          </div>
          <div className="rounded-lg border border-[#1F2937] bg-[#0B0F17] px-3 py-2">
            <div className="text-[10px] uppercase text-slate-400">Unrealized MTM</div>
            <div
              className={`mt-0.5 text-sm font-bold ${
                counts.unrealized >= 0 ? "text-[#10B981]" : "text-[#EF4444]"
              }`}
            >
              {counts.open > 0 ? formatInr(counts.unrealized) : "—"}
            </div>
          </div>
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
                    className={`rounded-lg border px-3 py-2 text-xs transition ${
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
                      <th scope="col" className="px-2 py-1">Acc %</th>
                      <th scope="col" className="px-2 py-1">Indiff</th>
                      <th scope="col" className="px-2 py-1">Alert</th>
                      <th scope="col" className="px-2 py-1">React</th>
                      <th scope="col" className="px-2 py-1">Quit</th>
                      <th scope="col" className="px-2 py-1">OBS %</th>
                      <th scope="col" className="px-2 py-1">OAS</th>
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
              <div className="inline-flex rounded-lg border border-[#1F2937] bg-[#0B0F17] p-0.5 text-[11px]">
                {(["ALL", "PENDING", "OPEN", "CLOSED"] as const).map((tab) => (
                  <button
                    key={tab}
                    type="button"
                    onClick={() => setStatusFilter(tab)}
                    className={`rounded px-2 py-1 font-semibold transition ${
                      statusFilter === tab
                        ? "bg-[#06B6D4] text-slate-950"
                        : "text-slate-400 hover:text-white"
                    }`}
                  >
                    {tab}
                  </button>
                ))}
              </div>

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
                  className="w-32 rounded-lg border border-[#1F2937] bg-[#0B0F17] py-1.5 pr-2 pl-8 text-xs text-slate-100"
                />
              </div>

              {checkedIds.length > 0 && (
                <button
                  type="button"
                  data-testid="bulk-delete-btn"
                  onClick={() => {
                    setDeleteError(null);
                    setPendingDeleteIds(checkedIds);
                  }}
                  className="inline-flex items-center gap-1 rounded-lg border border-rose-500/50 bg-rose-500/15 px-2.5 py-1.5 text-xs font-semibold text-rose-200 hover:bg-rose-500/25"
                >
                  <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                  Delete ({checkedIds.length})
                </button>
              )}

              <button
                type="button"
                data-testid="add-manual-trade-btn"
                onClick={() => {
                  setManualError(null);
                  setManualStyle(styleProfile);
                  setShowManualModal(true);
                }}
                className="inline-flex items-center gap-1 rounded-lg border border-cyan-500/50 bg-cyan-500/15 px-2.5 py-1.5 text-xs font-semibold text-cyan-200 hover:bg-cyan-500/25"
              >
                <Plus className="h-3.5 w-3.5" aria-hidden="true" />
                Add Trade Entry
              </button>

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
                className="inline-flex items-center gap-1.5 rounded-lg border border-[#1F2937] bg-[#0B0F17] px-2.5 py-1.5 text-xs font-semibold text-slate-200 hover:border-cyan-500/40"
              >
                <Upload className="h-3.5 w-3.5" aria-hidden="true" />
                Import CSV
              </button>

              <button
                type="button"
                onClick={handleExportExcel}
                data-testid="export-excel-btn"
                className="inline-flex items-center gap-1.5 rounded-lg bg-[#10B981] px-2.5 py-1.5 text-xs font-bold text-slate-950 hover:bg-emerald-400"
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
                Stage a conditional <strong className="text-amber-300">PENDING</strong> trade from the
                Opportunity Screener / Chart Inspector (auto-reconciled on startup &amp; EOD
                candles), or click <strong className="text-cyan-300">+ Add Trade Entry</strong> to
                log an existing open or closed trade directly.
              </p>
            </div>
          ) : (
            <div className="mt-3 overflow-x-auto">
              <table className="w-full border-collapse text-left text-xs">
                <thead className="sticky top-0 bg-[#0B0F17]">
                  <tr className="border-b border-[#1F2937] text-[11px] uppercase text-slate-400">
                    <th scope="col" className="w-8 py-2.5 px-2">
                      <input
                        type="checkbox"
                        aria-label="Select all visible trades"
                        checked={allVisibleChecked}
                        onChange={toggleSelectAllVisible}
                      />
                    </th>
                    <th scope="col" className="py-2.5 px-2">Symbol</th>
                    <th scope="col" className="py-2.5 px-2">Dir / Status</th>
                    <th scope="col" className="py-2.5 px-2">Entry / SL</th>
                    <th scope="col" className="py-2.5 px-2">Lot 2 Trail</th>
                    <th scope="col" className="py-2.5 px-2">Net / MTM P&amp;L</th>
                    <th scope="col" className="py-2.5 px-2">Realized R</th>
                    <th scope="col" className="py-2.5 px-2">Behavior</th>
                    <th scope="col" className="py-2.5 px-2 text-right">Action</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-[#1F2937]/70">
                  {filteredTrades.map((tr) => {
                    const isOpen = tr.status === "OPEN" || tr.status === "PARTIAL";
                    const isBreakevenTrailed =
                      (tr.lot1_exit_price !== null ||
                        tr.lot1_status === "MILESTONE_HIT" ||
                        tr.lot1_status === "CLOSED") &&
                      tr.entry_price !== null &&
                      tr.current_sl !== null &&
                      (tr.direction === "LONG"
                        ? tr.current_sl >= tr.entry_price
                        : tr.current_sl <= tr.entry_price);
                    const pnlVal = isOpen ? (tr.mtm_unrealized_pnl ?? null) : tr.net_pnl;
                    return (
                      <tr
                        key={tr.id}
                        onClick={() => setSelectedTradeId(tr.id)}
                        className={`cursor-pointer ${
                          selectedTrade?.id === tr.id ? "bg-[#06B6D4]/12" : "hover:bg-slate-800/40"
                        }`}
                      >
                        <td
                          className="py-2.5 px-2"
                          onClick={(e) => e.stopPropagation()}
                        >
                          <input
                            type="checkbox"
                            aria-label={`Select trade ${tr.id}`}
                            checked={checkedIds.includes(tr.id)}
                            onChange={() => toggleRowChecked(tr.id)}
                          />
                        </td>
                        <td className="py-2.5 px-2 font-semibold text-slate-100">
                          <div>{tr.symbol}</div>
                          <div className="text-[10px] font-normal text-slate-400">
                            {tr.segment} • #{tr.id}
                          </div>
                        </td>
                        <td className="py-2.5 px-2">
                          <span className="font-bold text-slate-200">{tr.direction}</span>
                          <div className="text-[10px] text-slate-400">{tr.status}</div>
                        </td>
                        <td className="tabular-mono py-2.5 px-2 text-slate-200">
                          <div>{formatNum(tr.entry_price)}</div>
                          <div className="text-[10px] text-slate-400">
                            SL {formatNum(tr.current_sl ?? tr.initial_sl)}
                          </div>
                        </td>
                        <td className="py-2.5 px-2">
                          {isBreakevenTrailed ? (
                            <span className="rounded bg-[#06B6D4]/20 px-1.5 py-0.5 text-[10px] font-semibold text-[#06B6D4]">
                              Breakeven-Trailed
                            </span>
                          ) : (
                            <span className="text-[11px] text-slate-400">Initial Stop</span>
                          )}
                          {tr.last_simulated_bar_utc && (
                            <div className="tabular-mono text-[9px] text-slate-500">
                              {formatIstDateTime(tr.last_simulated_bar_utc)}
                            </div>
                          )}
                        </td>
                        <td
                          className={`tabular-mono py-2.5 px-2 font-semibold ${
                            (pnlVal ?? 0) >= 0 ? "text-[#10B981]" : "text-[#EF4444]"
                          }`}
                        >
                          <div>{pnlVal !== null ? formatInr(pnlVal) : "—"}</div>
                          {isOpen && tr.mtm_price !== null && tr.mtm_price !== undefined && (
                            <div className="text-[9px] font-normal text-cyan-300">
                              MTM @ {formatNum(tr.mtm_price)}
                            </div>
                          )}
                        </td>
                        <td className="tabular-mono py-2.5 px-2 text-slate-100">
                          {tr.realized_r !== null ? `${formatNum(tr.realized_r)}R` : "—"}
                        </td>
                        <td className="py-2.5 px-2">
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
                        <td
                          className="py-2.5 px-2 text-right"
                          onClick={(e) => e.stopPropagation()}
                        >
                          <button
                            type="button"
                            data-testid={`delete-trade-btn-${tr.id}`}
                            aria-label={`Delete trade ${tr.id}`}
                            title={`Delete ${tr.symbol} #${tr.id}`}
                            onClick={() => {
                              setDeleteError(null);
                              setPendingDeleteIds([tr.id]);
                            }}
                            className="rounded p-1 text-slate-400 transition hover:bg-rose-500/15 hover:text-rose-300"
                          >
                            <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                          </button>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
        </section>

        {/* Right 4 cols: Selected Trade Actions + Guided CAPA Unlock Form */}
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

      {/* Manual Trade Entry Modal (V2.9.4 A1) */}
      {showManualModal && (
        <div
          role="dialog"
          aria-modal="true"
          aria-labelledby="manual-trade-modal-title"
          data-testid="manual-trade-modal"
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 p-4 backdrop-blur-[1px]"
        >
          <form
            onSubmit={handleSubmitManualTrade}
            className="w-full max-w-lg rounded-xl border border-cyan-500/40 bg-[#111827] p-5 shadow-2xl"
          >
            <div className="flex items-center justify-between border-b border-[#1F2937] pb-3">
              <div>
                <h2 id="manual-trade-modal-title" className="text-sm font-semibold text-white">
                  Add Manual Trade Entry
                </h2>
                <p className="text-[11px] text-slate-400">
                  Log an already-filled live/manual open position or a completed historical trade.
                </p>
              </div>
              <div className="inline-flex rounded-lg border border-[#1F2937] bg-[#0B0F17] p-0.5 text-[11px]">
                <button
                  type="button"
                  data-testid="manual-mode-OPEN"
                  onClick={() => setManualMode("OPEN")}
                  className={`rounded px-2.5 py-1 font-semibold ${
                    manualMode === "OPEN" ? "bg-cyan-500 text-slate-950" : "text-slate-400"
                  }`}
                >
                  Open Position
                </button>
                <button
                  type="button"
                  data-testid="manual-mode-CLOSED"
                  onClick={() => setManualMode("CLOSED")}
                  className={`rounded px-2.5 py-1 font-semibold ${
                    manualMode === "CLOSED" ? "bg-cyan-500 text-slate-950" : "text-slate-400"
                  }`}
                >
                  Closed Historical Trade
                </button>
              </div>
            </div>

            <div className="mt-3 grid grid-cols-2 gap-2.5 text-xs sm:grid-cols-3">
              <div>
                <label htmlFor="manual-symbol" className="block text-[11px] text-slate-400">
                  Symbol
                </label>
                <input
                  id="manual-symbol"
                  type="text"
                  placeholder="RELIANCE"
                  value={manualSymbol}
                  onChange={(e) => setManualSymbol(e.target.value.toUpperCase())}
                  className="mt-1 w-full rounded border border-[#1F2937] bg-[#0B0F17] px-2.5 py-1.5 text-slate-100"
                />
              </div>
              <div>
                <label htmlFor="manual-segment" className="block text-[11px] text-slate-400">
                  Segment
                </label>
                <select
                  id="manual-segment"
                  value={manualSegment}
                  onChange={(e) => setManualSegment(e.target.value as Segment)}
                  className="mt-1 w-full rounded border border-[#1F2937] bg-[#0B0F17] px-2.5 py-1.5 text-slate-100"
                >
                  <option value="CASH">CASH</option>
                  <option value="FNO">FNO</option>
                </select>
              </div>
              <div>
                <label htmlFor="manual-direction" className="block text-[11px] text-slate-400">
                  Direction
                </label>
                <select
                  id="manual-direction"
                  value={manualDirection}
                  onChange={(e) => setManualDirection(e.target.value as Direction)}
                  className="mt-1 w-full rounded border border-[#1F2937] bg-[#0B0F17] px-2.5 py-1.5 text-slate-100"
                >
                  <option value="LONG">LONG</option>
                  <option value="SHORT">SHORT</option>
                </select>
              </div>

              <div>
                <label htmlFor="manual-strategy" className="block text-[11px] text-slate-400">
                  Strategy
                </label>
                <select
                  id="manual-strategy"
                  value={manualStrategy}
                  onChange={(e) => setManualStrategy(e.target.value)}
                  className="mt-1 w-full rounded border border-[#1F2937] bg-[#0B0F17] px-2.5 py-1.5 text-slate-100"
                >
                  <option value="sahil_5param">MASTER 5-Param MTF</option>
                  <option value="master_mtf_custom">MASTER MTF Custom</option>
                  <option value="gfs_standard">GFS Standard</option>
                  <option value="gfs_advance">GFS Advance</option>
                </select>
              </div>
              <div>
                <label htmlFor="manual-style" className="block text-[11px] text-slate-400">
                  Style Profile
                </label>
                <select
                  id="manual-style"
                  value={manualStyle}
                  onChange={(e) => setManualStyle(e.target.value as StyleProfile)}
                  className="mt-1 w-full rounded border border-[#1F2937] bg-[#0B0F17] px-2.5 py-1.5 text-slate-100"
                >
                  <option value="positional">positional</option>
                  <option value="swing_core">swing_core</option>
                  <option value="trend_invest">trend_invest</option>
                  <option value="day_trading">day_trading</option>
                </select>
              </div>
              <div>
                <label htmlFor="manual-qty" className="block text-[11px] text-slate-400">
                  Quantity {manualSegment === "FNO" ? `(Lot ${manualLotSize})` : "(shares)"}
                </label>
                <input
                  id="manual-qty"
                  type="number"
                  min={manualSegment === "FNO" ? manualLotSize : 1}
                  step={manualSegment === "FNO" ? manualLotSize : 1}
                  value={manualQtyStr}
                  onChange={(e) => setManualQtyStr(e.target.value)}
                  className="tabular-mono mt-1 w-full rounded border border-[#1F2937] bg-[#0B0F17] px-2.5 py-1.5 text-slate-100"
                />
              </div>

              <div>
                <label htmlFor="manual-entry" className="block text-[11px] text-slate-400">
                  Entry Price
                </label>
                <input
                  id="manual-entry"
                  type="number"
                  step="0.05"
                  min="0.05"
                  value={manualEntryStr}
                  onChange={(e) => setManualEntryStr(e.target.value)}
                  className="tabular-mono mt-1 w-full rounded border border-[#1F2937] bg-[#0B0F17] px-2.5 py-1.5 text-slate-100"
                />
              </div>
              <div>
                <label htmlFor="manual-sl" className="block text-[11px] text-slate-400">
                  Initial SL
                </label>
                <input
                  id="manual-sl"
                  type="number"
                  step="0.05"
                  min="0.05"
                  value={manualSlStr}
                  onChange={(e) => setManualSlStr(e.target.value)}
                  className="tabular-mono mt-1 w-full rounded border border-[#1F2937] bg-[#0B0F17] px-2.5 py-1.5 text-slate-100"
                />
              </div>
              <div>
                <label htmlFor="manual-target" className="block text-[11px] text-slate-400">
                  Lot-1 Target (opt)
                </label>
                <input
                  id="manual-target"
                  type="number"
                  step="0.05"
                  min="0.05"
                  placeholder="Optional"
                  value={manualTargetStr}
                  onChange={(e) => setManualTargetStr(e.target.value)}
                  className="tabular-mono mt-1 w-full rounded border border-[#1F2937] bg-[#0B0F17] px-2.5 py-1.5 text-slate-100"
                />
              </div>

              <div className="col-span-2 sm:col-span-3">
                <label htmlFor="manual-entry-at" className="block text-[11px] text-slate-400">
                  Entry Date / Time
                </label>
                <input
                  id="manual-entry-at"
                  type="datetime-local"
                  value={manualEntryAt}
                  onChange={(e) => setManualEntryAt(e.target.value)}
                  className="tabular-mono mt-1 w-full rounded border border-[#1F2937] bg-[#0B0F17] px-2.5 py-1.5 text-slate-100"
                />
              </div>

              {manualMode === "CLOSED" && (
                <>
                  <div>
                    <label htmlFor="manual-exit" className="block text-[11px] text-slate-400">
                      Exit Price
                    </label>
                    <input
                      id="manual-exit"
                      type="number"
                      step="0.05"
                      min="0.05"
                      value={manualExitStr}
                      onChange={(e) => setManualExitStr(e.target.value)}
                      className="tabular-mono mt-1 w-full rounded border border-[#1F2937] bg-[#0B0F17] px-2.5 py-1.5 text-slate-100"
                    />
                  </div>
                  <div className="col-span-1 sm:col-span-2">
                    <label htmlFor="manual-exit-at" className="block text-[11px] text-slate-400">
                      Exit Date / Time
                    </label>
                    <input
                      id="manual-exit-at"
                      type="datetime-local"
                      value={manualExitAt}
                      onChange={(e) => setManualExitAt(e.target.value)}
                      className="tabular-mono mt-1 w-full rounded border border-[#1F2937] bg-[#0B0F17] px-2.5 py-1.5 text-slate-100"
                    />
                  </div>
                  <label className="col-span-2 flex items-center gap-2 text-[11px] text-slate-300 sm:col-span-3">
                    <input
                      type="checkbox"
                      checked={manualGapEvent}
                      onChange={(e) => setManualGapEvent(e.target.checked)}
                    />
                    Documented Gap Event (waives -1 SL discipline penalty)
                  </label>
                  <label className="col-span-2 flex items-center gap-2 text-[11px] text-slate-300 sm:col-span-3">
                    <input
                      type="checkbox"
                      checked={manualUpdateRisk}
                      onChange={(e) => setManualUpdateRisk(e.target.checked)}
                    />
                    Update circuit-breaker Risk State &amp; loss streak
                  </label>
                </>
              )}

              <div className="col-span-2 sm:col-span-3">
                <label htmlFor="manual-notes" className="block text-[11px] text-slate-400">
                  Journal / CAPA Notes
                </label>
                <textarea
                  id="manual-notes"
                  rows={2}
                  value={manualNotes}
                  onChange={(e) => setManualNotes(e.target.value)}
                  placeholder="Optional trade thesis, broker fill note, or CAPA context…"
                  className="mt-1 w-full rounded border border-[#1F2937] bg-[#0B0F17] p-2 text-slate-100"
                />
              </div>
            </div>

            {manualError && (
              <div
                role="alert"
                data-testid="manual-trade-error"
                className="mt-3 rounded border border-rose-500/50 bg-rose-950/50 px-3 py-2 text-xs text-rose-200"
              >
                {manualError}
              </div>
            )}

            <div className="mt-4 flex justify-end gap-2">
              <button
                type="button"
                data-testid="cancel-manual-trade-btn"
                disabled={isSavingManual}
                onClick={() => {
                  setShowManualModal(false);
                  setManualError(null);
                }}
                className="rounded-lg border border-[#2A3142] bg-[#0B0F17] px-3 py-1.5 text-xs font-semibold text-slate-200 hover:border-slate-500"
              >
                Cancel
              </button>
              <button
                type="submit"
                data-testid="submit-manual-trade-btn"
                disabled={isSavingManual}
                className="rounded-lg bg-[#10B981] px-3.5 py-1.5 text-xs font-bold text-slate-950 hover:bg-emerald-400 disabled:opacity-60"
              >
                {isSavingManual
                  ? "Saving…"
                  : manualMode === "OPEN"
                    ? "Save Open Position"
                    : "Save Closed Trade"}
              </button>
            </div>
          </form>
        </div>
      )}

      {/* Delete Trade Confirmation Modal */}
      {pendingDeleteIds && pendingDeleteIds.length > 0 && (
        <div
          role="dialog"
          aria-modal="true"
          aria-labelledby="delete-modal-title"
          data-testid="delete-trade-modal"
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 p-4 backdrop-blur-[1px]"
        >
          <div className="w-full max-w-md rounded-xl border border-rose-500/40 bg-[#111827] p-5 shadow-2xl">
            <h2 id="delete-modal-title" className="text-sm font-semibold text-white">
              Confirm Paper Trade Deletion
            </h2>
            <p className="mt-1 text-xs text-slate-400">
              This permanently removes {modalTrades.length} row(s) from SQLite `paper_trades`.
            </p>
            <div className="mt-3 max-h-40 space-y-1.5 overflow-y-auto rounded-lg border border-[#1F2937] bg-[#0B0F17] p-2.5 text-xs tabular-mono">
              {modalTrades.map((mt) => (
                <div key={mt.id} className="flex items-center justify-between gap-2 text-slate-200">
                  <span>
                    <strong className="font-sans">{mt.symbol}</strong> #{mt.id} · {mt.direction} ·{" "}
                    <span className="text-amber-300">{mt.status}</span>
                  </span>
                  <span className="text-slate-400">
                    {formatNum(mt.entry_price)} × {mt.total_qty}
                  </span>
                </div>
              ))}
            </div>
            {modalTrades.some((mt) => mt.status === "CLOSED") && (
              <label className="mt-3 flex items-center gap-2 text-xs text-slate-300">
                <input
                  type="checkbox"
                  checked={recalcRiskOnDelete}
                  onChange={(e) => setRecalcRiskOnDelete(e.target.checked)}
                />
                Recalculate risk state / loss streak from remaining closed trades
              </label>
            )}
            {deleteError && (
              <div
                role="alert"
                data-testid="delete-modal-error"
                className="mt-3 rounded-lg border border-rose-500/50 bg-rose-950/60 px-3 py-2 text-xs text-rose-200"
              >
                {deleteError}
              </div>
            )}
            <div className="mt-4 flex justify-end gap-2">
              <button
                type="button"
                data-testid="cancel-delete-trade-btn"
                disabled={isDeleting}
                onClick={() => {
                  setPendingDeleteIds(null);
                  setRecalcRiskOnDelete(false);
                  setDeleteError(null);
                }}
                className="rounded-lg border border-[#2A3142] bg-[#0B0F17] px-3 py-1.5 text-xs font-semibold text-slate-200 hover:border-slate-500"
              >
                Cancel
              </button>
              <button
                type="button"
                data-testid="confirm-delete-trade-btn"
                disabled={isDeleting}
                onClick={() => void handleConfirmDelete()}
                className="rounded-lg bg-rose-600 px-3 py-1.5 text-xs font-bold text-white hover:bg-rose-500 disabled:opacity-60"
              >
                {isDeleting ? "Deleting…" : "Confirm Delete"}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
