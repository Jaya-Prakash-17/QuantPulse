import { useEffect, useMemo, useState } from "react";
import { AlertTriangle, Calculator, Check, Copy, X } from "lucide-react";

import type { QuantPulseApiClient } from "../api/client";
import { formatInr } from "../constants/styles";
import type {
  Direction,
  PositionSizePreviewResponse,
  RiskCapitalMode,
  Segment,
  StyleProfile,
} from "../types/api";
import { computeInstantRiskSize } from "../utils/riskCalc";

export interface QuickCalcInitialDraft {
  symbol?: string;
  segment?: Segment;
  direction?: Direction;
  entryPrice?: number | null;
  stopLoss?: number | null;
  lotSize?: number | null;
  entryTimeIst?: string | null;
}

interface QuickRiskCalculatorModalProps {
  open: boolean;
  api: QuantPulseApiClient;
  styleProfile: StyleProfile;
  draft: QuickCalcInitialDraft | null;
  onClose: () => void;
}

export function QuickRiskCalculatorModal({
  open,
  api,
  styleProfile,
  draft,
  onClose,
}: QuickRiskCalculatorModalProps) {
  const [symbol, setSymbol] = useState<string>("RELIANCE");
  const [segment, setSegment] = useState<Segment>("FNO");
  const [direction, setDirection] = useState<Direction>("LONG");
  const [entryStr, setEntryStr] = useState<string>("1350");
  const [slStr, setSlStr] = useState<string>("1310");
  const [lotSizeStr, setLotSizeStr] = useState<string>("250");
  const [capitalStr, setCapitalStr] = useState<string>("1000000");
  const [riskMode, setRiskMode] = useState<RiskCapitalMode>("DEDICATED_RISK");
  const [lot1Rr, setLot1Rr] = useState<number>(2.0);
  const [entryTimeIst, setEntryTimeIst] = useState<string>("");
  const [backendPreview, setBackendPreview] = useState<PositionSizePreviewResponse | null>(null);
  const [copied, setCopied] = useState<boolean>(false);

  // Sync draft when modal opens or active symbol changes
  useEffect(() => {
    if (!open || !draft) return;
    if (draft.symbol) setSymbol(draft.symbol.toUpperCase());
    if (draft.segment) setSegment(draft.segment);
    if (draft.direction) setDirection(draft.direction);
    if (draft.entryPrice && draft.entryPrice > 0) setEntryStr(draft.entryPrice.toFixed(2));
    if (draft.stopLoss && draft.stopLoss > 0) setSlStr(draft.stopLoss.toFixed(2));
    if (draft.lotSize && draft.lotSize > 0) setLotSizeStr(String(draft.lotSize));
    setEntryTimeIst(draft.entryTimeIst ?? "");
  }, [open, draft]);

  const parsedEntry = Number.parseFloat(entryStr);
  const parsedSl = Number.parseFloat(slStr);
  const parsedLot = Math.max(1, Number.parseInt(lotSizeStr, 10) || 1);
  const parsedCapital = Math.max(0, Number.parseFloat(capitalStr) || 0);

  // AUDIT20-01: Fetch official NSE lot size strictly when symbol/segment/open changes
  useEffect(() => {
    if (!open) return;
    const cleanSym = symbol.trim().toUpperCase();
    if (!cleanSym) return;
    let cancelled = false;
    const timer = window.setTimeout(() => {
      api
        .fetchFnoLotSize(cleanSym, segment)
        .then((lotRes) => {
          if (!cancelled && segment === "FNO" && lotRes.lot_size > 1) {
            setLotSizeStr(String(lotRes.lot_size));
          }
        })
        .catch(() => {
          // Keep local value
        });
    }, 300);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [open, api, symbol, segment]);

  // Debounced backend verification for SPAN+ELM margin & 13-tier sizing
  useEffect(() => {
    if (!open) return;
    const cleanSym = symbol.trim().toUpperCase();
    if (!cleanSym || !Number.isFinite(parsedEntry) || !Number.isFinite(parsedSl) || parsedEntry === parsedSl) {
      return;
    }
    let cancelled = false;
    const timer = window.setTimeout(() => {
      api
        .previewPositionSize({
          strategy_key: "master_mtf_custom",
          style_profile: styleProfile,
          segment,
          symbol: cleanSym,
          direction,
          entry_price: parsedEntry,
          stop_loss: parsedSl,
          lot_size: segment === "FNO" ? parsedLot : 1,
          total_capital: Math.max(10_000, parsedCapital),
          risk_capital_mode: riskMode,
        })
        .then((res) => {
          if (!cancelled) setBackendPreview(res);
        })
        .catch(() => {
          if (!cancelled) setBackendPreview(null);
        });
    }, 300);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [open, api, symbol, segment, styleProfile, direction, parsedEntry, parsedSl, parsedLot, parsedCapital, riskMode]);

  useEffect(() => {
    if (!open) return;
    const onEsc = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onEsc);
    return () => window.removeEventListener("keydown", onEsc);
  }, [open, onClose]);

  const instant = useMemo(
    () =>
      computeInstantRiskSize({
        symbol,
        segment,
        direction,
        entryPrice: parsedEntry,
        stopLoss: parsedSl,
        lotSize: segment === "FNO" ? parsedLot : 1,
        totalCapital: parsedCapital,
        riskCapitalMode: riskMode,
        lot1Rr,
        marginPct: backendPreview?.margin_pct ?? (segment === "FNO" ? 20 : 100),
        tierOas: backendPreview?.tier_oas,
        tierQuitAt: backendPreview?.tier_quit_at,
        sizeMultiplier: backendPreview?.size_multiplier ?? 1.0,
        entryTimeIst,
      }),
    [
      symbol,
      segment,
      direction,
      parsedEntry,
      parsedSl,
      parsedLot,
      parsedCapital,
      riskMode,
      lot1Rr,
      backendPreview,
      entryTimeIst,
    ],
  );

  if (!open) return null;

  async function handleCopy() {
    try {
      await navigator.clipboard.writeText(instant.orderSummary);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1800);
    } catch {
      setCopied(false);
    }
  }

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 p-4 backdrop-blur-[2px]"
      role="dialog"
      aria-modal="true"
      aria-label="Quick Risk & Position Size Calculator"
      data-testid="quick-risk-calc-modal"
      onClick={onClose}
    >
      <div
        className="w-full max-w-xl rounded-xl border border-cyan-500/40 bg-[#0E131D] p-4 shadow-2xl"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-center justify-between border-b border-[#1E2430] pb-2.5">
          <div className="flex items-center gap-2">
            <Calculator className="h-4 w-4 text-cyan-400" aria-hidden="true" />
            <h2 className="text-sm font-bold text-white">Quick Trade Size &amp; Risk Calculator</h2>
            <span className="rounded bg-cyan-500/15 px-1.5 py-0.5 text-[10px] font-semibold text-cyan-300">
              0 ms live
            </span>
          </div>
          <button
            type="button"
            aria-label="Close calculator"
            onClick={onClose}
            className="rounded p-1 text-slate-400 hover:bg-[#1E2430] hover:text-white"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        {/* Smart Preset Chips */}
        <div className="mt-3 flex flex-wrap items-center gap-1.5 text-[10px]">
          {(["CONSERVATIVE", "DEDICATED_RISK"] as const).map((m) => (
            <button
              key={m}
              type="button"
              data-testid={`calc-mode-${m}`}
              onClick={() => setRiskMode(m)}
              className={`rounded border px-2 py-0.5 font-semibold transition ${
                riskMode === m
                  ? "border-cyan-400/60 bg-cyan-500/20 text-cyan-200"
                  : "border-[#2A3142] bg-[#0B0F17] text-slate-400 hover:text-white"
              }`}
            >
              {m === "DEDICATED_RISK" ? "DEDICATED RISK" : "CONSERVATIVE OAS"}
            </button>
          ))}
          <span className="mx-1 text-slate-600">|</span>
          {[1.5, 2.0].map((rr) => (
            <button
              key={rr}
              type="button"
              onClick={() => setLot1Rr(rr)}
              className={`tabular-mono rounded border px-2 py-0.5 font-semibold transition ${
                lot1Rr === rr
                  ? "border-emerald-400/60 bg-emerald-500/20 text-emerald-200"
                  : "border-[#2A3142] bg-[#0B0F17] text-slate-400 hover:text-white"
              }`}
            >
              T1 {rr.toFixed(1)}R
            </button>
          ))}
          <span className="mx-1 text-slate-600">|</span>
          {[500_000, 1_000_000, 2_500_000].map((cap) => (
            <button
              key={cap}
              type="button"
              onClick={() => setCapitalStr(String(cap))}
              className={`tabular-mono rounded border px-2 py-0.5 transition ${
                parsedCapital === cap
                  ? "border-amber-400/60 bg-amber-500/20 text-amber-200"
                  : "border-[#2A3142] bg-[#0B0F17] text-slate-400 hover:text-white"
              }`}
            >
              ₹{cap / 100_000}L
            </button>
          ))}
        </div>

        {/* Inputs */}
        <div className="mt-3 grid grid-cols-3 gap-2 text-xs">
          <label className="space-y-0.5">
            <span className="text-[10px] text-slate-400">Symbol</span>
            <input
              data-testid="calc-symbol"
              value={symbol}
              onChange={(e) => setSymbol(e.target.value.toUpperCase())}
              className="w-full rounded border border-[#2A3142] bg-[#0B0F17] px-2 py-1 font-semibold text-white"
            />
          </label>
          <label className="space-y-0.5">
            <span className="text-[10px] text-slate-400">Segment</span>
            <select
              data-testid="calc-segment"
              value={segment}
              onChange={(e) => setSegment(e.target.value as Segment)}
              className="w-full rounded border border-[#2A3142] bg-[#0B0F17] px-2 py-1 text-white"
            >
              <option value="FNO">F&amp;O Margin</option>
              <option value="CASH">Cash CNC</option>
            </select>
          </label>
          <label className="space-y-0.5">
            <span className="text-[10px] text-slate-400">Direction</span>
            <select
              data-testid="calc-direction"
              value={direction}
              onChange={(e) => setDirection(e.target.value as Direction)}
              className="w-full rounded border border-[#2A3142] bg-[#0B0F17] px-2 py-1 text-white"
            >
              <option value="LONG">LONG</option>
              <option value="SHORT">SHORT</option>
            </select>
          </label>
          <label className="space-y-0.5">
            <span className="text-[10px] text-slate-400">Entry (₹)</span>
            <input
              type="number"
              step="0.05"
              data-testid="calc-entry"
              value={entryStr}
              onChange={(e) => setEntryStr(e.target.value)}
              className="tabular-mono w-full rounded border border-[#2A3142] bg-[#0B0F17] px-2 py-1 text-white"
            />
          </label>
          <label className="space-y-0.5">
            <span className="text-[10px] text-slate-400">Stop-Loss (₹)</span>
            <input
              type="number"
              step="0.05"
              data-testid="calc-sl"
              value={slStr}
              onChange={(e) => setSlStr(e.target.value)}
              className="tabular-mono w-full rounded border border-[#2A3142] bg-[#0B0F17] px-2 py-1 text-white"
            />
          </label>
          <label className="space-y-0.5">
            <span className="text-[10px] text-slate-400">
              {segment === "FNO" ? "Lot Size" : "Capital (₹)"}
            </span>
            {segment === "FNO" ? (
              <input
                type="number"
                min="1"
                data-testid="calc-lot"
                value={lotSizeStr}
                onChange={(e) => setLotSizeStr(e.target.value)}
                className="tabular-mono w-full rounded border border-[#2A3142] bg-[#0B0F17] px-2 py-1 text-white"
              />
            ) : (
              <input
                type="number"
                step="50000"
                data-testid="calc-capital"
                value={capitalStr}
                onChange={(e) => setCapitalStr(e.target.value)}
                className="tabular-mono w-full rounded border border-[#2A3142] bg-[#0B0F17] px-2 py-1 text-white"
              />
            )}
          </label>
        </div>

        {/* Live Instant Metrics */}
        <div className="mt-3 grid grid-cols-3 gap-2 rounded-lg border border-[#1E2430] bg-[#0B0F17] p-3 text-xs tabular-mono">
          <div>
            <div className="font-sans text-[10px] text-slate-400">1R Budget</div>
            <div className="font-bold text-cyan-300" data-testid="calc-one-r">
              {formatInr(instant.effectiveR, 0)}
            </div>
          </div>
          <div>
            <div className="font-sans text-[10px] text-slate-400">Risk / Share &amp; SL%</div>
            <div className="font-bold text-white">
              ₹{instant.riskPerShare.toFixed(2)} ({instant.slPct.toFixed(2)}%)
            </div>
          </div>
          <div>
            <div className="font-sans text-[10px] text-slate-400">Lot 1 Target ({lot1Rr}R)</div>
            <div className="font-bold text-emerald-300">
              {instant.valid ? `₹${instant.lot1Target.toFixed(2)}` : "—"}
            </div>
          </div>
          <div>
            <div className="font-sans text-[10px] text-slate-400">Qty (L1 / L2)</div>
            <div className="font-bold text-white" data-testid="calc-qty">
              {instant.totalQty} ({instant.lot1Qty}/{instant.lot2Qty})
            </div>
          </div>
          <div>
            <div className="font-sans text-[10px] text-slate-400">
              Margin ({instant.marginPct.toFixed(1)}%)
            </div>
            <div className="font-bold text-amber-200">{formatInr(instant.marginRequired, 0)}</div>
          </div>
          <div>
            <div className="font-sans text-[10px] text-slate-400">Apr 2026 Charges / BE</div>
            <div className="font-bold text-slate-200">
              ₹{instant.estChargesRoundTrip.toFixed(0)} • ₹{instant.breakevenPrice.toFixed(2)}
            </div>
          </div>
        </div>

        {/* Guardrails */}
        {instant.warnings.length > 0 && (
          <div className="mt-2.5 space-y-1">
            {instant.warnings.map((w, idx) => (
              <div
                key={idx}
                className={`flex items-center gap-1.5 rounded border px-2.5 py-1 text-[11px] ${
                  w.level === "error"
                    ? "border-rose-500/40 bg-rose-950/35 text-rose-200"
                    : "border-amber-500/40 bg-amber-950/30 text-amber-200"
                }`}
              >
                <AlertTriangle className="h-3.5 w-3.5 shrink-0" />
                <span>{w.text}</span>
              </div>
            ))}
          </div>
        )}

        {/* Order Summary + Copy */}
        <div className="mt-3 flex items-center justify-between gap-2 rounded-lg border border-[#2A3142] bg-[#0B0F17] px-2.5 py-2">
          <code className="truncate text-[10px] text-slate-300" data-testid="calc-summary">
            {instant.orderSummary || "Enter valid Entry & SL prices"}
          </code>
          <button
            type="button"
            disabled={!instant.orderSummary}
            onClick={() => void handleCopy()}
            data-testid="calc-copy-btn"
            className="inline-flex shrink-0 items-center gap-1 rounded bg-cyan-500 px-2.5 py-1 text-[11px] font-bold text-slate-950 hover:bg-cyan-400 disabled:opacity-40"
          >
            {copied ? <Check className="h-3 w-3" /> : <Copy className="h-3 w-3" />}
            {copied ? "Copied" : "Copy Ticket"}
          </button>
        </div>
      </div>
    </div>
  );
}
