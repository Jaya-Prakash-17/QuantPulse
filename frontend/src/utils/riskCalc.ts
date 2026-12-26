/**
 * Pure zero-latency (0 ms) client-side Risk & Position Size Calculator.
 * Mirrors QuantPulse 13-Tier Matrix (21% conservative default), DEC-02 modes,
 * F&O/Cash split-lot sizing, and April 1, 2026 Indian transaction charges.
 */

import type { Direction, RiskCapitalMode, Segment } from "../types/api";

export interface InstantRiskInput {
  symbol: string;
  segment: Segment;
  direction: Direction;
  entryPrice: number;
  stopLoss: number;
  lotSize: number;
  totalCapital: number;
  riskCapitalMode: RiskCapitalMode;
  lot1Rr: number;
  marginPct?: number;
  tierOas?: number;
  tierQuitAt?: number;
  sizeMultiplier?: number;
  entryTimeIst?: string | null;
}

export interface InstantRiskResult {
  valid: boolean;
  approved: boolean;
  rejectionReason: string | null;
  oneR: number;
  effectiveR: number;
  riskPerShare: number;
  slPct: number;
  lotsCount: number;
  totalQty: number;
  lot1Qty: number;
  lot2Qty: number;
  lot1Target: number;
  marginPct: number;
  marginRequired: number;
  notionalValue: number;
  actualRiskRupees: number;
  oneLotRisk: number;
  estChargesRoundTrip: number;
  breakevenPrice: number;
  warnings: Array<{ level: "error" | "warn"; text: string }>;
  orderSummary: string;
}

// Default 21% statistical tier (matches backend resolve_risk_tier default)
const DEFAULT_OAS = 520;
const DEFAULT_QUIT_AT = 52;

function round2(n: number): number {
  return Math.round(n * 100) / 100;
}

function roundToTick(px: number, tick = 0.05): number {
  return round2(Math.round(px / tick) * tick);
}

/** Estimate April 1, 2026 round-trip statutory charges + Groww flat brokerage (₹20/order). */
export function estimateApril2026Charges(
  segment: Segment,
  entryPrice: number,
  exitPrice: number,
  qty: number,
  lotsSplit = true,
): number {
  if (qty <= 0 || entryPrice <= 0 || exitPrice <= 0) return 0;
  const buyTurnover = entryPrice * qty;
  const sellTurnover = exitPrice * qty;
  const totalTurnover = buyTurnover + sellTurnover;
  const orders = lotsSplit && qty >= 2 ? 3 : 2;
  const brokerage = Math.min(20, 0.001 * buyTurnover) * (orders === 3 ? 3 : 2);
  const flatBrok = segment === "FNO" ? orders * 20 : Math.min(orders * 20, brokerage);
  const stt =
    segment === "FNO"
      ? sellTurnover * 0.0005 // Apr 1, 2026 NSE Equity Futures sell STT 0.05%
      : totalTurnover * 0.001; // Cash delivery STT 0.1% buy & sell
  const exchTxn = totalTurnover * (segment === "FNO" ? 0.0000183 : 0.0000307);
  const sebi = totalTurnover * 0.000001;
  const stamp = buyTurnover * (segment === "FNO" ? 0.00002 : 0.00015);
  const gst = 0.18 * (flatBrok + exchTxn + sebi);
  const dp = segment === "CASH" ? 15.93 * 1.18 : 0; // CNC sell DP charge + GST
  return round2(flatBrok + stt + exchTxn + sebi + stamp + gst + dp);
}

export function isChopEntryTimeIst(rawTime?: string | null): boolean {
  if (!rawTime) return false;
  return /\b(11:15|12:15|13:15|14:15|15:15)\b/.test(rawTime);
}

export function computeInstantRiskSize(input: InstantRiskInput): InstantRiskResult {
  const {
    symbol,
    segment,
    direction,
    entryPrice,
    stopLoss,
    lotSize,
    totalCapital,
    riskCapitalMode,
    lot1Rr,
    marginPct = segment === "FNO" ? 20 : 100,
    tierOas = DEFAULT_OAS,
    tierQuitAt = DEFAULT_QUIT_AT,
    sizeMultiplier = 1.0,
    entryTimeIst,
  } = input;

  const warnings: Array<{ level: "error" | "warn"; text: string }> = [];
  const validBase =
    Number.isFinite(entryPrice) &&
    entryPrice > 0 &&
    Number.isFinite(stopLoss) &&
    stopLoss > 0 &&
    Number.isFinite(totalCapital) &&
    totalCapital > 0 &&
    entryPrice !== stopLoss &&
    (direction === "LONG" ? stopLoss < entryPrice : stopLoss > entryPrice);

  const divisor = riskCapitalMode === "DEDICATED_RISK" ? Math.max(1, tierQuitAt) : Math.max(1, tierOas);
  const oneR = Number.isFinite(totalCapital) && totalCapital > 0 ? totalCapital / divisor : 0;
  const effectiveR = oneR * Math.max(0, sizeMultiplier);

  if (!validBase) {
    return {
      valid: false,
      approved: false,
      rejectionReason: "INVALID_ENTRY_OR_SL",
      oneR: round2(oneR),
      effectiveR: round2(effectiveR),
      riskPerShare: 0,
      slPct: 0,
      lotsCount: 0,
      totalQty: 0,
      lot1Qty: 0,
      lot2Qty: 0,
      lot1Target: 0,
      marginPct,
      marginRequired: 0,
      notionalValue: 0,
      actualRiskRupees: 0,
      oneLotRisk: 0,
      estChargesRoundTrip: 0,
      breakevenPrice: 0,
      warnings: [{ level: "error", text: direction === "LONG" ? "SL must be strictly below Entry." : "SL must be strictly above Entry." }],
      orderSummary: "",
    };
  }

  const effLot = segment === "FNO" ? Math.max(1, Math.floor(lotSize || 1)) : 1;
  const riskPerShare = Math.abs(entryPrice - stopLoss);
  const slPct = (riskPerShare / entryPrice) * 100;
  const lot1Target = roundToTick(
    direction === "LONG"
      ? entryPrice + lot1Rr * riskPerShare
      : entryPrice - lot1Rr * riskPerShare,
  );
  const oneLotRisk = riskPerShare * effLot;

  if (slPct < 1.5) {
    warnings.push({
      level: "warn",
      text: `SL ${slPct.toFixed(2)}% is tight (< 1.5% floor — high noise stop-out risk).`,
    });
  }
  if (slPct > 8.0) {
    warnings.push({
      level: "error",
      text: `SL ${slPct.toFixed(2)}% exceeds 8.0% max cap.`,
    });
  }
  if (isChopEntryTimeIst(entryTimeIst)) {
    warnings.push({
      level: "warn",
      text: `Entry time ${entryTimeIst} falls in a chop / closing window (11:15 / 14:15 / 15:15 IST).`,
    });
  }

  let totalQty = 0;
  let lotsCount = 0;
  let rejectionReason: string | null = null;
  if (segment === "FNO") {
    if (oneLotRisk > effectiveR) {
      rejectionReason = "OVERSIZED_FOR_ACCOUNT_CAPITAL";
      warnings.push({
        level: "error",
        text: `1-lot risk ₹${Math.round(oneLotRisk).toLocaleString("en-IN")} > 1R ₹${Math.round(effectiveR).toLocaleString("en-IN")}.`,
      });
    } else {
      const lotsByRisk = Math.floor(effectiveR / oneLotRisk);
      const lotMargin = entryPrice * effLot * (marginPct / 100);
      const lotsByMargin = lotMargin > 0 ? Math.floor(totalCapital / lotMargin) : 0;
      lotsCount = Math.max(0, Math.min(lotsByRisk, lotsByMargin));
      if (lotsCount <= 0) {
        rejectionReason = "INSUFFICIENT_MARGIN";
        warnings.push({ level: "error", text: "Insufficient capital for 1 lot NSE margin." });
      }
      totalQty = lotsCount * effLot;
    }
  } else {
    const qtyByRisk = Math.floor(effectiveR / riskPerShare);
    const qtyByCash = Math.floor(totalCapital / entryPrice);
    totalQty = Math.max(0, Math.min(qtyByRisk, qtyByCash));
    lotsCount = totalQty;
    if (totalQty <= 0) {
      rejectionReason = "ZERO_QUANTITY";
      warnings.push({ level: "error", text: "1R budget cannot fund even 1 share." });
    }
  }

  const lot1Qty =
    segment === "FNO"
      ? lotsCount >= 2
        ? Math.floor(lotsCount / 2) * effLot
        : 0
      : Math.floor(totalQty / 2);
  const lot2Qty = totalQty - lot1Qty;
  const notionalValue = totalQty * entryPrice;
  const marginRequired = notionalValue * (marginPct / 100);
  const actualRiskRupees = totalQty * riskPerShare;
  const estChargesRoundTrip = estimateApril2026Charges(
    segment,
    entryPrice,
    entryPrice,
    totalQty,
    lot1Qty > 0,
  );
  const chargePerShare = totalQty > 0 ? estChargesRoundTrip / totalQty : 0;
  const breakevenPrice = roundToTick(
    direction === "LONG" ? entryPrice + chargePerShare : entryPrice - chargePerShare,
  );

  const symLabel = (symbol || "SYMBOL").toUpperCase();
  const orderSummary =
    totalQty > 0
      ? `${symLabel} | ${direction} | Entry ₹${entryPrice.toFixed(2)} | SL ₹${stopLoss.toFixed(2)} (${slPct.toFixed(2)}%) | Qty ${totalQty} (L1 ${lot1Qty} / L2 ${lot2Qty}) | T1 ₹${lot1Target.toFixed(2)} | Risk ₹${Math.round(actualRiskRupees).toLocaleString("en-IN")}`
      : `${symLabel} | ${direction} | Entry ₹${entryPrice.toFixed(2)} | SL ₹${stopLoss.toFixed(2)} (${slPct.toFixed(2)}%) | REJECTED (${rejectionReason ?? "—"})`;

  return {
    valid: true,
    approved: totalQty > 0 && rejectionReason === null,
    rejectionReason,
    oneR: round2(oneR),
    effectiveR: round2(effectiveR),
    riskPerShare: round2(riskPerShare),
    slPct: round2(slPct),
    lotsCount,
    totalQty,
    lot1Qty,
    lot2Qty,
    lot1Target,
    marginPct: round2(marginPct),
    marginRequired: round2(marginRequired),
    notionalValue: round2(notionalValue),
    actualRiskRupees: round2(actualRiskRupees),
    oneLotRisk: round2(oneLotRisk),
    estChargesRoundTrip,
    breakevenPrice,
    warnings,
    orderSummary,
  };
}
