import { AlertTriangle, ShieldAlert, WifiOff } from "lucide-react";

import type { CircuitState, OptionsRegimeAlertPayload } from "../types/api";

interface OperationalBannersProps {
  wsConnected: boolean;
  isFeedStale: boolean;
  brokerConnected?: boolean;
  lastSyncedDate?: string | null;
  circuitState: CircuitState | null;
  lossStreak?: number;
  sessionError: string | null;
  optionsRegimeAlert?: OptionsRegimeAlertPayload | null;
  onRetrySession?: () => void;
}

export function OperationalBanners({
  wsConnected,
  isFeedStale,
  brokerConnected = false,
  lastSyncedDate = null,
  circuitState,
  lossStreak,
  sessionError,
  optionsRegimeAlert,
  onRetrySession,
}: OperationalBannersProps) {
  const showEodMode = !brokerConnected;
  const showFeedStale = brokerConnected && wsConnected && isFeedStale;
  const showFeedBanner = showEodMode || showFeedStale || (brokerConnected && !wsConnected);
  const showQuitBanner = circuitState === "QUIT";
  const showReactBanner = circuitState === "REACT";

  if (!showFeedBanner && !showQuitBanner && !showReactBanner && !sessionError && !optionsRegimeAlert) {
    return null;
  }

  return (
    <div className="space-y-2" aria-live="polite">
      {sessionError && (
        <div
          role="alert"
          className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-red-500/40 bg-red-950/50 px-4 py-2.5 text-sm text-red-100"
        >
          <div className="flex items-center gap-2.5">
            <AlertTriangle className="h-4 w-4 shrink-0 text-red-400" aria-hidden="true" />
            <span>
              <strong>API Connection Error:</strong> {sessionError}
            </span>
          </div>
          {onRetrySession && (
            <button
              type="button"
              onClick={onRetrySession}
              className="rounded-md border border-red-400/50 bg-red-900/60 px-3 py-1 text-xs font-semibold text-red-100 hover:bg-red-800/70"
            >
              Retry Session
            </button>
          )}
        </div>
      )}

      {showQuitBanner && (
        <div
          role="alert"
          data-testid="quit-lock-banner"
          className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-[#EF4444]/60 bg-[#EF4444]/15 px-4 py-2.5 text-sm text-red-100"
        >
          <div className="flex items-center gap-2.5">
            <ShieldAlert className="h-4 w-4 shrink-0 text-[#EF4444]" aria-hidden="true" />
            <span>
              <span className="mr-2 rounded bg-[#EF4444] px-1.5 py-0.5 text-[11px] font-bold tracking-wide text-slate-950">
                QUIT LOCK (0.0R)
              </span>
              Risk Circuit Breaker hard lock active
              {typeof lossStreak === "number" ? ` (loss streak: ${lossStreak})` : ""}. All{" "}
              <strong>Stage Paper Trade</strong> actions are disabled until a CAPA unlock note is logged.
            </span>
          </div>
        </div>
      )}

      {showReactBanner && (
        <div
          role="status"
          className="flex items-center gap-2.5 rounded-lg border border-[#F97316]/50 bg-[#F97316]/12 px-4 py-2 text-xs text-orange-100"
        >
          <AlertTriangle className="h-4 w-4 shrink-0 text-[#F97316]" aria-hidden="true" />
          <span>
            <strong className="mr-1.5 text-[#F97316]">REACT STATE (0.5R):</strong>
            Half-risk sizing enforced until consecutive wins or CAPA review.
          </span>
        </div>
      )}

      {showFeedBanner &&
        (showEodMode ? (
          <div
            role="status"
            data-testid="feed-stale-banner"
            className="flex items-center justify-between gap-2.5 rounded-lg border border-[#1E2430] bg-[#111827] px-3.5 py-1.5 text-[11px] text-slate-300"
          >
            <div className="flex items-center gap-2">
              <span className="h-2 w-2 rounded-full bg-[#06B6D4]" aria-hidden="true" />
              <span data-testid="eod-mode-badge" className="font-semibold text-cyan-300">
                EOD Mode
                {lastSyncedDate ? ` • Last Synced: ${lastSyncedDate}` : " • Ready for Closed-Bar Analysis"}
              </span>
              <span className="text-slate-400">
                — Live WebSocket disabled; screening &amp; backtesting run on reconciled EOD/1H Parquet data.
              </span>
            </div>
          </div>
        ) : (
          <div
            role="status"
            data-testid="feed-stale-banner"
            className="flex items-center gap-2.5 rounded-lg border border-[#F59E0B]/50 bg-[#F59E0B]/12 px-4 py-2 text-xs text-amber-100"
          >
            <WifiOff className="h-4 w-4 shrink-0 text-[#F59E0B]" aria-hidden="true" />
            <span>
              <strong className="mr-1.5 text-[#F59E0B]">
                {showFeedStale ? "FEED STALE (>15s)" : "FEED RECONNECTING"}:
              </strong>
              PROVISIONAL live triggers paused until WebSocket `/ws/live` ticks resume; closed-bar analysis remains available.
            </span>
          </div>
        ))}

      {optionsRegimeAlert && (
        <div
          role="status"
          className="flex items-center gap-2.5 rounded-lg border border-[#06B6D4]/45 bg-[#06B6D4]/10 px-4 py-2 text-xs text-cyan-100"
        >
          <span className="rounded bg-[#06B6D4]/25 px-1.5 py-0.5 font-semibold text-[#06B6D4]">
            OPTIONS REGIME ALERT ONLY (DEC-06)
          </span>
          <span>{optionsRegimeAlert.banner_text}</span>
        </div>
      )}
    </div>
  );
}
