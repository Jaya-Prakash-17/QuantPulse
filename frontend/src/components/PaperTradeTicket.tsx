import { useEffect, useMemo, useState } from "react";
import type { FormEvent, RefObject } from "react";
import { Lock, ShieldCheck } from "lucide-react";

import type { QuantPulseApiClient } from "../api/client";
import { ApiError } from "../api/client";
import { formatInr } from "../constants/styles";
import { computeInstantRiskSize } from "../utils/riskCalc";
import type {
  CircuitState,
  Direction,
  FnoLotSizeResponse,
  OrderType,
  PaperTradeUpdateResponse,
  PositionSizePreviewResponse,
  RiskCapitalMode,
  Segment,
  StyleProfile,
} from "../types/api";

interface PaperTradeTicketProps {
  api: QuantPulseApiClient;
  symbol: string;
  segment: Segment;
  strategyKey?: string;
  styleProfile: StyleProfile;
  direction: Direction;
  entryPrice: number | null;
  stopLoss: number | null;
  lot1Target: number | null;
  lotSize?: number | null;
  nextLotSize?: number | null;
  barState: string;
  isFeedStale: boolean;
  circuitState: CircuitState | null;
  runnerTrailMode?: "atr_pivot" | "daily_swing_low";
  slMode?: "atr" | "swing_low" | "daily_swing_low";
  rsiDivDaily?: string;
  rsiDivHourly?: string;
  divergencePriority?: number;
  drawerRef?: RefObject<HTMLDivElement | null>;
  onDirectionChange?: (dir: Direction) => void;
  onTradeStaged?: (receipt: PaperTradeUpdateResponse) => void;
}

export function PaperTradeTicket({
  api,
  symbol,
  segment,
  strategyKey = "sahil_5param",
  styleProfile,
  direction,
  entryPrice,
  stopLoss,
  lot1Target,
  lotSize,
  nextLotSize,
  barState,
  isFeedStale,
  circuitState,
  runnerTrailMode = "atr_pivot",
  slMode = "atr",
  rsiDivDaily = "NONE",
  rsiDivHourly = "NONE",
  divergencePriority = 0,
  drawerRef,
  onDirectionChange,
  onTradeStaged,
}: PaperTradeTicketProps) {
  const [ticketSegment, setTicketSegment] = useState<Segment>(segment);
  const [riskCapitalMode, setRiskCapitalMode] = useState<RiskCapitalMode>("CONSERVATIVE");
  const [orderType, setOrderType] = useState<OrderType>(
    direction === "SHORT" ? "SELL_STOP" : "BUY_STOP",
  );
  const [triggerPriceStr, setTriggerPriceStr] = useState<string>(
    entryPrice ? entryPrice.toFixed(2) : "100.00",
  );
  const [stopLossStr, setStopLossStr] = useState<string>(
    stopLoss ? stopLoss.toFixed(2) : "95.00",
  );
  const [targetStr, setTargetStr] = useState<string>(
    lot1Target ? lot1Target.toFixed(2) : "",
  );
  const [lotSizeStr, setLotSizeStr] = useState<string>(
    segment === "FNO" && lotSize && lotSize > 0 ? String(lotSize) : "1",
  );
  const [lotMeta, setLotMeta] = useState<FnoLotSizeResponse | null>(null);
  const [capitalStr, setCapitalStr] = useState<string>("1000000");

  const [sizePreview, setSizePreview] = useState<PositionSizePreviewResponse | null>(null);
  const [previewError, setPreviewError] = useState<string | null>(null);
  const [isSizing, setIsSizing] = useState(false);

  const [isSubmitting, setIsSubmitting] = useState(false);
  const [submitError, setSubmitError] = useState<string | null>(null);
  const [receipt, setReceipt] = useState<PaperTradeUpdateResponse | null>(null);

  useEffect(() => {
    setTicketSegment(segment);
  }, [segment]);

  // Sync ticket defaults when user selects a different screener row
  useEffect(() => {
    setOrderType(direction === "SHORT" ? "SELL_STOP" : "BUY_STOP");
    if (entryPrice && entryPrice > 0) {
      setTriggerPriceStr(entryPrice.toFixed(2));
    }
    if (stopLoss && stopLoss > 0) {
      setStopLossStr(stopLoss.toFixed(2));
    }
    setTargetStr(lot1Target && lot1Target > 0 ? lot1Target.toFixed(2) : "");
    setReceipt(null);
    setSubmitError(null);
  }, [symbol, direction, entryPrice, stopLoss, lot1Target]);

  // Sync official NSE F&O lot size when symbol or segment changes (BUG-13: always clear stale meta)
  useEffect(() => {
    setLotMeta(null);
    if (ticketSegment !== "FNO" || !symbol) {
      setLotSizeStr("1");
      return;
    }
    setLotSizeStr(lotSize && lotSize > 0 ? String(lotSize) : "1");
    let cancelled = false;
    api
      .fetchFnoLotSize(symbol, "FNO")
      .then((info) => {
        if (!cancelled) {
          setLotMeta(info);
          if (info.lot_size > 0) {
            setLotSizeStr(String(info.lot_size));
          }
        }
      })
      .catch(() => {
        // Keep cleared lotMeta so prior symbol metadata is never shown on error.
      });
    return () => {
      cancelled = true;
    };
  }, [api, symbol, ticketSegment, lotSize]);

  const parsedEntry = Number.parseFloat(triggerPriceStr);
  const parsedSl = Number.parseFloat(stopLossStr);
  const parsedTarget = Number.parseFloat(targetStr);
  const parsedLotSize = Math.max(1, Number.parseInt(lotSizeStr, 10) || 1);
  const parsedCapital = Number.parseFloat(capitalStr);

  const instantRisk = useMemo(
    () =>
      computeInstantRiskSize({
        symbol,
        segment: ticketSegment,
        direction,
        entryPrice: parsedEntry,
        stopLoss: parsedSl,
        lotSize: ticketSegment === "FNO" ? parsedLotSize : 1,
        totalCapital: parsedCapital,
        riskCapitalMode,
        lot1Rr: 2.0,
        marginPct: sizePreview?.margin_pct ?? (ticketSegment === "FNO" ? 20 : 100),
        tierOas: sizePreview?.tier_oas,
        tierQuitAt: sizePreview?.tier_quit_at,
        sizeMultiplier: sizePreview?.size_multiplier ?? 1.0,
      }),
    [
      symbol,
      ticketSegment,
      direction,
      parsedEntry,
      parsedSl,
      parsedLotSize,
      parsedCapital,
      riskCapitalMode,
      sizePreview,
    ],
  );

  // Compute live sizing preview whenever parameters change
  useEffect(() => {
    if (
      !Number.isFinite(parsedEntry) ||
      parsedEntry <= 0 ||
      !Number.isFinite(parsedSl) ||
      parsedSl <= 0 ||
      parsedEntry === parsedSl ||
      !Number.isFinite(parsedCapital) ||
      parsedCapital <= 0
    ) {
      setSizePreview(null);
      return;
    }

    let cancelled = false;
    setIsSizing(true);
    setPreviewError(null);

    api
      .previewPositionSize({
        strategy_key: strategyKey,
        style_profile: styleProfile,
        segment: ticketSegment,
        symbol: symbol || undefined,
        direction,
        entry_price: parsedEntry,
        stop_loss: parsedSl,
        lot_size: ticketSegment === "FNO" ? parsedLotSize : 1,
        total_capital: parsedCapital,
        risk_capital_mode: riskCapitalMode,
      })
      .then((res) => {
        if (!cancelled) {
          setSizePreview(res);
        }
      })
      .catch((err) => {
        if (!cancelled) {
          setPreviewError(err instanceof Error ? err.message : "Sizing preview failed");
          setSizePreview(null);
        }
      })
      .finally(() => {
        if (!cancelled) setIsSizing(false);
      });

    return () => {
      cancelled = true;
    };
  }, [
    api,
    ticketSegment,
    symbol,
    strategyKey,
    styleProfile,
    direction,
    parsedEntry,
    parsedSl,
    parsedLotSize,
    parsedCapital,
    riskCapitalMode,
  ]);

  const hasTarget = targetStr.trim() !== "";
  let directionValidationError: string | null = null;
  if (Number.isFinite(parsedEntry) && parsedEntry > 0 && Number.isFinite(parsedSl) && parsedSl > 0) {
    if (direction === "LONG") {
      if (orderType !== "BUY_STOP" && orderType !== "BUY_LIMIT") {
        directionValidationError = "LONG requires BUY_STOP or BUY_LIMIT.";
      } else if (parsedSl >= parsedEntry) {
        directionValidationError = "LONG Initial SL must be strictly below Entry Price.";
      } else if (hasTarget && (!Number.isFinite(parsedTarget) || parsedTarget <= parsedEntry)) {
        directionValidationError = "LONG Lot 1 Target must be strictly above Entry Price.";
      }
    } else if (orderType !== "SELL_STOP" && orderType !== "SELL_LIMIT") {
      directionValidationError = "SHORT requires SELL_STOP or SELL_LIMIT.";
    } else if (parsedSl <= parsedEntry) {
      directionValidationError = "SHORT Initial SL must be strictly above Entry Price.";
    } else if (hasTarget && (!Number.isFinite(parsedTarget) || parsedTarget >= parsedEntry)) {
      directionValidationError = "SHORT Lot 1 Target must be strictly below Entry Price.";
    }
  }

  const isQuitLocked = circuitState === "QUIT";
  const isProvisionalBlocked = barState === "PROVISIONAL" && isFeedStale;
  const isRejectedZeroLot = sizePreview !== null && !sizePreview.approved;
  const isButtonDisabled =
    isQuitLocked ||
    isProvisionalBlocked ||
    isRejectedZeroLot ||
    directionValidationError !== null ||
    isSubmitting ||
    !symbol ||
    !Number.isFinite(parsedEntry) ||
    !Number.isFinite(parsedSl) ||
    parsedEntry === parsedSl;

  async function handleSubmit(event: FormEvent) {
    event.preventDefault();
    if (isButtonDisabled) return;
    setIsSubmitting(true);
    setSubmitError(null);
    try {
      const res = await api.stagePaperTrade({
        symbol,
        segment: ticketSegment,
        strategy_key: strategyKey,
        style_profile: styleProfile,
        direction,
        order_type: orderType,
        trigger_price: parsedEntry,
        initial_sl: parsedSl,
        lot1_target: Number.isFinite(parsedTarget) && parsedTarget > 0 ? parsedTarget : null,
        lot_size: ticketSegment === "FNO" ? parsedLotSize : 1,
        tick_size: 0.05,
        total_capital: parsedCapital,
        risk_capital_mode: riskCapitalMode,
        runner_trail_mode: runnerTrailMode,
        sl_mode: slMode,
        rsi_div_daily: rsiDivDaily,
        rsi_div_hourly: rsiDivHourly,
        divergence_priority: divergencePriority,
      });
      setReceipt(res);
      onTradeStaged?.(res);
    } catch (err) {
      setSubmitError(err instanceof ApiError ? err.detail : "Failed to stage paper trade");
    } finally {
      setIsSubmitting(false);
    }
  }

  return (
    <div
      ref={drawerRef}
      tabIndex={-1}
      data-testid="paper-trade-ticket"
      className="bento-card flex flex-col justify-between p-4"
    >
      <div>
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[#1F2937] pb-3">
          <div>
            <h2 className="text-sm font-semibold text-slate-100">Paper Trade Ticket</h2>
            <p className="text-[11px] text-slate-400">
              {symbol || "Select symbol"} • {ticketSegment} • {styleProfile} • {strategyKey}
            </p>
          </div>
          <div className="flex items-center gap-1.5">
            <div
              className="inline-flex rounded-md border border-[#1F2937] bg-[#0B0F17] p-0.5 text-[10px]"
              role="group"
              aria-label="Order Segment Toggle"
            >
              {(["CASH", "FNO"] as const).map((segOpt) => (
                <button
                  key={segOpt}
                  type="button"
                  data-testid={`ticket-seg-${segOpt}`}
                  onClick={() => setTicketSegment(segOpt)}
                  className={`rounded px-2 py-0.5 font-semibold transition ${
                    ticketSegment === segOpt
                      ? "bg-[#06B6D4]/20 text-[#06B6D4]"
                      : "text-slate-400 hover:text-slate-200"
                  }`}
                >
                  {segOpt === "FNO" ? "F&O Margin" : "CASH CNC"}
                </button>
              ))}
            </div>
            <span className="rounded border border-[#F59E0B]/50 bg-[#F59E0B]/15 px-2 py-0.5 text-[10px] font-bold tracking-wider text-[#F59E0B]">
              PAPER MODE • SIMULATED FILLS
            </span>
          </div>
        </div>

        <form onSubmit={handleSubmit} className="mt-3 space-y-3">
          <div className="grid grid-cols-2 gap-2">
            <div>
              <label htmlFor="ticket-direction" className="block text-[11px] font-medium text-slate-400">
                Direction
              </label>
              <select
                id="ticket-direction"
                value={direction}
                onChange={(e) => {
                  const nextDir = e.target.value as Direction;
                  onDirectionChange?.(nextDir);
                  setOrderType(nextDir === "SHORT" ? "SELL_STOP" : "BUY_STOP");
                }}
                className="mt-1 w-full rounded-md border border-[#1F2937] bg-[#0B0F17] px-2.5 py-1.5 text-xs font-medium text-slate-100"
              >
                <option value="LONG">LONG</option>
                <option value="SHORT">SHORT</option>
              </select>
            </div>
            <div>
              <label htmlFor="ticket-order-type" className="block text-[11px] font-medium text-slate-400">
                Order Type
              </label>
              <select
                id="ticket-order-type"
                value={orderType}
                onChange={(e) => setOrderType(e.target.value as OrderType)}
                className="mt-1 w-full rounded-md border border-[#1F2937] bg-[#0B0F17] px-2.5 py-1.5 text-xs font-medium text-slate-100"
              >
                <option value="BUY_STOP">BUY STOP</option>
                <option value="SELL_STOP">SELL STOP</option>
                <option value="BUY_LIMIT">BUY LIMIT</option>
                <option value="SELL_LIMIT">SELL LIMIT</option>
              </select>
            </div>
          </div>

          <div className="grid grid-cols-3 gap-2">
            <div>
              <label htmlFor="ticket-entry" className="block text-[11px] font-medium text-slate-400">
                Trigger Price
              </label>
              <input
                id="ticket-entry"
                type="number"
                step="0.05"
                min="0.05"
                value={triggerPriceStr}
                onChange={(e) => setTriggerPriceStr(e.target.value)}
                className="tabular-mono mt-1 w-full rounded-md border border-[#1F2937] bg-[#0B0F17] px-2.5 py-1.5 text-xs text-slate-100"
              />
            </div>
            <div>
              <label htmlFor="ticket-sl" className="block text-[11px] font-medium text-slate-400">
                Initial SL
              </label>
              <input
                id="ticket-sl"
                type="number"
                step="0.05"
                min="0.05"
                value={stopLossStr}
                onChange={(e) => setStopLossStr(e.target.value)}
                className="tabular-mono mt-1 w-full rounded-md border border-[#1F2937] bg-[#0B0F17] px-2.5 py-1.5 text-xs text-slate-100"
              />
            </div>
            <div>
              <label htmlFor="ticket-target" className="block text-[11px] font-medium text-slate-400">
                Lot 1 Target
              </label>
              <input
                id="ticket-target"
                type="number"
                step="0.05"
                min="0.05"
                placeholder="Auto"
                value={targetStr}
                onChange={(e) => setTargetStr(e.target.value)}
                className="tabular-mono mt-1 w-full rounded-md border border-[#1F2937] bg-[#0B0F17] px-2.5 py-1.5 text-xs text-slate-100"
              />
            </div>
          </div>

          <div className="grid grid-cols-2 gap-2">
            <div>
              <label htmlFor="ticket-lot-size" className="flex items-center justify-between text-[11px] font-medium text-slate-400">
                <span>Contract Lot Size</span>
                {ticketSegment === "FNO" ? (
                  <span className="tabular-mono text-[10px] text-[#06B6D4]">
                    {lotMeta?.effective_month ? `NSE ${lotMeta.effective_month}` : "F&O Lot"}
                    {(lotMeta?.next_lot_size ?? nextLotSize) &&
                    (lotMeta?.next_lot_size ?? nextLotSize) !== parsedLotSize
                      ? ` → Next ${lotMeta?.next_lot_size ?? nextLotSize}`
                      : ""}
                  </span>
                ) : (
                  <span className="text-[10px] text-slate-500">1 share (CNC)</span>
                )}
              </label>
              <input
                id="ticket-lot-size"
                type="number"
                min="1"
                step="1"
                disabled={ticketSegment !== "FNO"}
                value={ticketSegment === "FNO" ? lotSizeStr : "1"}
                onChange={(e) => setLotSizeStr(e.target.value)}
                className="tabular-mono mt-1 w-full rounded-md border border-[#1F2937] bg-[#0B0F17] px-2.5 py-1.5 text-xs text-slate-100 disabled:opacity-60"
              />
            </div>
            <div>
              <label htmlFor="ticket-capital" className="block text-[11px] font-medium text-slate-400">
                Account Capital (INR)
              </label>
              <input
                id="ticket-capital"
                type="number"
                min="1000"
                step="1000"
                value={capitalStr}
                onChange={(e) => setCapitalStr(e.target.value)}
                className="tabular-mono mt-1 w-full rounded-md border border-[#1F2937] bg-[#0B0F17] px-2.5 py-1.5 text-xs text-slate-100"
              />
            </div>
          </div>

          <div>
            <label
              htmlFor="ticket-risk-mode"
              className="flex items-center justify-between text-[11px] font-medium text-slate-400"
            >
              <span>DEC-02 1R Risk Budget Mode</span>
              <span className="text-[10px] text-slate-500">
                {ticketSegment === "FNO"
                  ? "SPAN+ELM Margin vs 1R Stop Risk"
                  : "100% Delivery Cash vs 1R Stop Risk"}
              </span>
            </label>
            <select
              id="ticket-risk-mode"
              data-testid="ticket-risk-mode"
              value={riskCapitalMode}
              onChange={(e) => setRiskCapitalMode(e.target.value as RiskCapitalMode)}
              className="mt-1 w-full rounded-md border border-[#1F2937] bg-[#0B0F17] px-2.5 py-1.5 text-xs text-slate-100"
            >
              <option value="CONSERVATIVE">
                Conservative OAS (0.19% @ 21% tier • Multi-decade survival default)
              </option>
              <option value="DEDICATED_RISK">
                Dedicated Risk Capital (1.92% @ 21% tier • Capital / Quit)
              </option>
            </select>
          </div>

          {/* Instant 0 ms Risk Summary Strip + Backend NSE Margin Verification */}
          {instantRisk.valid && (
            <div
              data-testid="ticket-instant-risk-strip"
              className="tabular-mono flex flex-wrap items-center justify-between gap-2 rounded border border-cyan-500/25 bg-[#080C14] px-2.5 py-1.5 text-[10px] text-slate-300"
            >
              <span>
                1R <strong className="text-cyan-300">{formatInr(instantRisk.effectiveR, 0)}</strong>
              </span>
              <span>
                Risk/sh <strong className="text-white">₹{instantRisk.riskPerShare.toFixed(2)}</strong>{" "}
                ({instantRisk.slPct.toFixed(2)}%)
              </span>
              <span>
                Est Chg <strong className="text-amber-300">{formatInr(instantRisk.estChargesRoundTrip, 0)}</strong>
              </span>
              <span>
                BE <strong className="text-emerald-300">₹{instantRisk.breakevenPrice.toFixed(2)}</strong>
              </span>
            </div>
          )}

          {/* Risk Sizing Summary, NSE Margin Breakdown & Inline Diagnostics (UI-003) */}
          <div className="rounded-lg border border-[#1F2937] bg-[#0B0F17] p-2.5 text-xs">
            {isSizing ? (
              <p className="text-slate-400">Calculating NSE margin &amp; 13-tier position size…</p>
            ) : sizePreview ? (
              sizePreview.approved ? (
                <div className="space-y-1.5">
                  <div className="flex items-center justify-between text-slate-300">
                    <span>
                      Qty: <strong className="tabular-mono text-slate-100">{sizePreview.total_qty}</strong>{" "}
                      ({sizePreview.lots_count} {ticketSegment === "FNO" ? "lots" : "sh"} • L1{" "}
                      {sizePreview.lot1_qty} / L2 {sizePreview.lot2_qty})
                    </span>
                    <span className="rounded bg-[#10B981]/15 px-1.5 py-0.5 text-[10px] font-semibold text-[#10B981]">
                      {sizePreview.split_mode}
                    </span>
                  </div>
                  <div
                    className="tabular-mono flex flex-wrap items-center justify-between gap-2 text-[11px] text-slate-300"
                    data-testid="margin-breakdown-row"
                  >
                    <span>
                      {ticketSegment === "FNO"
                        ? `NSE Margin (${(sizePreview.margin_pct ?? 20).toFixed(2)}%${
                            sizePreview.fno_span_pct !== undefined &&
                            sizePreview.fno_elm_pct !== undefined
                              ? ` = ${sizePreview.fno_span_pct}+${sizePreview.fno_elm_pct} SPAN+ELM`
                              : ""
                          }): `
                        : `Cash Delivery (100% CNC): `}
                      <strong className="text-[#06B6D4]">
                        {formatInr(sizePreview.margin_required ?? sizePreview.notional_value, 0)}
                      </strong>
                    </span>
                    {ticketSegment === "CASH" && (
                      <span className="text-slate-400">
                        SEBI VaR+ELM floor: {(sizePreview.cash_upfront_pct ?? 20).toFixed(2)}%
                      </span>
                    )}
                  </div>
                  <div className="tabular-mono flex flex-wrap items-center justify-between gap-2 text-[11px] text-slate-400">
                    <span>
                      1R Cap: {formatInr(sizePreview.effective_r_rupees, 0)} • SL Risk:{" "}
                      {formatInr(sizePreview.sl_risk_rupees ?? sizePreview.effective_r_rupees, 0)}
                    </span>
                    <span>Notional: {formatInr(sizePreview.notional_value, 0)}</span>
                  </div>
                  {sizePreview.warning && (
                    <p className="text-[11px] text-[#F59E0B]">{sizePreview.warning}</p>
                  )}
                </div>
              ) : (
                <div data-testid="zero-lot-rejection" className="space-y-1.5 text-red-300">
                  <p className="font-semibold text-[#EF4444]">
                    REJECT: {sizePreview.rejection_reason ?? "Insufficient Capital / 0-Lot"}
                  </p>
                  {ticketSegment === "FNO" && sizePreview.one_lot_margin !== undefined && (
                    <div
                      className="tabular-mono grid grid-cols-1 gap-1 rounded border border-[#1F2937] bg-[#111827]/80 p-2 text-[11px] sm:grid-cols-2"
                      data-testid="fno-margin-vs-risk"
                    >
                      <div>
                        <span className="text-slate-400">
                          1-Lot NSE Margin ({(sizePreview.margin_pct ?? 20).toFixed(2)}%):
                        </span>{" "}
                        <strong
                          className={
                            sizePreview.margin_affordable ? "text-[#10B981]" : "text-[#EF4444]"
                          }
                        >
                          {formatInr(sizePreview.one_lot_margin, 0)}{" "}
                          {sizePreview.margin_affordable ? "(OK)" : "(Exceeds Capital)"}
                        </strong>
                      </div>
                      <div>
                        <span className="text-slate-400">1-Lot SL Risk vs 1R:</span>{" "}
                        <strong className="text-amber-300">
                          {formatInr(sizePreview.one_lot_risk ?? 0, 0)} /{" "}
                          {formatInr(sizePreview.effective_r_rupees, 0)}
                        </strong>
                      </div>
                    </div>
                  )}
                  {sizePreview.warning && <p className="text-[11px] text-slate-300">{sizePreview.warning}</p>}
                  {ticketSegment === "FNO" && (
                    <div className="flex flex-wrap gap-1.5 pt-0.5">
                      <button
                        type="button"
                        data-testid="switch-to-cash-1r-btn"
                        onClick={() => setTicketSegment("CASH")}
                        className="rounded border border-cyan-500/40 bg-cyan-500/10 px-2 py-1 text-[10px] font-semibold text-cyan-300 hover:bg-cyan-500/20"
                      >
                        Switch to CASH (Exact 1R Shares)
                      </button>
                      {riskCapitalMode === "CONSERVATIVE" &&
                        sizePreview.rejection_reason === "OVERSIZED_FOR_ACCOUNT_CAPITAL" && (
                          <button
                            type="button"
                            data-testid="switch-to-dedicated-risk-btn"
                            onClick={() => setRiskCapitalMode("DEDICATED_RISK")}
                            className="rounded border border-amber-500/40 bg-amber-500/10 px-2 py-1 text-[10px] font-semibold text-amber-200 hover:bg-amber-500/20"
                          >
                            Use Dedicated Risk (1.92%)
                          </button>
                        )}
                    </div>
                  )}
                </div>
              )
            ) : previewError ? (
              <p className="text-amber-300">{previewError}</p>
            ) : (
              <p className="text-slate-500">Enter distinct Entry & Stop-Loss to preview 2-lot size.</p>
            )}
          </div>

          {directionValidationError && (
            <p
              role="alert"
              data-testid="direction-validation-warning"
              className="rounded border border-amber-500/40 bg-amber-950/40 px-2.5 py-1.5 text-xs text-amber-200"
            >
              {directionValidationError}
            </p>
          )}

          {submitError && (
            <p role="alert" className="rounded border border-red-500/40 bg-red-950/40 px-2.5 py-1.5 text-xs text-red-200">
              {submitError}
            </p>
          )}

          {receipt && (
            <div
              role="status"
              data-testid="paper-stage-receipt"
              className="rounded border border-[#10B981]/40 bg-[#10B981]/12 px-2.5 py-2 text-xs text-emerald-100"
            >
              <div className="flex items-center gap-1.5 font-semibold text-[#10B981]">
                <ShieldCheck className="h-4 w-4" aria-hidden="true" />
                Paper Trade #{receipt.trade_id} Staged ({receipt.status})
              </div>
              <p className="mt-0.5 text-[11px] text-slate-300">{receipt.fill_badge}</p>
            </div>
          )}

          <p className="text-[11px] leading-snug text-slate-400" data-testid="stage-lifecycle-hint">
            Creates a <strong className="text-amber-300">PENDING</strong> conditional order that
            auto-fills when price reaches Trigger (via live feed or auto-reconciliation on
            startup/EOD candles), then tracks Lot-1 TP &amp; SL automatically.
          </p>

          <button
            type="submit"
            disabled={isButtonDisabled}
            data-testid="stage-paper-trade-btn"
            className="flex w-full items-center justify-center gap-2 rounded-lg bg-[#10B981] px-4 py-2.5 text-xs font-bold tracking-wide text-slate-950 transition hover:bg-emerald-400 disabled:cursor-not-allowed disabled:bg-slate-800 disabled:text-slate-500"
          >
            {isQuitLocked && <Lock className="h-3.5 w-3.5" aria-hidden="true" />}
            {isQuitLocked
              ? "Blocked: QUIT Lock Active"
              : isProvisionalBlocked
                ? "Blocked: Feed Stale (PROVISIONAL)"
                : isSubmitting
                  ? "Staging Paper Order…"
                  : "Stage Paper Trade"}
          </button>
        </form>
      </div>
    </div>
  );
}
