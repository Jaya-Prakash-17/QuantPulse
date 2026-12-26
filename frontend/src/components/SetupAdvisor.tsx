import { useEffect, useMemo, useState } from "react";
import {
  AlertTriangle,
  BookmarkPlus,
  Calculator,
  CheckCircle2,
  Clock,
  Compass,
  Loader2,
  Play,
  Send,
  XCircle,
} from "lucide-react";

import type { QuantPulseApiClient } from "../api/client";
import { ApiError } from "../api/client";
import { formatInr, formatIstDateTime, formatNum } from "../constants/styles";
import { useQuantStore } from "../store/useQuantStore";
import type {
  AdvisorDirectionEvaluation,
  AdvisorVerdict,
  Direction,
  Exchange,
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
  { key: "master_mtf_custom", label: "MASTER MTF (Custom)" },
  { key: "sahil_5param", label: "MASTER 5-Param MTF (V2.1)" },
  { key: "gfs_standard", label: "GFS Standard (RSI 40)" },
  { key: "gfs_advance", label: "GFS Advance (RSI 60)" },
  { key: "adx_3atr_swing", label: "ADX + 3xATR Swing" },
  { key: "mod_bb_pullback", label: "Mod BB (20, 1.0 SD)" },
  { key: "range_retest", label: "Range Breakout Retest" },
  { key: "ema_score_leader", label: "3-TF EMA Score (0–3)" },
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
  const [universeList, setUniverseList] = useState<string[]>([]);
  const [result, setResult] = useState<SetupEvaluateResponse | null>(null);
  const [activeDir, setActiveDir] = useState<Direction>("LONG");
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
  }) {
    const cleanSym = (overrides?.symbol ?? symbol).trim().toUpperCase();
    if (!cleanSym) return;
    const nextSeg = overrides?.segment ?? segment;
    const nextStrat = overrides?.strategyKey ?? strategyKey;
    const nextStyle = overrides?.styleProfile ?? styleProfile;
    const nextDir = overrides?.direction ?? direction;
    setLoading(true);
    setError(null);
    setWatchlistMsg(null);
    try {
      const cap = Math.max(10_000, Number.parseFloat(capitalStr) || 1_000_000);
      const res = await api.evaluateSetup({
        symbol: cleanSym,
        exchange,
        segment: nextSeg,
        strategy_key: nextStrat,
        style_profile: nextStyle,
        direction: nextDir,
        capital: cap,
        risk_capital_mode: riskMode,
      });
      setResult(res);
      if (res.recommended_direction === "SHORT") {
        setActiveDir("SHORT");
      } else if (res.evaluations.length > 0) {
        setActiveDir(res.evaluations[0].direction);
      }
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Setup evaluation failed");
    } finally {
      setLoading(false);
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

  const activeEval: AdvisorDirectionEvaluation | null = useMemo(() => {
    if (!result || result.evaluations.length === 0) return null;
    return (
      result.evaluations.find((ev) => ev.direction === activeDir) ?? result.evaluations[0]
    );
  }, [result, activeDir]);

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
          {/* Direction Tabs when BOTH evaluated */}
          {result.evaluations.length > 1 && (
            <div className="flex items-center gap-2">
              {result.evaluations.map((ev) => (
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
                <strong className="text-white">{result.recommended_direction}</strong>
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
                      {result.symbol} • {activeEval.direction} • {result.strategy_label}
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
                        strategy_key: result.strategy_key,
                        style_profile: styleProfile,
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

          {/* 4. Rule-by-Rule Audit Table */}
          <div className="bento-card overflow-x-auto p-4" data-testid="advisor-rules-table">
            <h2 className="mb-2 text-xs font-semibold uppercase tracking-wide text-slate-300">
              Strategy Rule-by-Rule Audit ({result.strategy_label})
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
