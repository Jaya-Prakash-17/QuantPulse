import { Suspense, lazy, useCallback, useEffect, useMemo, useState } from "react";

import { ApiError, QuantPulseApiClient } from "./api/client";
import { AppShell } from "./components/AppShell";
import { ChartInspector } from "./components/ChartInspector";
import { OperationalBanners } from "./components/OperationalBanners";
import { ScreenerDashboard } from "./components/ScreenerDashboard";
import { DEFAULT_SCAN_SYMBOLS } from "./constants/styles";
import { useQuantPulseWs } from "./hooks/useQuantPulseWs";

const BacktestLab = lazy(async () => {
  const mod = await import("./components/BacktestLab");
  return { default: mod.BacktestLab };
});
const RiskJournalScreen = lazy(async () => {
  const mod = await import("./components/RiskJournalScreen");
  return { default: mod.RiskJournalScreen };
});
const DataLakeHealthScreen = lazy(async () => {
  const mod = await import("./components/DataLakeHealthScreen");
  return { default: mod.DataLakeHealthScreen };
});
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

  // Poll health telemetry & risk circuit-breaker state for active (strategy, style)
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

  const handleRiskStateChange = useCallback((state: CircuitState, streak: number) => {
    setCircuitState(state);
    setLossStreak(streak);
  }, []);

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

      {activeScreen === "backtest" && (
        <Suspense fallback={<div className="bento-card h-64 animate-pulse p-4" aria-busy="true" />}>
          <BacktestLab
            api={api}
            exchange={exchange}
            segment={segment}
            styleProfile={styleProfile}
            initialSymbol={inspectedSymbol}
          />
        </Suspense>
      )}

      {activeScreen === "risk_journal" && (
        <Suspense fallback={<div className="bento-card h-64 animate-pulse p-4" aria-busy="true" />}>
          <RiskJournalScreen
            api={api}
            styleProfile={styleProfile}
            onRiskStateChange={handleRiskStateChange}
          />
        </Suspense>
      )}

      {activeScreen === "datalake" && (
        <Suspense fallback={<div className="bento-card h-64 animate-pulse p-4" aria-busy="true" />}>
          <DataLakeHealthScreen
            api={api}
            wsConnected={wsState.wsConnected}
            isFeedStale={wsState.isFeedStale}
            onHealthUpdate={setHealth}
          />
        </Suspense>
      )}
    </AppShell>
  );
}

export default App;
