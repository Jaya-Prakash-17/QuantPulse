import type { ChartInterval, Segment, StyleProfile } from "../types/api";

export interface StyleProfileMeta {
  id: StyleProfile;
  label: string;
  shortLabel: string;
  shortcut: "1" | "2" | "3" | "4" | "5";
  trendTf: ChartInterval;
  momentumTf: ChartInterval;
  execTf: ChartInterval;
  v1Scope: "CASH" | "CASH_AND_FNO" | "FNO" | "ALERT_ONLY";
}

export const STYLE_PROFILES: readonly StyleProfileMeta[] = [
  {
    id: "trend_invest",
    label: "Trend / Invest",
    shortLabel: "Trend",
    shortcut: "1",
    trendTf: "1M",
    momentumTf: "1W",
    execTf: "1D",
    v1Scope: "CASH",
  },
  {
    id: "positional",
    label: "Positional",
    shortLabel: "Positional",
    shortcut: "2",
    trendTf: "1W",
    momentumTf: "1D",
    execTf: "1D",
    v1Scope: "CASH_AND_FNO",
  },
  {
    id: "swing_core",
    label: "Swing Core",
    shortLabel: "Swing",
    shortcut: "3",
    trendTf: "1D",
    momentumTf: "1H",
    execTf: "1H",
    v1Scope: "FNO",
  },
  {
    id: "day_trading",
    label: "Day Trading",
    shortLabel: "Intraday",
    shortcut: "4",
    trendTf: "1H",
    momentumTf: "15m",
    execTf: "3m",
    v1Scope: "ALERT_ONLY",
  },
  {
    id: "scalping",
    label: "Scalping",
    shortLabel: "Scalp",
    shortcut: "5",
    trendTf: "15m",
    momentumTf: "5m",
    execTf: "1m",
    v1Scope: "FNO",
  },
] as const;

export const DEFAULT_SCAN_SYMBOLS: Record<Segment, string[]> = {
  CASH: ["CUMMINSIND", "SBIN", "ASHOKLEY", "NALCO", "HDFCBANK"],
  FNO: ["NIFTY", "BANKNIFTY", "CUMMINSIND", "SBIN", "HDFCBANK"],
};

export function getStyleMeta(style: StyleProfile | string): StyleProfileMeta {
  return STYLE_PROFILES.find((item) => item.id === style) ?? STYLE_PROFILES[2];
}

export function formatInr(value: number | null | undefined, digits = 2): string {
  if (value === null || value === undefined || Number.isNaN(value)) {
    return "—";
  }
  return new Intl.NumberFormat("en-IN", {
    style: "currency",
    currency: "INR",
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  }).format(value);
}

export function formatNum(value: number | null | undefined, digits = 2): string {
  if (value === null || value === undefined || Number.isNaN(value)) {
    return "—";
  }
  return value.toFixed(digits);
}
