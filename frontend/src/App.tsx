import { useCallback, useEffect, useMemo, useState } from "react";

import { ApiError, QuantPulseApiClient } from "./api/client";
import { AppShell } from "./components/AppShell";
import { ChartInspector } from "./components/ChartInspector";
import { OperationalBanners } from "./components/OperationalBanners";
import { ScreenerDashboard } from "./components/ScreenerDashboard";
import { DEFAULT_SCAN_SYMBOLS } from "./constants/styles";
import { useQuantPulseWs } from "./hooks/useQuantPulseWs";
import type {
  CircuitState,
  Exchange,
  NavScreenId,
  ScreenerSignalRow,
  Segment,
  StyleProfile,
  SystemHealthResponse,
} from "./types/api";

interface AppProps {
  apiClient?: QuantPulseApiClient;
}

export function App({ apiClient }: AppProps) {
  const api = useMemo(() => apiClient ?? new QuantPulseApiClient(), [apiClient]);

  const [csrfToken, setCsrfToken] = useState<string | null>(null);
  const [executionMode, setExecutionMode] = useState<string>("PAPER_ONLY");
  const [sessionError, setSessionError] = useState<string | null>(null);

  const [activeScreen, setActiveScreen] = useState<NavScreenId>("screener");
  const [styleProfile, setStyleProfile] = useState<StyleProfile>("swing_core");
  const [exchange, setExchange] = useState<Exchange>("NSE");
  const [segment, setSegment] = useState<Segment>("CASH");

  const [inspectedSymbol, setInspectedSymbol] = useState<string>(DEFAULT_SCAN_SYMBOLS.CASH[0]);
  const [inspectedSignal, setInspectedSignal] = useState<ScreenerSignalRow | null>(null);
  const [optionsRegimeAlert, setOptionsRegimeAlert] =
    useState<ScreenerSignalRow["options_regime_alert"]>(null);

  const [health, setHealth] = useState<SystemHealthResponse | null>(null);
  const [circuitState, setCircuitState] = useState<CircuitState | null>(null);
  const [lossStreak, setLossStreak] = useState<number>(0);

  const wsState = useQuantPulseWs(csrfToken);

  const bootstrapSession = useCallback(async () => {
    setSessionError(null);
    try {
      const session = await api.ensureSession();
      setCsrfToken(session.csrf_token);
      setExecutionMode(session.execution_mode);
    } catch (err) {
      setSessionError(err instanceof ApiError ? err.detail : "Unable to reach QuantPulse API");
    }
  }, [api]);

  useEffect(() => {
    void bootstrapSession();
  }, [bootstrapSession]);

  // Load initial health telemetry & risk circuit-breaker state for active (strategy, style)
  useEffect(() => {
    let cancelled = false;

    const refreshTelemetryAndRisk = () => {
      api
        .fetchHealth()
        .then((res) => {
          if (!cancelled) setHealth(res);
        })
        .catch(() => {
          // Non-fatal background telemetry refresh
        });

      api
        .fetchRiskState({
          strategyKey: "sahil_5param",
          styleProfile,
        })
        .then((res) => {
          if (!cancelled) {
            setCircuitState(res.state.circuit_state);
            setLossStreak(res.state.current_loss_streak);
          }
        })
        .catch(() => {
          // Leave last known state cleanly
        });
    };

    refreshTelemetryAndRisk();
    const timer = window.setInterval(refreshTelemetryAndRisk, 15_000);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, [api, styleProfile]);

  const handleInspectSymbol = useCallback((symbol: string, row?: ScreenerSignalRow) => {
    setInspectedSymbol(symbol);
    setInspectedSignal(row ?? null);
    setActiveScreen("charts");
  }, []);

  const renderPhase9Preview = (title: string, phaseDescription: string) => (
    <div className="bento-card p-6" data-testid={`stub-${activeScreen}`}>
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[#1F2937] pb-3">
        <div>
          <h1 className="text-base font-semibold text-slate-100">{title}</h1>
          <p className="mt-1 text-xs text-slate-400">{phaseDescription}</p>
        </div>
        <span className="rounded border border-[#06B6D4]/40 bg-[#06B6D4]/12 px-2.5 py-1 text-xs font-semibold text-[#06B6D4]">
          Scheduled in Phase 9
        </span>
      </div>
      {health && (
        <div className="tabular-mono mt-4 grid grid-cols-2 gap-3 text-xs sm:grid-cols-4">
          <div className="rounded-lg border border-[#1F2937] bg-[#0B0F17] p-3">
            <div className="text-slate-400">Process RSS</div>
            <div className="mt-1 text-sm font-bold text-slate-100">
              {health.process_rss_mb} / {health.ram_target_mb} MB
            </div>
          </div>
          <div className="rounded-lg border border-[#1F2937] bg-[#0B0F17] p-3">
            <div className="text-slate-400">Data Lake Disk</div>
            <div className="mt-1 text-sm font-bold text-slate-100">
              {health.data_dir_used_mb} MB / {health.data_storage_cap_gb} GB
            </div>
          </div>
          <div className="rounded-lg border border-[#1F2937] bg-[#0B0F17] p-3">
            <div className="text-slate-400">Ticks Processed</div>
            <div className="mt-1 text-sm font-bold text-[#10B981]">{health.ticks_processed}</div>
          </div>
          <div className="rounded-lg border border-[#1F2937] bg-[#0B0F17] p-3">
            <div className="text-slate-400">Dropped Ticks</div>
            <div className="mt-1 text-sm font-bold text-slate-100">
              {health.dropped_overflow_ticks + health.dropped_out_of_order_ticks}
            </div>
          </div>
        </div>
      )}
    </div>
  );

  return (
    <AppShell
      activeScreen={activeScreen}
      styleProfile={styleProfile}
      exchange={exchange}
      segment={segment}
      executionMode={executionMode}
      wsConnected={wsState.wsConnected}
      isFeedStale={wsState.isFeedStale}
      circuitState={circuitState}
      health={health}
      onSelectScreen={setActiveScreen}
      onSelectStyle={setStyleProfile}
      onSelectExchange={setExchange}
      onSelectSegment={setSegment}
      banners={
        <OperationalBanners
          wsConnected={wsState.wsConnected}
          isFeedStale={wsState.isFeedStale}
          circuitState={circuitState}
          lossStreak={lossStreak}
          sessionError={sessionError}
          optionsRegimeAlert={optionsRegimeAlert}
          onRetrySession={bootstrapSession}
        />
      }
    >
      {activeScreen === "screener" && (
        <ScreenerDashboard
          api={api}
          exchange={exchange}
          segment={segment}
          styleProfile={styleProfile}
          isFeedStale={wsState.isFeedStale || !wsState.wsConnected}
          circuitState={circuitState}
          latestTicks={wsState.latestTicks}
          onSelectStyle={setStyleProfile}
          onInspectSymbol={handleInspectSymbol}
          onOptionsAlertChange={setOptionsRegimeAlert}
        />
      )}

      {activeScreen === "charts" && (
        <ChartInspector
          api={api}
          symbol={inspectedSymbol}
          exchange={exchange}
          segment={segment}
          styleProfile={styleProfile}
          selectedSignal={inspectedSignal}
          isFeedStale={wsState.isFeedStale || !wsState.wsConnected}
          circuitState={circuitState}
          latestTick={wsState.latestTicks[inspectedSymbol]}
          onBackToScreener={() => setActiveScreen("screener")}
          onSymbolChange={setInspectedSymbol}
        />
      )}

      {activeScreen === "backtest" &&
        renderPhase9Preview(
          "Backtest Lab & 10,000-Run Monte Carlo",
          "4-Tab TradingView report, April 1, 2026 cost drawer (0.05% Futures STT), and MC fan arrive in Phase 9.",
        )}

      {activeScreen === "risk_journal" &&
        renderPhase9Preview(
          "4-Stage Risk Circuit Breaker & Paper Journal",
          "13-Tier matrix, CAPA QUIT unlock modal, 4-sheet safe Excel export, and Groww CSV import arrive in Phase 9.",
        )}

      {activeScreen === "datalake" &&
        renderPhase9Preview(
          "Groww API Connection, Telemetry & Data Lake Health",
          "Groww OS Credential Manager form, DEC-07 polling toggle, and 2.0 GB storage cap slider arrive in Phase 9.",
        )}
    </AppShell>
  );
}

export default App;
