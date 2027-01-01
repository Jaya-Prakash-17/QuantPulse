import { Suspense, lazy, useCallback, useEffect, useMemo, useRef, useState } from "react";

import { ApiError, QuantPulseApiClient } from "./api/client";
import { AppShell } from "./components/AppShell";
import { ChartInspector } from "./components/ChartInspector";
import { CommandPalette } from "./components/CommandPalette";
import { FxCatalogDrawer } from "./components/FxCatalogDrawer";
import { OperationalBanners } from "./components/OperationalBanners";
import { QuickRiskCalculatorModal } from "./components/QuickRiskCalculatorModal";
import { ScreenerDashboard } from "./components/ScreenerDashboard";
import { useQuantPulseWs } from "./hooks/useQuantPulseWs";
import { useQuantStore } from "./store/useQuantStore";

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
const StrategiesCatalogPage = lazy(async () => {
  const mod = await import("./components/StrategiesCatalogPage");
  return { default: mod.StrategiesCatalogPage };
});
const SetupAdvisor = lazy(async () => {
  const mod = await import("./components/SetupAdvisor");
  return { default: mod.SetupAdvisor };
});
import type {
  CircuitState,
  ScreenerSignalRow,
  SystemHealthResponse,
} from "./types/api";

const STRATEGY_DISPLAY_NAMES: Record<string, string> = {
  ALL_STRATEGIES: "ALL-Strategies (Default Presets)",
  sahil_5param: "MASTER 5-Param MTF",
  master_mtf_custom: "MASTER MTF (Custom)",
  gfs_standard: "GFS Standard (RSI 40)",
  gfs_advance: "GFS Advance (RSI 60)",
  adx_3atr_swing: "ADX + 3xATR Swing",
  mod_bb_pullback: "Mod BB (20, 1.0 SD)",
  range_retest: "Range Breakout Retest",
  ema_score_leader: "3-TF EMA Score (0-3)",
};

interface AppProps {
  apiClient?: QuantPulseApiClient;
}

export function App({ apiClient }: AppProps) {
  const api = useMemo(() => apiClient ?? new QuantPulseApiClient(), [apiClient]);

  const [csrfToken, setCsrfToken] = useState<string | null>(null);
  const [executionMode, setExecutionMode] = useState<string>("PAPER_ONLY");
  const [sessionError, setSessionError] = useState<string | null>(null);

  const {
    activeScreen,
    setActiveScreen,
    strategyKey,
    styleProfile,
    setStyleProfile,
    exchange,
    setExchange,
    segment,
    setSegment,
    inspectedSymbol,
    setInspectedSymbol,
    inspectedSignal,
    screenerSignals,
    openChartFromScreener,
    backToScreener,
    stepInspectedSignal,
    commandPaletteOpen,
    setCommandPaletteOpen,
    fxDrawerOpen,
    setFxDrawerOpen,
    quickCalcOpen,
    quickCalcDraft,
    openQuickCalc,
    closeQuickCalc,
  } = useQuantStore();

  const [optionsRegimeAlert, setOptionsRegimeAlert] =
    useState<ScreenerSignalRow["options_regime_alert"]>(null);

  const [health, setHealth] = useState<SystemHealthResponse | null>(null);
  const [circuitState, setCircuitState] = useState<CircuitState | null>(null);
  const [lossStreak, setLossStreak] = useState<number>(0);
  const [accountCapital, setAccountCapital] = useState<number | null>(null);
  const refreshTelemetryRef = useRef<() => void>(() => {});
  const telemetryInFlightRef = useRef<boolean>(false);

  useEffect(() => {
    const onGlobalKeyDown = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setCommandPaletteOpen(!commandPaletteOpen);
      }
      if (e.altKey && e.key.toLowerCase() === "c") {
        e.preventDefault();
        if (quickCalcOpen) {
          closeQuickCalc();
        } else {
          openQuickCalc(
            inspectedSignal
              ? {
                  symbol: inspectedSignal.symbol,
                  segment: inspectedSignal.segment,
                  direction: inspectedSignal.direction,
                  entryPrice: inspectedSignal.entry_price,
                  stopLoss: inspectedSignal.stop_loss,
                  lotSize: inspectedSignal.lot_size ?? null,
                  entryTimeIst: inspectedSignal.trigger_time_ist ?? null,
                }
              : { symbol: inspectedSymbol, segment },
          );
        }
      }
    };
    window.addEventListener("keydown", onGlobalKeyDown);
    return () => window.removeEventListener("keydown", onGlobalKeyDown);
  }, [
    commandPaletteOpen,
    setCommandPaletteOpen,
    quickCalcOpen,
    openQuickCalc,
    closeQuickCalc,
    inspectedSignal,
    inspectedSymbol,
    segment,
  ]);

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

  const wsState = useQuantPulseWs(csrfToken, bootstrapSession);

  useEffect(() => {
    void bootstrapSession();
  }, [bootstrapSession]);

  // Poll health telemetry & risk circuit-breaker state for active (strategy, style)
  // Visibility-aware & non-overlapping so hidden tabs and slow responses don't pile up.
  useEffect(() => {
    let cancelled = false;

    const refreshTelemetryAndRisk = () => {
      if (document.visibilityState === "hidden" || telemetryInFlightRef.current) {
        return;
      }
      telemetryInFlightRef.current = true;
      void Promise.allSettled([
        api.fetchHealth(),
        api.fetchRiskState({
          strategyKey: "sahil_5param",
          styleProfile,
        }),
      ])
        .then(([healthRes, riskRes]) => {
          if (cancelled) return;
          if (healthRes.status === "fulfilled") {
            setHealth(healthRes.value);
          }
          if (riskRes.status === "fulfilled") {
            setCircuitState(riskRes.value.state.circuit_state);
            setLossStreak(riskRes.value.state.current_loss_streak);
            if (
              typeof riskRes.value.state.total_capital === "number" &&
              riskRes.value.state.total_capital > 0
            ) {
              setAccountCapital(riskRes.value.state.total_capital);
            }
          }
        })
        .finally(() => {
          if (!cancelled) telemetryInFlightRef.current = false;
        });
    };

    const onVisibilityChange = () => {
      if (document.visibilityState === "visible") {
        refreshTelemetryAndRisk();
      }
    };

    refreshTelemetryRef.current = refreshTelemetryAndRisk;
    refreshTelemetryAndRisk();
    const timer = window.setInterval(refreshTelemetryAndRisk, 15_000);
    document.addEventListener("visibilitychange", onVisibilityChange);
    return () => {
      cancelled = true;
      telemetryInFlightRef.current = false;
      refreshTelemetryRef.current = () => {};
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", onVisibilityChange);
    };
  }, [api, styleProfile]);

  const handleInspectSymbol = useCallback(
    (symbol: string, row?: ScreenerSignalRow) => {
      openChartFromScreener(symbol, row ?? null);
    },
    [openChartFromScreener],
  );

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
      brokerConnected={Boolean(health?.broker_connected)}
      circuitState={circuitState}
      health={health}
      strategyLabel={STRATEGY_DISPLAY_NAMES[strategyKey] ?? strategyKey}
      onSelectScreen={setActiveScreen}
      onSelectStyle={setStyleProfile}
      onSelectExchange={setExchange}
      onSelectSegment={setSegment}
      onOpenCommandPalette={() => setCommandPaletteOpen(true)}
      onOpenQuickCalc={() =>
        openQuickCalc(
          inspectedSignal
            ? {
                symbol: inspectedSignal.symbol,
                segment: inspectedSignal.segment,
                direction: inspectedSignal.direction,
                entryPrice: inspectedSignal.entry_price,
                stopLoss: inspectedSignal.stop_loss,
                lotSize: inspectedSignal.lot_size ?? null,
                entryTimeIst: inspectedSignal.trigger_time_ist ?? null,
              }
            : { symbol: inspectedSymbol, segment },
        )
      }
      banners={
        <OperationalBanners
          wsConnected={wsState.wsConnected}
          isFeedStale={wsState.isFeedStale}
          brokerConnected={Boolean(health?.broker_connected)}
          lastSyncedDate={health?.last_synced_bar_date ?? null}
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
          brokerConnected={Boolean(health?.broker_connected)}
          circuitState={circuitState}
          latestTicks={wsState.latestTicks}
          onSelectStyle={setStyleProfile}
          onInspectSymbol={handleInspectSymbol}
          onOptionsAlertChange={setOptionsRegimeAlert}
          onDataSynced={() => refreshTelemetryRef.current()}
        />
      )}

      {activeScreen === "advisor" && (
        <Suspense fallback={<div className="bento-card h-64 animate-pulse p-4" aria-busy="true" />}>
          <SetupAdvisor
            api={api}
            exchange={exchange}
            defaultSegment={segment}
            defaultStyle={styleProfile}
          />
        </Suspense>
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
          totalCapital={accountCapital}
          latestTick={wsState.latestTicks[inspectedSymbol]}
          preservedCount={screenerSignals.length}
          onBackToScreener={backToScreener}
          onSymbolChange={(sym) => setInspectedSymbol(sym, null)}
          onStepSymbol={stepInspectedSignal}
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

      {activeScreen === "strategies" && (
        <Suspense fallback={<div className="bento-card h-64 animate-pulse p-4" aria-busy="true" />}>
          <StrategiesCatalogPage api={api} />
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

      <FxCatalogDrawer
        api={api}
        open={fxDrawerOpen}
        onClose={() => setFxDrawerOpen(false)}
        onOpenStrategiesTab={() => setActiveScreen("strategies")}
      />

      <CommandPalette
        api={api}
        open={commandPaletteOpen}
        onOpenChange={setCommandPaletteOpen}
        onRunBacktestSymbol={(sym) => {
          setInspectedSymbol(sym, null);
          setActiveScreen("backtest");
        }}
      />

      <QuickRiskCalculatorModal
        open={quickCalcOpen}
        api={api}
        styleProfile={styleProfile}
        draft={quickCalcDraft}
        onClose={closeQuickCalc}
      />
    </AppShell>
  );
}

export default App;
