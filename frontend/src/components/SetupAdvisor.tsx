import { useEffect, useMemo, useRef, useState } from "react";
import {
  AlertTriangle,
  BookmarkPlus,
  Calculator,
  CheckCircle2,
  Clock,
  Compass,
  Loader2,
  Play,
  RefreshCw,
  Send,
  XCircle,
} from "lucide-react";

import type { QuantPulseApiClient } from "../api/client";
import { ApiError } from "../api/client";
import { formatInr, formatIstDateTime, formatNum } from "../constants/styles";
import { useQuantStore } from "../store/useQuantStore";
import type {
  AdvisorDirectionEvaluation,
  AdvisorStrategyRow,
  AdvisorVerdict,
  Direction,
  Exchange,
  ExpiryPreference,
  OptionCandidateCard,
  OptionLiquidityGrade,
  OptionPriceSource,
  RiskCapitalMode,
  Segment,
  SetupEvaluateResponse,
  StyleProfile,
} from "../types/api";

interface SetupAdvisorProps {
  api: QuantPulseApiClient;
  exchange: Exchange;
  defaultSegment: Segment;
  defaultStyle: StyleProfile;
}

const STRATEGIES: ReadonlyArray<{ key: string; label: string }> = [
  { key: "ALL_STRATEGIES", label: "ALL-Strategies (4-Primary Consensus)" },
  { key: "master_mtf_custom", label: "MASTER MTF (Custom)" },
  { key: "sahil_5param", label: "MASTER 5-Param MTF (V2.1)" },
  { key: "gfs_standard", label: "GFS Standard (RSI 40)" },
  { key: "gfs_advance", label: "GFS Advance (RSI 60)" },
];

const VERDICT_STYLES: Record<
  AdvisorVerdict,
  { wrap: string; badge: string; icon: typeof CheckCircle2 }
> = {
  ENTER_CONFIRMED: {
    wrap: "border-emerald-500/50 bg-emerald-950/30",
    badge: "bg-emerald-500/20 text-emerald-200 border-emerald-400/60",
    icon: CheckCircle2,
  },
  WAIT_FOR_CONFIRMATION: {
    wrap: "border-amber-500/50 bg-amber-950/25",
    badge: "bg-amber-500/20 text-amber-200 border-amber-400/60",
    icon: Clock,
  },
  ADD_TO_WATCHLIST: {
    wrap: "border-cyan-500/45 bg-cyan-950/25",
    badge: "bg-cyan-500/20 text-cyan-200 border-cyan-400/60",
    icon: Compass,
  },
  IGNORE_AVOID: {
    wrap: "border-rose-500/40 bg-rose-950/20",
    badge: "bg-rose-500/15 text-rose-200 border-rose-400/50",
    icon: XCircle,
  },
};

function divBadgeStyle(priority: number): string {
  if (priority >= 2) return "border-emerald-400/60 bg-emerald-500/20 text-emerald-200";
  if (priority === 1) return "border-teal-400/60 bg-teal-500/20 text-teal-200";
  if (priority === -1) return "border-amber-400/60 bg-amber-500/20 text-amber-200";
  if (priority <= -2) return "border-rose-400/60 bg-rose-500/20 text-rose-200";
  return "border-slate-600/60 bg-slate-800/50 text-slate-300";
}

function rulePillStyle(status: "PASS" | "WAIT" | "FAIL" | "INFO"): string {
  if (status === "PASS") return "bg-emerald-500/20 text-emerald-300 border-emerald-500/40";
  if (status === "WAIT") return "bg-amber-500/20 text-amber-300 border-amber-500/40";
  if (status === "FAIL") return "bg-rose-500/20 text-rose-300 border-rose-500/40";
  return "bg-slate-700/40 text-slate-300 border-slate-600/50";
}

function sourceBadgeMeta(source: OptionPriceSource): { label: string; cls: string } {
  if (source === "LIVE_GROWW") {
    return {
      label: "LIVE (Groww)",
      cls: "border-emerald-500/50 bg-emerald-500/20 text-emerald-200",
    };
  }
  if (source === "EOD_BHAVCOPY") {
    return {
      label: "EOD (NSE Bhavcopy)",
      cls: "border-cyan-500/50 bg-cyan-500/20 text-cyan-200",
    };
  }
  if (source === "ESTIMATED_HV_BS") {
    return {
      label: "ESTIMATED (HV-BS)",
      cls: "border-amber-500/50 bg-amber-500/20 text-amber-200",
    };
  }
  return {
    label: "CASH ONLY",
    cls: "border-slate-600/60 bg-slate-800/60 text-slate-300",
  };
}

function liquidityPillCls(grade: OptionLiquidityGrade): string {
  if (grade === "LIQUID") return "border-emerald-500/40 bg-emerald-500/15 text-emerald-300";
  if (grade === "MODERATE") return "border-amber-500/40 bg-amber-500/15 text-amber-300";
  if (grade === "ILLIQUID") return "border-rose-500/45 bg-rose-500/15 text-rose-300";
  return "border-slate-600/50 bg-slate-800/60 text-slate-300";
}

function OptionStrikeCard({
  card,
  recommended,
  testId,
}: {
  card: OptionCandidateCard;
  recommended: boolean;
  testId: string;
}) {
  return (
    <div
      data-testid={testId}
      className={`flex flex-col gap-2 rounded-lg border p-3 text-xs ${
        recommended
          ? "border-emerald-400/60 bg-emerald-950/20"
          : "border-[#1E2430] bg-[#0B0F17]"
      }`}
    >
      <div className="flex items-start justify-between gap-2">
        <div>
          <div className="flex items-center gap-1.5">
            <span className="text-[10px] font-semibold uppercase tracking-wide text-slate-400">
              {card.role === "ATM" ? `ATM ${card.option_type}` : `1-OTM ${card.option_type}`}
            </span>
            {recommended && (
              <span className="rounded bg-emerald-500/20 px-1.5 py-0.5 text-[9px] font-bold text-emerald-300">
                RECOMMENDED
              </span>
            )}
          </div>
          <div className="tabular-mono mt-0.5 font-semibold text-white">
            {card.contract_name}
          </div>
          <div className="tabular-mono text-[10px] text-slate-400">
            DTE {card.dte_days}d • Lot {card.lot_size} × {card.option_lots} = {card.total_qty} qty
          </div>
        </div>
        <span
          className={`shrink-0 rounded border px-1.5 py-0.5 text-[10px] font-bold ${liquidityPillCls(
            card.liquidity_grade,
          )}`}
        >
          {card.liquidity_grade}
        </span>
      </div>

      <div className="grid grid-cols-2 gap-2 border-t border-[#1E2430] pt-2 tabular-mono text-[11px]">
        <div>
          <div className="text-[10px] text-slate-400">Entry Premium</div>
          <div className="font-semibold text-cyan-200">₹{formatNum(card.entry_premium)}</div>
        </div>
        <div>
          <div className="text-[10px] text-slate-400">Total Outlay</div>
          <div className="font-semibold text-white">{formatInr(card.total_outlay_inr, 0)}</div>
        </div>
        <div>
          <div className="text-[10px] text-slate-400">Spot-Mapped SL Exit</div>
          <div className="font-semibold text-rose-300">
            ₹{formatNum(card.spot_mapped_sl_price)} (-{formatInr(card.spot_mapped_sl_loss_inr, 0)})
          </div>
        </div>
        <div>
          <div className="text-[10px] text-slate-400">Hard-Zero Max Risk</div>
          <div className="font-semibold text-rose-400">{formatInr(card.hard_zero_risk_inr, 0)}</div>
        </div>
        <div>
          <div className="text-[10px] text-slate-400">TP1 (+100%)</div>
          <div className="font-semibold text-emerald-300">₹{formatNum(card.tp1_100pct_price)}</div>
        </div>
        <div>
          <div className="text-[10px] text-slate-400">TP1 (Spot-Mapped 2R)</div>
          <div className="font-semibold text-emerald-200">
            ₹{formatNum(card.tp1_spot_mapped_price)}
          </div>
        </div>
      </div>

      <div className="flex flex-wrap items-center justify-between gap-2 border-t border-[#1E2430] pt-2 tabular-mono text-[10px] text-slate-300">
        <span>
          IV <strong>{card.iv_pct.toFixed(1)}%</strong> • Δ{" "}
          <strong>{card.delta.toFixed(2)}</strong> • Θ{" "}
          <strong>{card.theta_per_day.toFixed(2)}/d</strong>
        </span>
        <span className="text-slate-400">Charges {formatInr(card.est_charges_inr, 0)}</span>
      </div>

      {(card.oi_lots !== null || card.volume_lots !== null) && (
        <div className="tabular-mono text-[10px] text-slate-400">
          OI: {card.oi_lots !== null ? `${card.oi_lots.toLocaleString("en-IN")} lots` : "—"} • Vol:{" "}
          {card.volume_lots !== null ? `${card.volume_lots.toLocaleString("en-IN")} lots` : "—"}
        </div>
      )}

      {card.liquidity_warning && (
        <div className="flex items-center gap-1 rounded border border-amber-500/40 bg-amber-950/25 px-2 py-1 text-[10px] text-amber-200">
          <AlertTriangle className="h-3 w-3 shrink-0" />
          <span>{card.liquidity_warning}</span>
        </div>
      )}
    </div>
  );
}

export function SetupAdvisor({
  api,
  exchange,
  defaultSegment,
  defaultStyle,
}: SetupAdvisorProps) {
  const { advisorDraft, openQuickCalc, openChartFromScreener } = useQuantStore();

  const [symbol, setSymbol] = useState<string>(advisorDraft?.symbol ?? "RELIANCE");
  const [segment, setSegment] = useState<Segment>(advisorDraft?.segment ?? defaultSegment);
  const [strategyKey, setStrategyKey] = useState<string>(
    advisorDraft?.strategyKey ?? "master_mtf_custom",
  );
  const [styleProfile, setStyleProfile] = useState<StyleProfile>(
    advisorDraft?.styleProfile ??
      (defaultStyle === "day_trading" || defaultStyle === "scalping"
        ? "swing_core"
        : defaultStyle),
  );
  const [direction, setDirection] = useState<"BOTH" | Direction>(
    advisorDraft?.direction ?? "BOTH",
  );
  const [capitalStr, setCapitalStr] = useState<string>("1000000");
  const [riskMode, setRiskMode] = useState<RiskCapitalMode>("DEDICATED_RISK");
  const [optionLots, setOptionLots] = useState<number>(2);
  const [expiryPref, setExpiryPref] = useState<ExpiryPreference>("auto");
  const [syncingOptions, setSyncingOptions] = useState<boolean>(false);
  const [optionsSyncMsg, setOptionsSyncMsg] = useState<string | null>(null);
  const [universeList, setUniverseList] = useState<string[]>([]);
  const evalAbortRef = useRef<AbortController | null>(null);

  useEffect(() => {
    return () => {
      evalAbortRef.current?.abort();
    };
  }, []);
  const [result, setResult] = useState<SetupEvaluateResponse | null>(null);
  const [activeDir, setActiveDir] = useState<Direction>("LONG");
  const [selectedConsensusKey, setSelectedConsensusKey] = useState<string | null>(null);
  const [loading, setLoading] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);
  const [watchlistMsg, setWatchlistMsg] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    api
      .fetchScreenerUniverse({
        exchange,
        segment,
        interval: "1D",
        preset: segment === "FNO" ? "ACTIVE_FNO" : "CASH",
        limit: 500,
      })
      .then((res) => {
        if (!cancelled) setUniverseList(res.symbols ?? []);
      })
      .catch(() => {
        if (!cancelled) setUniverseList([]);
      });
    return () => {
      cancelled = true;
    };
  }, [api, exchange, segment]);

  async function runEvaluation(overrides?: {
    symbol?: string;
    segment?: Segment;
    strategyKey?: string;
    styleProfile?: StyleProfile;
    direction?: "BOTH" | Direction;
    optionLots?: number;
    expiryPref?: ExpiryPreference;
  }) {
    const cleanSym = (overrides?.symbol ?? symbol).trim().toUpperCase();
    if (!cleanSym) return;
    const nextSeg = overrides?.segment ?? segment;
    const nextStrat = overrides?.strategyKey ?? strategyKey;
    const nextStyle = overrides?.styleProfile ?? styleProfile;
    const nextDir = overrides?.direction ?? direction;
    const nextLots = overrides?.optionLots ?? optionLots;
    const nextExp = overrides?.expiryPref ?? expiryPref;

    evalAbortRef.current?.abort();
    const controller = new AbortController();
    evalAbortRef.current = controller;

    setLoading(true);
    setError(null);
    setWatchlistMsg(null);
    try {
      const cap = Math.max(10_000, Number.parseFloat(capitalStr) || 1_000_000);
      const res = await api.evaluateSetup(
        {
          symbol: cleanSym,
          exchange,
          segment: nextSeg,
          strategy_key: nextStrat,
          style_profile: nextStyle,
          direction: nextDir,
          capital: cap,
          risk_capital_mode: riskMode,
          option_lots: nextLots,
          expiry_preference: nextExp,
          rollover_dte_days: 7,
        },
        controller.signal,
      );
      if (controller.signal.aborted) return;
      setResult(res);
      setSelectedConsensusKey(res.consensus?.lead_strategy_key ?? null);
      if (res.recommended_direction === "SHORT") {
        setActiveDir("SHORT");
      } else if (res.evaluations.length > 0) {
        setActiveDir(res.evaluations[0].direction);
      }
    } catch (err) {
      if (
        controller.signal.aborted ||
        (err instanceof DOMException && err.name === "AbortError") ||
        (err instanceof Error && err.name === "AbortError")
      ) {
        return;
      }
      setError(err instanceof ApiError ? err.detail : "Setup evaluation failed");
    } finally {
      if (evalAbortRef.current === controller) {
        evalAbortRef.current = null;
        setLoading(false);
      }
    }
  }

  // Sync draft passed from ScreenerDashboard 1-click "Analyze Setup" and evaluate immediately
  // using fresh draft values (no stale closure on rapid row-to-row navigation).
  useEffect(() => {
    if (!advisorDraft) return;
    const nextSymbol = advisorDraft.symbol?.trim().toUpperCase();
    const nextSegment = advisorDraft.segment;
    const nextStrategyKey = advisorDraft.strategyKey;
    const nextStyleProfile =
      advisorDraft.styleProfile &&
      advisorDraft.styleProfile !== "day_trading" &&
      advisorDraft.styleProfile !== "scalping"
        ? advisorDraft.styleProfile
        : undefined;
    const nextDirection = advisorDraft.direction;

    if (nextSymbol) setSymbol(nextSymbol);
    if (nextSegment) setSegment(nextSegment);
    if (nextStrategyKey) setStrategyKey(nextStrategyKey);
    if (nextStyleProfile) setStyleProfile(nextStyleProfile);
    if (nextDirection) setDirection(nextDirection);

    if (nextSymbol) {
      void runEvaluation({
        symbol: nextSymbol,
        segment: nextSegment,
        strategyKey: nextStrategyKey,
        styleProfile: nextStyleProfile,
        direction: nextDirection,
      });
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [advisorDraft]);

  const inspectedStratRow: AdvisorStrategyRow | null = useMemo(() => {
    const rows = result?.all_strategy_results;
    if (!rows || rows.length === 0) return null;
    if (selectedConsensusKey) {
      const hit = rows.find((r) => r.strategy_key === selectedConsensusKey);
      if (hit) return hit;
    }
    const leadKey = result?.consensus?.lead_strategy_key;
    if (leadKey) {
      const lead = rows.find((r) => r.strategy_key === leadKey);
      if (lead) return lead;
    }
    return rows[0];
  }, [result, selectedConsensusKey]);

  const effectiveEvaluations: AdvisorDirectionEvaluation[] = useMemo(() => {
    if (inspectedStratRow && inspectedStratRow.evaluations.length > 0) {
      return inspectedStratRow.evaluations;
    }
    return result?.evaluations ?? [];
  }, [inspectedStratRow, result]);

  const effectiveStrategyKey = inspectedStratRow?.strategy_key ?? result?.strategy_key ?? strategyKey;
  const effectiveStrategyLabel =
    inspectedStratRow?.strategy_label ?? result?.strategy_label ?? strategyKey;
  const effectiveRecDir =
    inspectedStratRow?.recommended_direction ?? result?.recommended_direction ?? "NONE";

  const activeEval: AdvisorDirectionEvaluation | null = useMemo(() => {
    if (effectiveEvaluations.length === 0) return null;
    return (
      effectiveEvaluations.find((ev) => ev.direction === activeDir) ?? effectiveEvaluations[0]
    );
  }, [effectiveEvaluations, activeDir]);

  async function handleRefreshOptionsSnapshot() {
    setSyncingOptions(true);
    setOptionsSyncMsg(null);
    try {
      const sync = await api.syncOptionsSnapshot();
      setOptionsSyncMsg(
        sync.exists
          ? `Options snapshot synced (${sync.snapshot_date ?? "latest"} • ${sync.symbols_count} syms • ${sync.file_size_kb} KB).`
          : "No recent NSE F&O Bhavcopy option snapshot found.",
      );
      if (result) {
        await runEvaluation();
      }
    } catch (err) {
      setOptionsSyncMsg(
        err instanceof ApiError ? err.detail : "Options snapshot refresh failed",
      );
    } finally {
      setSyncingOptions(false);
    }
  }

  async function handleAddToWatchlist() {
    if (!result) return;
    setWatchlistMsg(null);
    try {
      const wlName = "Advisor Watchlist";
      const existing = await api.fetchWatchlists();
      const target = existing.find((w) => w.name === wlName);
      const nextSyms = Array.from(
        new Set([...(target?.symbols ?? []), result.symbol]),
      );
      await api.createWatchlist({
        name: wlName,
        segment: result.segment,
        symbols: nextSyms,
      });
      setWatchlistMsg(`Saved ${result.symbol} to "${wlName}" (${nextSyms.length} symbols).`);
    } catch (err) {
      setWatchlistMsg(err instanceof ApiError ? err.detail : "Watchlist update failed");
    }
  }

  const vStyle = activeEval ? VERDICT_STYLES[activeEval.verdict] : VERDICT_STYLES.IGNORE_AVOID;
  const VerdictIcon = vStyle.icon;
  const canSendToTicket =
    Boolean(activeEval && result) &&
    activeEval?.verdict !== "IGNORE_AVOID" &&
    activeEval?.action_plan.entry_price !== null &&
    activeEval?.action_plan.stop_loss !== null;

  return (
    <div className="space-y-3" data-testid="screen-setup-advisor">
      {/* Controls Bar */}
      <div className="bento-card flex flex-wrap items-end gap-2.5 px-4 py-3">
        <label className="space-y-1">
          <span className="block text-[10px] font-semibold uppercase text-slate-400">
            Symbol
          </span>
          <input
            list="advisor-universe-list"
            data-testid="advisor-symbol-input"
            value={symbol}
            onChange={(e) => setSymbol(e.target.value.toUpperCase())}
            onKeyDown={(e) => {
              if (e.key === "Enter") void runEvaluation();
            }}
            className="tabular-mono w-36 rounded-md border border-[#2A3142] bg-[#0B0F17] px-2.5 py-1.5 text-xs font-bold uppercase text-white"
          />
          <datalist id="advisor-universe-list">
            {universeList.map((s) => (
              <option key={s} value={s} />
            ))}
          </datalist>
        </label>

        <div className="space-y-1">
          <span className="block text-[10px] font-semibold uppercase text-slate-400">
            Segment
          </span>
          <div className="inline-flex rounded-md border border-[#2A3142] bg-[#0B0F17] p-0.5 text-[11px]">
            {(["FNO", "CASH"] as const).map((seg) => (
              <button
                key={seg}
                type="button"
                data-testid={`advisor-seg-${seg}`}
                onClick={() => setSegment(seg)}
                className={`rounded px-2.5 py-1 font-semibold ${
                  segment === seg ? "bg-[#06B6D4] text-slate-950" : "text-slate-400 hover:text-white"
                }`}
              >
                {seg === "FNO" ? "F&O" : "CASH"}
              </button>
            ))}
          </div>
        </div>

        <label className="space-y-1">
          <span className="block text-[10px] font-semibold uppercase text-slate-400">
            Strategy
          </span>
          <select
            data-testid="advisor-strategy-select"
            value={strategyKey}
            onChange={(e) => setStrategyKey(e.target.value)}
            className="rounded-md border border-[#2A3142] bg-[#0B0F17] px-2.5 py-1.5 text-xs text-slate-100"
          >
            {STRATEGIES.map((s) => (
              <option key={s.key} value={s.key}>
                {s.label}
              </option>
            ))}
          </select>
        </label>

        <div className="space-y-1">
          <span className="block text-[10px] font-semibold uppercase text-slate-400">
            Style
          </span>
          <div className="inline-flex rounded-md border border-[#2A3142] bg-[#0B0F17] p-0.5 text-[11px]">
            {(
              [
                ["swing_core", "Swing"],
                ["positional", "Positional"],
                ["trend_invest", "Trend"],
              ] as const
            ).map(([k, lbl]) => (
              <button
                key={k}
                type="button"
                data-testid={`advisor-style-${k}`}
                onClick={() => setStyleProfile(k)}
                className={`rounded px-2.5 py-1 font-semibold ${
                  styleProfile === k
                    ? "bg-[#06B6D4] text-slate-950"
                    : "text-slate-400 hover:text-white"
                }`}
              >
                {lbl}
              </button>
            ))}
          </div>
        </div>

        <div className="space-y-1">
          <span className="block text-[10px] font-semibold uppercase text-slate-400">
            Direction
          </span>
          <div className="inline-flex rounded-md border border-[#2A3142] bg-[#0B0F17] p-0.5 text-[11px]">
            {(["BOTH", "LONG", "SHORT"] as const).map((d) => (
              <button
                key={d}
                type="button"
                data-testid={`advisor-dir-${d}`}
                onClick={() => setDirection(d)}
                className={`rounded px-2.5 py-1 font-semibold ${
                  direction === d ? "bg-[#06B6D4] text-slate-950" : "text-slate-400 hover:text-white"
                }`}
              >
                {d === "BOTH" ? "Both" : d === "LONG" ? "Long" : "Short"}
              </button>
            ))}
          </div>
        </div>

        <label className="space-y-1">
          <span className="block text-[10px] font-semibold uppercase text-slate-400">
            Capital (₹)
          </span>
          <input
            type="number"
            min={10000}
            step={50000}
            data-testid="advisor-capital-input"
            value={capitalStr}
            onChange={(e) => setCapitalStr(e.target.value)}
            className="tabular-mono w-28 rounded-md border border-[#2A3142] bg-[#0B0F17] px-2 py-1.5 text-xs text-white"
          />
        </label>

        <div className="space-y-1">
          <span className="block text-[10px] font-semibold uppercase text-slate-400">
            Risk Mode
          </span>
          <select
            data-testid="advisor-risk-mode"
            value={riskMode}
            onChange={(e) => setRiskMode(e.target.value as RiskCapitalMode)}
            className="rounded-md border border-[#2A3142] bg-[#0B0F17] px-2 py-1.5 text-xs text-slate-100"
          >
            <option value="DEDICATED_RISK">Dedicated Risk</option>
            <option value="CONSERVATIVE">Conservative OAS</option>
          </select>
        </div>

        <button
          type="button"
          data-testid="advisor-evaluate-btn"
          disabled={loading}
          onClick={() => void runEvaluation()}
          className="ml-auto inline-flex items-center gap-1.5 rounded-md bg-[#10B981] px-4 py-1.5 text-xs font-bold text-slate-950 hover:bg-emerald-400 disabled:opacity-60"
        >
          {loading ? (
            <Loader2 className="h-3.5 w-3.5 animate-spin" />
          ) : (
            <Play className="h-3.5 w-3.5" />
          )}
          {loading ? "Evaluating…" : "Evaluate Setup"}
        </button>
      </div>

      {error && (
        <div role="alert" className="rounded-lg border border-rose-500/40 bg-rose-950/35 px-3 py-2 text-xs text-rose-200">
          {error}
        </div>
      )}

      {watchlistMsg && (
        <div role="status" className="rounded-lg border border-cyan-500/40 bg-cyan-950/30 px-3 py-2 text-xs text-cyan-200">
          {watchlistMsg}
        </div>
      )}

      {!result && !loading && (
        <div className="bento-card px-6 py-12 text-center text-xs text-slate-400">
          Choose any NSE symbol, strategy, and style, then click{" "}
          <strong className="text-slate-200">Evaluate Setup</strong> for an immediate,
          rule-by-rule trade verdict (ENTER / WAIT / WATCHLIST / AVOID).
        </div>
      )}

      {result && activeEval && (
        <div className="space-y-3" data-testid="advisor-results">
          {/* 0. V2.9.6 ALL_STRATEGIES Majority Consensus Banner + 4-Primary Table */}
          {result.consensus && result.all_strategy_results && result.all_strategy_results.length > 0 && (() => {
            const c = result.consensus;
            const cBanner =
              c.majority_direction === "LONG"
                ? {
                    wrap: "border-emerald-500/50 bg-emerald-950/30",
                    pill: "border-emerald-400/60 bg-emerald-500/20 text-emerald-200",
                    label: `MAJORITY LONG (${c.long_votes}/${c.total_strategies})`,
                  }
                : c.majority_direction === "SHORT"
                  ? {
                      wrap: "border-rose-500/50 bg-rose-950/30",
                      pill: "border-rose-400/60 bg-rose-500/20 text-rose-200",
                      label: `MAJORITY SHORT (${c.short_votes}/${c.total_strategies})`,
                    }
                  : c.majority_direction === "CONFLICTED"
                    ? {
                        wrap: "border-amber-500/50 bg-amber-950/30",
                        pill: "border-amber-400/60 bg-amber-500/20 text-amber-200",
                        label: `CONFLICTED (${c.long_votes}L vs ${c.short_votes}S)`,
                      }
                    : {
                        wrap: "border-slate-600/50 bg-slate-900/40",
                        pill: "border-slate-500/60 bg-slate-700/40 text-slate-200",
                        label: `NO ACTIONABLE SETUP (0/${c.total_strategies})`,
                      };
            return (
              <div className="space-y-2">
                <div
                  data-testid="advisor-consensus-banner"
                  className={`flex flex-wrap items-center justify-between gap-2 rounded-xl border px-4 py-2.5 text-xs ${cBanner.wrap}`}
                >
                  <div className="flex flex-wrap items-center gap-2.5">
                    <span className={`rounded border px-2.5 py-0.5 font-extrabold tracking-wide ${cBanner.pill}`}>
                      {cBanner.label}
                    </span>
                    <span className="text-slate-200">
                      Lead: <strong className="text-white">{c.lead_strategy_label}</strong>
                    </span>
                    {c.tier_s_conflict && (
                      <span className="rounded border border-amber-400/50 bg-amber-500/15 px-1.5 py-0.5 text-[10px] font-bold text-amber-200">
                        Tier-S Disagreement
                      </span>
                    )}
                  </div>
                  <div className="tabular-mono text-[11px] text-slate-300">
                    L-Score <strong className="text-emerald-300">{c.long_score.toFixed(1)}</strong>{" "}
                    • S-Score <strong className="text-rose-300">{c.short_score.toFixed(1)}</strong>{" "}
                    • Avoid/Neutral <strong className="text-slate-200">{c.neutral_avoid_count}</strong>
                  </div>
                </div>

                <div className="bento-card overflow-x-auto p-0">
                  <table
                    data-testid="advisor-all-strategies-table"
                    className="w-full border-collapse text-left text-[11px]"
                  >
                    <thead className="border-b border-[#1E2430] bg-[#0B0F17] text-[10px] uppercase text-slate-400">
                      <tr>
                        <th className="px-3 py-2">Strategy &amp; Tier</th>
                        <th className="px-2 py-2">TF</th>
                        <th className="px-2 py-2">Direction</th>
                        <th className="px-2 py-2">Verdict</th>
                        <th className="px-2 py-2">Entry</th>
                        <th className="px-2 py-2">SL (%)</th>
                        <th className="px-2 py-2">TP1</th>
                        <th className="px-2 py-2">R:R</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-[#1E2430]">
                      {result.all_strategy_results.map((sr) => {
                        const isSelected = inspectedStratRow?.strategy_key === sr.strategy_key;
                        const tierCls =
                          sr.audit_tier === "TIER_S"
                            ? "border-emerald-500/50 bg-emerald-500/15 text-emerald-200"
                            : "border-cyan-500/50 bg-cyan-500/15 text-cyan-200";
                        return (
                          <tr
                            key={sr.strategy_key}
                            data-testid={`advisor-consensus-row-${sr.strategy_key}`}
                            onClick={() => {
                              setSelectedConsensusKey(sr.strategy_key);
                              if (
                                sr.recommended_direction === "LONG" ||
                                sr.recommended_direction === "SHORT"
                              ) {
                                setActiveDir(sr.recommended_direction);
                              } else if (sr.evaluations.length > 0) {
                                setActiveDir(sr.evaluations[0].direction);
                              }
                            }}
                            className={`cursor-pointer transition ${
                              isSelected
                                ? "bg-cyan-500/12 ring-1 ring-inset ring-cyan-400/50"
                                : "hover:bg-[#0B0F17]/80"
                            }`}
                          >
                            <td className="px-3 py-2">
                              <div className="flex flex-wrap items-center gap-1.5">
                                <span className="font-semibold text-white">
                                  {sr.strategy_label}
                                </span>
                                <span className={`rounded border px-1 py-0.5 text-[9px] font-bold ${tierCls}`}>
                                  {sr.audit_tier.replace("_", " ")}
                                </span>
                                {sr.strategy_key === "gfs_advance" && (
                                  <span className="rounded border border-amber-500/50 bg-amber-500/15 px-1 py-0.5 text-[9px] font-bold text-amber-200">
                                    Bull Satellite
                                  </span>
                                )}
                              </div>
                              <div className="text-[10px] text-slate-400">{sr.preset_name}</div>
                            </td>
                            <td className="tabular-mono px-2 py-2 whitespace-nowrap text-cyan-200">
                              {sr.exec_tf} • {sr.timeframe_stack.replace(/\s*→\s*/g, "→")}
                            </td>
                            <td className="px-2 py-2 whitespace-nowrap font-bold">
                              <span
                                className={
                                  sr.recommended_direction === "LONG"
                                    ? "text-emerald-300"
                                    : sr.recommended_direction === "SHORT"
                                      ? "text-rose-300"
                                      : "text-slate-400"
                                }
                              >
                                {sr.recommended_direction}
                              </span>
                            </td>
                            <td className="px-2 py-2 whitespace-nowrap">
                              <span className={`rounded border px-1.5 py-0.5 text-[9px] font-bold ${VERDICT_STYLES[sr.verdict].badge}`}>
                                {sr.verdict_label}
                              </span>
                            </td>
                            <td className="tabular-mono px-2 py-2 whitespace-nowrap text-white">
                              {sr.entry_price !== null ? `₹${formatNum(sr.entry_price)}` : "—"}
                            </td>
                            <td className="tabular-mono px-2 py-2 whitespace-nowrap text-rose-300">
                              {sr.stop_loss !== null ? `₹${formatNum(sr.stop_loss)}` : "—"}
                              {sr.sl_pct !== null && (
                                <span className="ml-1 text-[10px] text-slate-400">
                                  ({sr.sl_pct.toFixed(1)}%)
                                </span>
                              )}
                            </td>
                            <td className="tabular-mono px-2 py-2 whitespace-nowrap text-emerald-300">
                              {sr.lot1_target !== null ? `₹${formatNum(sr.lot1_target)}` : "—"}
                            </td>
                            <td className="tabular-mono px-2 py-2 whitespace-nowrap text-cyan-300">
                              {sr.rr_ratio !== null ? `${sr.rr_ratio.toFixed(2)}R` : "—"}
                            </td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
              </div>
            );
          })()}

          {/* Direction Tabs when BOTH evaluated */}
          {effectiveEvaluations.length > 1 && (
            <div className="flex items-center gap-2">
              {effectiveEvaluations.map((ev) => (
                <button
                  key={ev.direction}
                  type="button"
                  data-testid={`advisor-tab-${ev.direction}`}
                  onClick={() => setActiveDir(ev.direction)}
                  className={`inline-flex items-center gap-2 rounded-lg border px-3 py-1.5 text-xs font-semibold transition ${
                    activeDir === ev.direction
                      ? "border-cyan-400/60 bg-cyan-500/15 text-white"
                      : "border-[#1E2430] bg-[#0E131D] text-slate-400 hover:text-white"
                  }`}
                >
                  <span className={ev.direction === "LONG" ? "text-emerald-400" : "text-rose-400"}>
                    {ev.direction}
                  </span>
                  <span className={`rounded border px-1.5 py-0.5 text-[10px] ${VERDICT_STYLES[ev.verdict].badge}`}>
                    {ev.verdict_label}
                  </span>
                </button>
              ))}
              <span className="ml-auto text-[11px] text-slate-400">
                Recommended:{" "}
                <strong className="text-white">{effectiveRecDir}</strong>
              </span>
            </div>
          )}

          {/* 1. Verdict Banner */}
          <div
            data-testid="advisor-verdict-banner"
            className={`rounded-xl border p-4 ${vStyle.wrap}`}
          >
            <div className="flex flex-wrap items-start justify-between gap-3">
              <div className="flex items-start gap-3">
                <VerdictIcon className="mt-0.5 h-6 w-6 shrink-0 text-white" />
                <div>
                  <div className="flex flex-wrap items-center gap-2">
                    <span
                      data-testid="advisor-verdict-badge"
                      className={`rounded border px-2.5 py-0.5 text-xs font-extrabold tracking-wide ${vStyle.badge}`}
                    >
                      {activeEval.verdict_label}
                    </span>
                    <span className="text-sm font-bold text-white">
                      {result.symbol} • {activeEval.direction} • {effectiveStrategyLabel}
                    </span>
                    <span className="rounded bg-[#0B0F17]/70 px-1.5 py-0.5 text-[10px] text-slate-300">
                      {result.data_mode}
                    </span>
                  </div>
                  <p className="mt-1 text-xs text-slate-200">{activeEval.verdict_summary}</p>
                  {activeEval.next_trigger_watch && (
                    <p className="mt-1 text-[11px] font-medium text-amber-200">
                      Next Trigger: {activeEval.next_trigger_watch}
                    </p>
                  )}
                </div>
              </div>
              <div className="text-right tabular-mono text-[11px] text-slate-300">
                <div>
                  Last Close:{" "}
                  <strong className="text-white">
                    {result.last_close_price !== null ? `₹${formatNum(result.last_close_price)}` : "—"}
                  </strong>
                </div>
                <div className="text-[10px] text-slate-400">
                  {formatIstDateTime(result.evaluated_at_bar_close_iso)}
                </div>
                <div className="text-[10px] text-slate-400">
                  Lot: {result.lot_size} • {result.segment}
                </div>
              </div>
            </div>
          </div>

          {/* 2. Trade Plan + RSI Divergence Priority Grid */}
          <div className="grid grid-cols-1 gap-3 lg:grid-cols-3">
            <div className="bento-card space-y-3 p-4 lg:col-span-2">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <h2 className="text-xs font-semibold uppercase tracking-wide text-slate-300">
                  Trade Plan &amp; Position Sizing
                </h2>
                <div className="flex flex-wrap items-center gap-1.5">
                  <button
                    type="button"
                    data-testid="advisor-open-calc-btn"
                    onClick={() =>
                      openQuickCalc({
                        symbol: result.symbol,
                        segment: result.segment,
                        direction: activeEval.direction,
                        entryPrice: activeEval.action_plan.entry_price,
                        stopLoss: activeEval.action_plan.stop_loss,
                        lotSize: result.lot_size,
                        entryTimeIst: formatIstDateTime(result.evaluated_at_bar_close_iso),
                      })
                    }
                    className="inline-flex items-center gap-1 rounded border border-[#2A3142] bg-[#0B0F17] px-2.5 py-1 text-[11px] font-semibold text-cyan-300 hover:border-cyan-400"
                  >
                    <Calculator className="h-3 w-3" />
                    Quick Risk Calc
                  </button>
                  <button
                    type="button"
                    data-testid="advisor-send-ticket-btn"
                    disabled={!canSendToTicket}
                    onClick={() =>
                      openChartFromScreener(result.symbol, {
                        symbol: result.symbol,
                        segment: result.segment,
                        strategy_key: effectiveStrategyKey,
                        style_profile: inspectedStratRow?.style_profile ?? styleProfile,
                        direction: activeEval.direction,
                        bar_state: "CONFIRMED",
                        is_confirmed_entry: activeEval.verdict === "ENTER_CONFIRMED",
                        status:
                          activeEval.verdict === "ENTER_CONFIRMED" ||
                          activeEval.verdict === "WAIT_FOR_CONFIRMATION"
                            ? "SIGNAL_FIRED"
                            : "WATCHING",
                        rejection_reason: null,
                        tf_score: activeEval.tf_score,
                        adx_14: null,
                        plus_di: null,
                        minus_di: null,
                        rsi_5: null,
                        atr_value: activeEval.action_plan.risk_per_share,
                        obv_status: "PASS",
                        price_action_tag: "",
                        entry_price: activeEval.action_plan.entry_price,
                        stop_loss: activeEval.action_plan.stop_loss,
                        lot1_target: activeEval.action_plan.lot1_target,
                        bar_close_time_utc: result.evaluated_at_bar_close_iso,
                        lot_size: result.lot_size,
                      })
                    }
                    className="inline-flex items-center gap-1 rounded bg-emerald-500 px-2.5 py-1 text-[11px] font-bold text-slate-950 hover:bg-emerald-400 disabled:cursor-not-allowed disabled:opacity-45"
                  >
                    <Send className="h-3 w-3" />
                    Send to Paper Ticket
                  </button>
                  <button
                    type="button"
                    data-testid="advisor-add-watchlist-btn"
                    onClick={() => void handleAddToWatchlist()}
                    className="inline-flex items-center gap-1 rounded border border-[#2A3142] bg-[#0B0F17] px-2.5 py-1 text-[11px] font-semibold text-slate-200 hover:border-cyan-400"
                  >
                    <BookmarkPlus className="h-3 w-3" />
                    Add to Watchlist
                  </button>
                </div>
              </div>

              <div className="tabular-mono grid grid-cols-2 gap-2 sm:grid-cols-4">
                <div className="rounded border border-[#1E2430] bg-[#0B0F17] p-2.5">
                  <div className="font-sans text-[10px] text-slate-400">Entry / Break</div>
                  <div className="mt-0.5 text-sm font-bold text-white">
                    {activeEval.action_plan.entry_price !== null
                      ? `₹${formatNum(activeEval.action_plan.entry_price)}`
                      : "—"}
                  </div>
                </div>
                <div className="rounded border border-[#1E2430] bg-[#0B0F17] p-2.5">
                  <div className="font-sans text-[10px] text-slate-400">Stop-Loss</div>
                  <div className="mt-0.5 text-sm font-bold text-rose-300">
                    {activeEval.action_plan.stop_loss !== null
                      ? `₹${formatNum(activeEval.action_plan.stop_loss)}`
                      : "—"}
                    {activeEval.action_plan.sl_pct !== null && (
                      <span className="ml-1 text-[10px] font-normal text-slate-400">
                        ({activeEval.action_plan.sl_pct.toFixed(2)}%)
                      </span>
                    )}
                  </div>
                </div>
                <div className="rounded border border-[#1E2430] bg-[#0B0F17] p-2.5">
                  <div className="font-sans text-[10px] text-slate-400">
                    Lot 1 Target ({activeEval.action_plan.lot1_rr?.toFixed(1) ?? "—"}R)
                  </div>
                  <div className="mt-0.5 text-sm font-bold text-emerald-300">
                    {activeEval.action_plan.lot1_target !== null
                      ? `₹${formatNum(activeEval.action_plan.lot1_target)}`
                      : "—"}
                  </div>
                </div>
                <div className="rounded border border-[#1E2430] bg-[#0B0F17] p-2.5">
                  <div className="font-sans text-[10px] text-slate-400">Qty / Lots</div>
                  <div className="mt-0.5 text-sm font-bold text-cyan-300">
                    {activeEval.action_plan.recommended_qty}
                    {activeEval.action_plan.recommended_lots !== null && (
                      <span className="ml-1 text-[10px] font-normal text-slate-400">
                        ({activeEval.action_plan.recommended_lots} lot)
                      </span>
                    )}
                  </div>
                </div>
              </div>

              <div className="grid grid-cols-1 gap-2 text-[11px] text-slate-300 sm:grid-cols-2">
                <div className="rounded border border-[#1E2430] bg-[#080C14] px-3 py-2">
                  <strong className="text-slate-200">Lot 2 Runner Trail:</strong>{" "}
                  {activeEval.action_plan.lot2_trail_rule}
                </div>
                <div className="rounded border border-[#1E2430] bg-[#080C14] px-3 py-2 tabular-mono">
                  <strong className="font-sans text-slate-200">Sizing:</strong>{" "}
                  {activeEval.action_plan.sizing_note}
                  {activeEval.action_plan.position_notional_inr !== null && (
                    <span className="ml-1 text-slate-400">
                      • Notional {formatInr(activeEval.action_plan.position_notional_inr, 0)}
                    </span>
                  )}
                </div>
              </div>
            </div>

            {/* 3. Universal RSI(14) Divergence Priority Card */}
            <div className="bento-card space-y-2.5 p-4" data-testid="advisor-divergence-card">
              <div className="flex items-center justify-between">
                <h2 className="text-xs font-semibold uppercase tracking-wide text-slate-300">
                  RSI(14) Divergence Priority
                </h2>
                <span
                  className={`tabular-mono rounded border px-2 py-0.5 text-xs font-bold ${divBadgeStyle(
                    activeEval.divergence.divergence_priority,
                  )}`}
                >
                  {activeEval.divergence.divergence_priority > 0 ? "+" : ""}
                  {activeEval.divergence.divergence_priority}
                </span>
              </div>
              <div className="flex flex-wrap gap-1.5 tabular-mono text-[11px]">
                <span className="rounded border border-[#2A3142] bg-[#0B0F17] px-2 py-0.5 text-slate-200">
                  {activeEval.divergence.htf_label}:{" "}
                  <strong>{activeEval.divergence.htf_div}</strong>
                </span>
                <span className="rounded border border-[#2A3142] bg-[#0B0F17] px-2 py-0.5 text-slate-200">
                  {activeEval.divergence.ltf_label}:{" "}
                  <strong>{activeEval.divergence.ltf_div}</strong>
                </span>
              </div>
              <div className="text-[11px] font-semibold text-cyan-200">
                {activeEval.divergence.divergence_suggestion}
              </div>
              <p className="text-[11px] leading-relaxed text-slate-300">
                {activeEval.divergence.divergence_note}
              </p>
              {activeEval.divergence.is_opposing && (
                <div className="flex items-center gap-1.5 rounded border border-amber-500/35 bg-amber-950/25 px-2 py-1 text-[10px] text-amber-200">
                  <AlertTriangle className="h-3.5 w-3.5 shrink-0" />
                  Opposing divergence active — tighten risk or wait.
                </div>
              )}
            </div>
          </div>

          {/* 3b. V2.7 CASH vs. F&O Option Trade Suggester */}
          {result.trade_suggester && (() => {
            const sg = result.trade_suggester;
            const srcBadge = sourceBadgeMeta(sg.price_source);
            const vehicleLabel =
              sg.recommended_vehicle === "OPTION_ATM"
                ? `RECOMMENDED: ATM ${sg.option_type}`
                : sg.recommended_vehicle === "OPTION_1OTM"
                  ? `RECOMMENDED: 1-OTM ${sg.option_type}`
                  : sg.recommended_vehicle === "CASH_EQUITY"
                    ? "PREFER CASH"
                    : "SKIP";
            const vehicleCls =
              sg.recommended_vehicle === "SKIP"
                ? "border-rose-500/45 bg-rose-500/15 text-rose-200"
                : sg.recommended_vehicle === "CASH_EQUITY"
                  ? "border-cyan-500/45 bg-cyan-500/15 text-cyan-200"
                  : "border-emerald-500/45 bg-emerald-500/15 text-emerald-200";
            return (
              <div
                className="bento-card space-y-3 p-4"
                data-testid="advisor-trade-suggester"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex flex-wrap items-center gap-2">
                    <h2 className="text-xs font-semibold uppercase tracking-wide text-slate-200">
                      CASH vs. F&amp;O Option Trade Suggester
                    </h2>
                    <span
                      data-testid="suggester-vehicle-pill"
                      className={`rounded border px-2 py-0.5 text-[10px] font-bold ${vehicleCls}`}
                    >
                      {vehicleLabel}
                    </span>
                    <span
                      data-testid="suggester-source-badge"
                      className={`rounded border px-2 py-0.5 text-[10px] font-bold ${srcBadge.cls}`}
                    >
                      {srcBadge.label}
                      {sg.snapshot_date ? ` • ${sg.snapshot_date}` : ""}
                    </span>
                    {sg.historical_iv_context && (() => {
                      const hiv = sg.historical_iv_context;
                      const cls =
                        hiv.iv_regime === "CHEAP"
                          ? "border-emerald-500/45 bg-emerald-500/15 text-emerald-200"
                          : hiv.iv_regime === "EXPENSIVE"
                            ? "border-amber-500/50 bg-amber-500/20 text-amber-200"
                            : "border-slate-500/45 bg-slate-700/35 text-slate-200";
                      return (
                        <span
                          data-testid="suggester-iv-regime-badge"
                          title={`IVR ${hiv.iv_rank}% • Range ${hiv.iv_min_pct}%–${hiv.iv_max_pct}% (${hiv.sample_days}d, median ${hiv.iv_median_pct}%)`}
                          className={`rounded border px-2 py-0.5 text-[10px] font-bold tabular-mono ${cls}`}
                        >
                          IV {hiv.iv_regime} (IVP {Math.round(hiv.iv_percentile)}%)
                        </span>
                      );
                    })()}
                  </div>
                  <div className="flex flex-wrap items-center gap-2 text-[11px]">
                    <label className="inline-flex items-center gap-1 text-slate-400">
                      Lots
                      <select
                        aria-label="Option Lots"
                        data-testid="suggester-lots-select"
                        value={optionLots}
                        onChange={(e) => {
                          const v = Number(e.target.value);
                          setOptionLots(v);
                          void runEvaluation({ optionLots: v });
                        }}
                        className="rounded border border-[#2A3142] bg-[#0B0F17] px-1.5 py-0.5 tabular-mono text-white"
                      >
                        <option value={1}>1</option>
                        <option value={2}>2</option>
                        <option value={3}>3</option>
                        <option value={4}>4</option>
                        <option value={5}>5</option>
                      </select>
                    </label>
                    <label className="inline-flex items-center gap-1 text-slate-400">
                      Expiry
                      <select
                        aria-label="Expiry Preference"
                        data-testid="suggester-expiry-select"
                        value={expiryPref}
                        onChange={(e) => {
                          const v = e.target.value as ExpiryPreference;
                          setExpiryPref(v);
                          void runEvaluation({ expiryPref: v });
                        }}
                        className="rounded border border-[#2A3142] bg-[#0B0F17] px-1.5 py-0.5 text-white"
                      >
                        <option value="auto">Auto (&gt;7 DTE)</option>
                        <option value="current_month">Current</option>
                        <option value="next_month">Next</option>
                      </select>
                    </label>
                    <button
                      type="button"
                      disabled={syncingOptions}
                      data-testid="suggester-refresh-eod-btn"
                      onClick={() => void handleRefreshOptionsSnapshot()}
                      className="inline-flex items-center gap-1 rounded border border-[#2A3142] bg-[#0B0F17] px-2 py-1 text-[10px] font-semibold text-cyan-300 hover:border-cyan-400 disabled:opacity-60"
                    >
                      <RefreshCw
                        className={`h-3 w-3 ${syncingOptions ? "animate-spin" : ""}`}
                      />
                      {syncingOptions ? "Syncing…" : "Refresh EOD Options (2s)"}
                    </button>
                  </div>
                </div>

                <p className="text-[11px] text-slate-300">{sg.recommendation_reason}</p>
                {sg.historical_iv_context?.iv_regime === "EXPENSIVE" && (
                  <div
                    data-testid="suggester-iv-expensive-warning"
                    className="flex items-center gap-1.5 rounded border border-amber-500/40 bg-amber-950/25 px-2.5 py-1 text-[10px] text-amber-200"
                  >
                    <AlertTriangle className="h-3.5 w-3.5 shrink-0" />
                    <span>
                      High IV (IVP {Math.round(sg.historical_iv_context.iv_percentile)}%, IVR{" "}
                      {Math.round(sg.historical_iv_context.iv_rank)}%) — consider 1-OTM or CASH to
                      reduce vega/crush risk.
                    </span>
                  </div>
                )}
                {optionsSyncMsg && (
                  <p className="text-[10px] text-cyan-300">{optionsSyncMsg}</p>
                )}

                <div className="grid grid-cols-1 gap-3 lg:grid-cols-3">
                  {/* CASH Equity Card */}
                  <div
                    data-testid="suggester-card-cash"
                    className={`flex flex-col gap-2 rounded-lg border p-3 text-xs ${
                      sg.recommended_vehicle === "CASH_EQUITY"
                        ? "border-cyan-400/60 bg-cyan-950/20"
                        : "border-[#1E2430] bg-[#0B0F17]"
                    }`}
                  >
                    <div className="flex items-start justify-between">
                      <div>
                        <div className="text-[10px] font-semibold uppercase tracking-wide text-slate-400">
                          CASH Equity (CNC)
                        </div>
                        <div className="tabular-mono mt-0.5 font-semibold text-white">
                          {sg.symbol} • {sg.cash?.shares ?? 0} shares
                        </div>
                      </div>
                      {sg.recommended_vehicle === "CASH_EQUITY" && (
                        <span className="rounded bg-cyan-500/20 px-1.5 py-0.5 text-[9px] font-bold text-cyan-200">
                          RECOMMENDED
                        </span>
                      )}
                    </div>
                    {sg.cash ? (
                      <div className="grid grid-cols-2 gap-2 border-t border-[#1E2430] pt-2 tabular-mono text-[11px]">
                        <div>
                          <div className="text-[10px] text-slate-400">Entry / SL</div>
                          <div className="text-slate-100">
                            ₹{formatNum(sg.cash.entry_price)} /{" "}
                            <span className="text-rose-300">₹{formatNum(sg.cash.stop_loss)}</span>
                          </div>
                        </div>
                        <div>
                          <div className="text-[10px] text-slate-400">Target 1 (2R)</div>
                          <div className="text-emerald-300">₹{formatNum(sg.cash.target_1)}</div>
                        </div>
                        <div>
                          <div className="text-[10px] text-slate-400">Capital Required</div>
                          <div className="font-semibold text-white">
                            {formatInr(sg.cash.capital_required_inr, 0)}
                          </div>
                        </div>
                        <div>
                          <div className="text-[10px] text-slate-400">Net 1R Risk</div>
                          <div className="text-rose-300">
                            {formatInr(sg.cash.net_1r_risk_inr, 0)}
                          </div>
                        </div>
                        <div className="col-span-2 text-[10px] text-slate-400">
                          Risk/sh ₹{formatNum(sg.cash.risk_per_share)} • Est. Charges{" "}
                          {formatInr(sg.cash.est_charges_inr, 0)}
                        </div>
                      </div>
                    ) : (
                      <p className="text-[11px] text-slate-400">
                        Spot levels unavailable for CASH sizing.
                      </p>
                    )}
                  </div>

                  {/* ATM Option Card */}
                  {sg.atm_option ? (
                    <OptionStrikeCard
                      card={sg.atm_option}
                      recommended={sg.recommended_vehicle === "OPTION_ATM"}
                      testId="suggester-card-atm"
                    />
                  ) : (
                    <div className="flex items-center justify-center rounded-lg border border-dashed border-[#1E2430] bg-[#0B0F17] p-4 text-center text-[11px] text-slate-400">
                      No ATM {sg.option_type} contract available for {sg.symbol}.
                    </div>
                  )}

                  {/* 1-OTM Option Card */}
                  {sg.otm_option ? (
                    <OptionStrikeCard
                      card={sg.otm_option}
                      recommended={sg.recommended_vehicle === "OPTION_1OTM"}
                      testId="suggester-card-otm"
                    />
                  ) : (
                    <div className="flex items-center justify-center rounded-lg border border-dashed border-[#1E2430] bg-[#0B0F17] p-4 text-center text-[11px] text-slate-400">
                      No 1-OTM {sg.option_type} contract available for {sg.symbol}.
                    </div>
                  )}
                </div>

                <p className="text-[10px] text-slate-400">
                  Stop-loss is Spot-triggered; option SL price is IV-projected. Option sell STT
                  uses the active schedule in{" "}
                  <code className="text-slate-300">config/cost_schedules.yaml</code> (
                  {((sg.stt_sell_pct_used ?? 0.0015) * 100).toFixed(2)}%).
                </p>
              </div>
            );
          })()}

          {/* 4. Rule-by-Rule Audit Table */}
          <div className="bento-card overflow-x-auto p-4" data-testid="advisor-rules-table">
            <h2 className="mb-2 text-xs font-semibold uppercase tracking-wide text-slate-300">
              Strategy Rule-by-Rule Audit ({effectiveStrategyLabel})
            </h2>
            <table className="w-full text-left text-xs">
              <thead className="border-b border-[#1E2430] text-[10px] uppercase text-slate-400">
                <tr>
                  <th className="py-1.5 pr-3">Rule</th>
                  <th className="py-1.5 pr-3">Status</th>
                  <th className="py-1.5 pr-3">Observed Value</th>
                  <th className="py-1.5">Reason</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[#1E2430]/70">
                {activeEval.rule_checks.map((rc) => (
                  <tr key={rc.rule_id}>
                    <td className="py-2 pr-3 font-medium text-slate-100">{rc.rule_name}</td>
                    <td className="py-2 pr-3">
                      <span
                        className={`rounded border px-1.5 py-0.5 text-[10px] font-bold ${rulePillStyle(
                          rc.status,
                        )}`}
                      >
                        {rc.status}
                      </span>
                    </td>
                    <td className="tabular-mono py-2 pr-3 text-[11px] text-cyan-200">
                      {rc.observed_value}
                    </td>
                    <td className="py-2 text-[11px] text-slate-300">{rc.reason}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </div>
  );
}
