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

export interface FormattedTriggerMeta {
  isoDate: string;
  dateLabel: string;
  timeLabel: string;
  nextSessionLabel: string;
}

const IST_DATE_PARTS = new Intl.DateTimeFormat("en-GB", {
  timeZone: "Asia/Kolkata",
  day: "2-digit",
  month: "short",
  year: "numeric",
});

const IST_ISO_DATE = new Intl.DateTimeFormat("en-CA", {
  timeZone: "Asia/Kolkata",
  year: "numeric",
  month: "2-digit",
  day: "2-digit",
});

const IST_TIME_HM = new Intl.DateTimeFormat("en-GB", {
  timeZone: "Asia/Kolkata",
  hour: "2-digit",
  minute: "2-digit",
  hour12: false,
});

function nextWeekdayFromIso(isoYmd: string): string {
  const parts = isoYmd.split("-").map((x) => Number.parseInt(x, 10));
  if (parts.length !== 3 || parts.some((n) => Number.isNaN(n))) return isoYmd;
  const d = new Date(Date.UTC(parts[0], parts[1] - 1, parts[2]));
  do {
    d.setUTCDate(d.getUTCDate() + 1);
  } while (d.getUTCDay() === 0 || d.getUTCDay() === 6);
  return IST_DATE_PARTS.format(d);
}

export function formatTriggerDateMeta(opts: {
  barCloseUtc?: string | null;
  triggerDateIst?: string | null;
  triggerTimeIst?: string | null;
  entryWindowLabel?: string | null;
  epochSec?: number | null;
}): FormattedTriggerMeta | null {
  const { barCloseUtc, triggerDateIst, triggerTimeIst, entryWindowLabel, epochSec } = opts;

  let refDateObj: Date | null = null;
  if (barCloseUtc) {
    const parsed = new Date(barCloseUtc);
    if (!Number.isNaN(parsed.getTime())) refDateObj = parsed;
  } else if (epochSec !== null && epochSec !== undefined && Number.isFinite(epochSec)) {
    const parsed = new Date(epochSec * 1000);
    if (!Number.isNaN(parsed.getTime())) refDateObj = parsed;
  }

  const isoDate =
    triggerDateIst ?? (refDateObj ? IST_ISO_DATE.format(refDateObj) : null);
  if (!isoDate) return null;

  const ymdParts = isoDate.split("-").map((n) => Number.parseInt(n, 10));
  const dateLabel =
    ymdParts.length === 3 && !ymdParts.some(Number.isNaN)
      ? IST_DATE_PARTS.format(new Date(Date.UTC(ymdParts[0], ymdParts[1] - 1, ymdParts[2], 6, 0)))
      : isoDate;
  const timeLabel =
    triggerTimeIst ?? (refDateObj ? `${IST_TIME_HM.format(refDateObj)} IST` : "15:30 IST");
  const nextSessionLabel =
    entryWindowLabel ?? `Next Open: ${nextWeekdayFromIso(isoDate)} (09:15 IST)`;

  return { isoDate, dateLabel, timeLabel, nextSessionLabel };
}

const IST_SHORT_DATE = new Intl.DateTimeFormat("en-GB", {
  timeZone: "Asia/Kolkata",
  day: "2-digit",
  month: "short",
  year: "2-digit",
});

export function formatIstDateTime(isoUtc: string | null | undefined): string {
  if (!isoUtc) return "—";
  const dt = new Date(isoUtc);
  if (Number.isNaN(dt.getTime())) return "—";
  return `${IST_DATE_PARTS.format(dt)}, ${IST_TIME_HM.format(dt)} IST`;
}

export function formatIstDateShort(isoUtc: string | null | undefined): string {
  if (!isoUtc) return "—";
  const dt = new Date(isoUtc);
  if (Number.isNaN(dt.getTime())) return "—";
  return IST_SHORT_DATE.format(dt);
}

export function formatHoldingDuration(
  entryIsoUtc: string | null | undefined,
  exitIsoUtc: string | null | undefined,
): string {
  if (!entryIsoUtc || !exitIsoUtc) return "—";
  const eMs = Date.parse(entryIsoUtc);
  const xMs = Date.parse(exitIsoUtc);
  if (!Number.isFinite(eMs) || !Number.isFinite(xMs)) return "—";
  const totalSec = Math.max(0, Math.floor((xMs - eMs) / 1000));
  const days = Math.floor(totalSec / 86_400);
  const hours = Math.floor((totalSec % 86_400) / 3_600);
  const mins = Math.floor((totalSec % 3_600) / 60);
  if (days > 0) return `${days}d ${hours}h`;
  if (hours > 0) return mins > 0 ? `${hours}h ${mins}m` : `${hours}h`;
  return `${mins}m`;
}
