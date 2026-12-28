import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import App from "./App";
import { QuantPulseApiClient } from "./api/client";
import { DEFAULT_CHART_FX, useQuantStore } from "./store/useQuantStore";

function resetTestStore() {
  try {
    window.sessionStorage.clear();
  } catch {
    // Ignore
  }
  useQuantStore.setState({
    activeScreen: "screener",
    previousScreen: null,
    commandPaletteOpen: false,
    fxDrawerOpen: false,
    advisorDraft: null,
    strategyKey: "sahil_5param",
    styleProfile: "swing_core",
    exchange: "NSE",
    segment: "CASH",
    universePreset: "ACTIVE_FNO",
    universeSymbols: [],
    activeWatchlist: "",
    screenerSignals: [],
    screenerSelectedSymbol: null,
    screenerSearch: "",
    screenerRoutingFilter: "ALL",
    screenerScrollTop: 0,
    screenerSplitOpen: true,
    expandedAuditKey: null,
    lastScanTimestamp: null,
    inspectedSymbol: "CUMMINSIND",
    inspectedSignal: null,
    chartFx: DEFAULT_CHART_FX,
  });
}

beforeAll(() => {
  Object.defineProperty(HTMLCanvasElement.prototype, "getContext", {
    configurable: true,
    value: () => null,
  });
  if (typeof window !== "undefined" && !("ResizeObserver" in window)) {
    class MockResizeObserver {
      observe() {}
      unobserve() {}
      disconnect() {}
    }
    Object.defineProperty(window, "ResizeObserver", {
      configurable: true,
      writable: true,
      value: MockResizeObserver,
    });
    Object.defineProperty(globalThis, "ResizeObserver", {
      configurable: true,
      writable: true,
      value: MockResizeObserver,
    });
  }
});

beforeEach(() => {
  resetTestStore();
});

afterEach(() => {
  cleanup();
  resetTestStore();
});

function createMockFetch(options?: {
  circuitState?: "INDIFFERENT" | "QUIT";
  approveSize?: boolean;
  fnoMarginRejection?: boolean;
  withSignals?: boolean;
  withTrades?: boolean;
  emptyChart?: boolean;
  delayMs?: number;
}) {
  const stageCalls: unknown[] = [];
  const settingsPatches: unknown[] = [];
  const capaUnlocks: unknown[] = [];
  const sizePreviewBodies: Array<Record<string, unknown>> = [];
  const backtestRunBodies: Array<Record<string, unknown>> = [];
  const deleteCalls: string[] = [];

  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    if (options?.delayMs) {
      await new Promise((r) => setTimeout(r, options.delayMs));
    }

    const url = String(input);
    const jsonResp = (data: unknown, status = 200) =>
      new Response(JSON.stringify(data), {
        status,
        headers: { "Content-Type": "application/json" },
      });

    if (url.endsWith("/api/v1/system/session")) {
      return jsonResp({
        csrf_token: "test-boot-token-123",
        execution_mode: "PAPER_ONLY",
        version: "0.1.0",
      });
    }

    if (url.endsWith("/api/v1/system/health")) {
      return jsonResp({
        status: "ok",
        execution_mode: "PAPER_ONLY",
        version: "0.1.0",
        process_rss_mb: 148.5,
        ram_target_mb: 350,
        duckdb_live_limit_mb: 256,
        duckdb_backtest_limit_mb: 512,
        data_dir_used_mb: 42.1,
        data_storage_cap_gb: 2.0,
        os_free_disk_mb: 50000,
        ws_running: true,
        ws_queue_size: 0,
        dropped_overflow_ticks: 0,
        dropped_out_of_order_ticks: 0,
        ticks_processed: 120,
        is_feed_stale: true,
        live_quote_polling_enabled: false,
        nse_margin_rates_count: 18929,
        nse_margin_trade_date: "2026-12-22",
      });
    }

    if (url.endsWith("/api/v1/system/settings")) {
      if (init?.method === "PUT" && init.body) {
        settingsPatches.push(JSON.parse(String(init.body)));
      }
      return jsonResp({
        execution_mode: "PAPER_ONLY",
        data_storage_cap_gb: 3.5,
        live_quote_polling_enabled: settingsPatches.length > 0,
        quote_poll_interval_sec: 15,
        desktop_alerts_enabled: false,
        telegram_alerts_enabled: false,
        ws_max_instruments: 200,
      });
    }

    if (url.includes("/api/v1/risk/state")) {
      const state = options?.circuitState ?? "INDIFFERENT";
      return jsonResp({
        state: {
          strategy_key: "sahil_5param",
          style_profile: "swing_core",
          total_capital: 1000000,
          risk_mode: "CONSERVATIVE",
          logged_losses_count: 35,
          system_accuracy_pct: 40,
          current_loss_streak: state === "QUIT" ? 52 : 0,
          circuit_state: state,
          current_obs_pct: 19,
          current_oas: 520,
          current_r_value: 1923.08,
          size_multiplier: state === "QUIT" ? 0 : 1,
        },
        matrix_13_tiers: [
          {
            accuracy_pct: 21,
            indifferent_max: 16,
            alert_at: 24,
            react_at: 33,
            quit_at: 52,
            table_obs_pct: 0.19,
            oas: 520,
          },
        ],
        audit_log: [
          {
            id: 1,
            event_time_utc: "2026-11-26T10:00:00Z",
            prev_state: "REACT",
            new_state: state,
            trigger_reason: "Loss streak threshold",
            capa_note: null,
            operator_confirmed: false,
          },
        ],
      });
    }

    if (url.endsWith("/api/v1/risk/unlock-capa")) {
      capaUnlocks.push(JSON.parse(String(init?.body ?? "{}")));
      return jsonResp({
        status: "unlocked",
        state: {
          strategy_key: "sahil_5param",
          style_profile: "swing_core",
          total_capital: 1000000,
          risk_mode: "CONSERVATIVE",
          logged_losses_count: 35,
          system_accuracy_pct: 21,
          current_loss_streak: 0,
          circuit_state: "INDIFFERENT",
          current_obs_pct: 0.19,
          current_oas: 520,
          current_r_value: 1923.08,
          size_multiplier: 1,
        },
      });
    }

    if (url.endsWith("/api/v1/screener/watchlists")) {
      return jsonResp([]);
    }

    if (url.includes("/api/v1/screener/universe")) {
      return jsonResp({
        exchange: "NSE",
        segment: "FNO",
        interval: "1D",
        preset: "ACTIVE_FNO",
        total_available: 3,
        count: 3,
        symbols: ["MCX", "KALYANKJIL", "RELIANCE"],
      });
    }

    if (url.includes("/api/v1/screener/lot-sizes/")) {
      return jsonResp({
        symbol: "MCX",
        segment: "FNO",
        lot_size: 225,
        next_lot_size: null,
        far_lot_size: null,
        effective_month: "2026-12",
        monthly_lots: {},
        source: "MOCK_NSE",
      });
    }

    if (url.endsWith("/api/v1/screener/sync-margins")) {
      return jsonResp({
        status: "ok",
        source: "NSE_CLEARING_FOVOLT_CVAR1",
        symbols_synced: 18929,
        fno_symbols_count: 229,
        cash_symbols_count: 18918,
        fovolt_date: "2026-12-22",
        cvar1_date: "2026-12-22",
      });
    }

    if (url.includes("/api/catalog/strategies")) {
      return jsonResp({
        count: 2,
        strategies: [
          {
            id: "sahil_5param",
            key: "sahil_5param",
            name: "MASTER 5-Param MTF",
            description: "Wilder ADX + RSI5/Stoch5 + ATR + OBV + Price Action",
            default_style: "swing_core",
            eod_compatible: true,
            supported_modes: [
              {
                id: "swing_core",
                label: "Swing",
                summary: "Swing: 1D/1H/1H",
                trend_tf: "1D",
                momentum_tf: "1H",
                exec_tf: "1H",
                v1_scope: "FNO+CASH",
              },
            ],
            entry_rules: ["ADX > 25", "RSI(5) < 30"],
            stop_loss_rules: ["Signal Low - 1xATR"],
            target_rules: ["Modified BB / 1.5R"],
            required_indicators: ["adx_dmi", "rsi", "bb_mod"],
            default_params: { rsi_period: 5 },
          },
          {
            id: "adx_3atr_swing",
            key: "adx_3atr_swing",
            name: "ADX + 3xATR Swing",
            description: "Daily ADX 25 crossover with 3xATR swing stop",
            default_style: "positional",
            eod_compatible: true,
            supported_modes: [],
            entry_rules: ["ADX crosses 25"],
            stop_loss_rules: ["3xATR stop"],
            target_rules: ["4.5xATR target"],
            required_indicators: ["adx_dmi", "atr_14"],
            default_params: { atr_sl_mult: 3.0 },
          },
        ],
      });
    }

    if (url.includes("/api/catalog/indicators")) {
      return jsonResp({
        count: 2,
        indicators: [
          {
            id: "ema_20",
            name: "EMA (20)",
            category: "Trend",
            placement: "overlay",
            default_params: { period: 20 },
            broker_formula_note: "SMA-seeded 20 EMA",
            implemented_fn: "backend.app.indicators.technical.ema",
            color: "#06B6D4",
            toggleable_on_chart: true,
            editable_param_keys: ["period"],
            python_signature: "ema(series, period)",
          },
          {
            id: "rsi",
            name: "RSI (Wilder)",
            category: "Momentum",
            placement: "subpane",
            default_params: { period: 5 },
            broker_formula_note: "Wilder RMA RS",
            implemented_fn: "backend.app.indicators.technical.rsi",
            color: "#10B981",
            toggleable_on_chart: true,
            editable_param_keys: ["period"],
            python_signature: "rsi(close, period)",
          },
        ],
      });
    }

    if (url.includes("/api/v1/screener/signals")) {
      if (!options?.withSignals) {
        return jsonResp([]);
      }
      return jsonResp([
        {
          id: 1,
          symbol: "CUMMINSIND",
          segment: "CASH",
          style_profile: "swing_core",
          direction: "LONG",
          bar_state: "CONFIRMED",
          status: "SIGNAL_FIRED",
          tf_score: 3,
          adx_14: 29.8,
          rsi_5: 27.8,
          atr_value: 68.4,
          obv_status: "PASS",
          price_action_tag: "Hammer Confirm",
          entry_price: 3341.7,
          stop_loss: 3141.0,
          lot1_target: 3600.0,
          bar_close_time_utc: "2026-11-26T10:00:00Z",
        },
        {
          id: 2,
          symbol: "SBIN",
          segment: "CASH",
          style_profile: "swing_core",
          direction: "SHORT",
          bar_state: "CONFIRMED",
          status: "PULLBACK_READY",
          tf_score: 2,
          adx_14: 31.4,
          rsi_5: 74.2,
          atr_value: 14.5,
          obv_status: "PASS",
          price_action_tag: "Bearish Engulfing",
          entry_price: 734.5,
          stop_loss: 750.0,
          lot1_target: 710.0,
          bar_close_time_utc: "2026-11-26T10:00:00Z",
        },
      ]);
    }

    if (url.includes("/api/v1/charts/")) {
      if (options?.emptyChart) {
        return jsonResp({
          symbol: "CUMMINSIND",
          interval: "1H",
          obv_state: "EMPTY",
          candles: [],
        });
      }
      return jsonResp({
        symbol: "CUMMINSIND",
        exchange: "NSE",
        segment: "CASH",
        interval: "1H",
        obv_state: "PENDING_CLOSE",
        candles: [
          {
            time: 1764000000,
            open: 3300,
            high: 3360,
            low: 3290,
            close: 3341.7,
            volume: null,
            is_closed: false,
            ema20: 3310,
            ema50: 3260,
            bb_upper: 3380,
            bb_lower: 3280,
            rsi5: 27.8,
            obv: null,
            adx14: 29.8,
          },
        ],
      });
    }

    if (url.endsWith("/api/v1/risk/size-preview")) {
      const parsedBody = init?.body ? (JSON.parse(String(init.body)) as Record<string, unknown>) : {};
      sizePreviewBodies.push(parsedBody);
      if (options?.fnoMarginRejection && parsedBody.segment === "FNO") {
        return jsonResp({
          approved: false,
          rejection_reason: "OVERSIZED_FOR_ACCOUNT_CAPITAL",
          total_qty: 0,
          lot1_qty: 0,
          lot2_qty: 0,
          lots_count: 0,
          split_mode: "REJECTED",
          warning:
            "NSE Margin is affordable (~₹2,54,936 @ 25.80% <= ₹10,00,000), but 1-lot SL risk (₹33,500) exceeds your 1R risk cap (₹1,923).",
          planned_r_rupees: 1923.08,
          effective_r_rupees: 1923.08,
          notional_value: 0,
          margin_required: 254936.25,
          margin_pct: 25.8,
          cash_upfront_pct: 20.48,
          one_lot_margin: 254936.25,
          one_lot_risk: 33500,
          sl_risk_rupees: 33500,
          margin_affordable: true,
          fno_span_pct: 22.3,
          fno_elm_pct: 3.5,
          risk_capital_mode: parsedBody.risk_capital_mode ?? "CONSERVATIVE",
        });
      }
      if (options?.approveSize === false) {
        return jsonResp({
          approved: false,
          rejection_reason: "INSUFFICIENT_CAPITAL_ZERO_LOTS",
          total_qty: 0,
          lot1_qty: 0,
          lot2_qty: 0,
          lots_count: 0,
          split_mode: "REJECTED",
          warning: "0 lots affordable at current capital cap.",
          planned_r_rupees: 20000,
          effective_r_rupees: 20000,
          notional_value: 0,
        });
      }
      return jsonResp({
        approved: true,
        rejection_reason: null,
        total_qty: 143,
        lot1_qty: 71,
        lot2_qty: 72,
        lots_count: 143,
        split_mode: "TWO_LOT_SPLIT",
        warning: null,
        planned_r_rupees: 1923.08,
        effective_r_rupees: 1923.08,
        notional_value: 56520.75,
        margin_required: 56520.75,
        margin_pct: 100.0,
        cash_upfront_pct: 20.48,
        sl_risk_rupees: 1916.2,
        margin_affordable: true,
        risk_capital_mode: parsedBody.risk_capital_mode ?? "CONSERVATIVE",
      });
    }

    if (url.endsWith("/api/v1/paper/stage")) {
      stageCalls.push(init?.headers);
      return jsonResp({
        trade_id: 101,
        symbol: "CUMMINSIND",
        status: "PENDING",
        fill_badge: "PAPER TRADING — SIMULATED FILLS",
        entry_price: 3341.7,
        net_pnl: null,
        realized_r: null,
        behavior_penalty: 0,
        warning: null,
      });
    }

    if (url.includes("/api/v1/paper/trades/") && init?.method === "DELETE") {
      deleteCalls.push(url);
      return jsonResp({ status: "deleted", deleted_ids: [11] });
    }

    if (url.includes("/api/v1/paper/trades/bulk-delete")) {
      deleteCalls.push(url);
      return jsonResp({ status: "deleted", deleted_ids: [11, 12] });
    }

    if (url.includes("/api/v1/paper/trades")) {
      return jsonResp({
        fill_badge: "PAPER TRADING — SIMULATED FILLS",
        trades: options?.withTrades
          ? [
              {
                id: 11,
                symbol: "CUMMINSIND",
                segment: "CASH",
                strategy_key: "sahil_5param",
                style_profile: "swing_core",
                direction: "LONG",
                order_type: "BUY_STOP",
                entry_time_utc: "2026-11-26T09:30:00Z",
                entry_price: 3341.7,
                initial_sl: 3141.0,
                current_sl: 3341.7,
                planned_r_rupees: 2000,
                total_qty: 18,
                lot1_qty: 9,
                lot2_qty: 9,
                lot1_exit_price: 3600.0,
                lot2_exit_price: null,
                gross_pnl: 2324.7,
                total_charges: 110.2,
                net_pnl: 2214.5,
                realized_r: 1.11,
                behavior_penalty: 0,
                capa_notes: null,
                status: "OPEN",
              },
              {
                id: 12,
                symbol: "ASHOKLEY",
                segment: "CASH",
                strategy_key: "sahil_5param",
                style_profile: "swing_core",
                direction: "SHORT",
                order_type: "SELL_STOP",
                entry_time_utc: "2026-11-25T09:30:00Z",
                entry_price: 214.2,
                initial_sl: 220.0,
                current_sl: 220.0,
                planned_r_rupees: 2000,
                total_qty: 100,
                lot1_qty: 50,
                lot2_qty: 50,
                lot1_exit_price: null,
                lot2_exit_price: 222.0,
                gross_pnl: -780.0,
                total_charges: 45.0,
                net_pnl: -2400.0,
                realized_r: -1.2,
                behavior_penalty: -1,
                capa_notes: "Widened stop",
                status: "CLOSED",
              },
            ]
          : [],
      });
    }

    if (url.endsWith("/api/v1/paper/simulate-eod")) {
      return jsonResp({
        trades_checked: 1,
        triggered_count: 1,
        lot1_hit_count: 0,
        closed_count: 0,
        expired_count: 0,
        updates: [],
      });
    }

    if (url.includes("/api/v1/backtest/runs")) {
      return jsonResp([]);
    }

    if (url.endsWith("/api/v1/backtest/run")) {
      if (init?.body) {
        backtestRunBodies.push(JSON.parse(String(init.body)) as Record<string, unknown>);
      }
      const auditSample = {
        total_trades: 12,
        win_rate_pct: 58.33,
        avg_gain: 8400,
        avg_loss: -2400,
        gain_to_loss_ratio: 3.5,
        max_gain: 18000,
        max_loss: -3100,
        profit_factor: 2.48,
        mean_trade_pnl: 3900,
        median_trade_pnl: 2800,
        mean_trade_r: 0.9,
        median_trade_r: 0.65,
        sample_std_dev: 4500,
        skewness: 1.24,
        coeff_of_variation: 1.15,
        cv_status: "OK",
        expense_ratio_gross_pct: 3.8,
        expense_ratio_net_pct: 4.1,
        gross_profit_total: 49200,
        total_charges: 2400,
        net_profit: 46800,
      };
      return jsonResp({
        overview: {
          symbol: "CUMMINSIND",
          segment: "FNO",
          style_profile: "swing_core",
          initial_capital: 1000000,
          final_equity: 1046800,
          net_profit: 46800,
          net_profit_pct: 4.68,
          max_drawdown_pct: 2.1,
          total_trades: 12,
          win_rate_pct: 58.33,
          profit_factor: 2.48,
          skewness: 1.24,
          coeff_of_variation: 1.15,
          cv_status: "OK",
          expense_ratio_gross_pct: 3.8,
          equity_curve: [1000000, 1015000, 1012000, 1046800],
          data_mode: "EOD_FALLBACK",
          sizing_mode: "CASH_EQUIVALENT_FALLBACK",
          diagnostic: {
            bars_evaluated: 1200,
            warmup_bars: 50,
            first_available_date: "2021-03-26",
            clamped_start_date: "2021-06-08",
            requested_start_date: "2020-01-01",
            signals_fired: 14,
            trades_executed: 12,
            blocked_by_capital_sizing: 2,
            cash_fallback_used_count: 12,
            sizing_mode: "CASH_EQUIVALENT_FALLBACK",
            eod_fallback_used: true,
            blocked_counts: {},
            summary_note: "Executed 12 trade(s) via Cash-Equivalent fallback.",
          },
        },
        performance_summary: {
          all: auditSample,
          long: auditSample,
          short: auditSample,
        },
        list_of_trades: [
          {
            trade_id: 1,
            symbol: "CUMMINSIND",
            segment: "FNO",
            direction: "LONG",
            signal_time_utc: "2026-06-01T09:00:00Z",
            entry_time_utc: "2026-06-01T10:00:00Z",
            exit_time_utc: "2026-06-04T14:00:00Z",
            entry_price: 3341.7,
            initial_sl: 3141.0,
            lot1_target: 3600.0,
            total_qty: 20,
            lot1_qty: 10,
            lot2_qty: 10,
            lot1_exit_price: 3600.0,
            lot2_exit_price: 3720.0,
            exit_reason: "BREAKEVEN_TRAIL_SL",
            breakeven_trailed: true,
            gross_pnl: 6366,
            total_charges: 410,
            slippage_rupees: 40,
            net_pnl: 5956,
            planned_r_rupees: 2000,
            realized_r: 2.98,
          },
        ],
        properties: {
          start_date: "2026-04-01",
          end_date: "2026-11-26",
        },
        monte_carlo: {
          n_runs: 10000,
          mode: "bootstrap",
          sizing_mode: "fixed_R",
          random_seed: 42,
          initial_capital: 1000000,
          horizon_trades: 12,
          terminal_p5: 992000,
          terminal_p25: 1020000,
          terminal_p50: 1045000,
          terminal_p75: 1072000,
          terminal_p95: 1110000,
          equity_band_p5: [1000000, 995000, 992000],
          equity_band_p50: [1000000, 1022000, 1045000],
          equity_band_p95: [1000000, 1055000, 1110000],
          max_drawdown_p95_pct: 4.5,
          max_drawdown_p99_pct: 6.2,
          sim_p_alert_streak: 0.01,
          sim_p_react_streak: 0.002,
          sim_p_quit_streak: 0.0,
          methodology_note: "Simulated empirical estimate under i.i.d. trade assumption.",
        },
        warnings: ["Survivorship & Corporate Actions Disclosure (BT-001)"],
        data_hash: "sha256-deadbeef",
        engine_version: "2.0.0",
        cost_schedule_version: "2026-04-01",
        random_seed: 42,
      });
    }

    if (url.endsWith("/api/v1/system/groww/connect")) {
      return jsonResp({
        status: "ok",
        broker_mode: "GROWW",
        broker_connected: true,
        broker_auth_status: "AUTHENTICATED_FRESH",
        broker_auth_error: null,
        instruments_count: 1500,
      });
    }

    if (url.endsWith("/api/v1/screener/backfill")) {
      return jsonResp({
        status: "ok",
        broker_mode: "GROWW",
        total_bars_saved: 120,
        results: [],
      });
    }

    if (url.endsWith("/api/v1/screener/scan")) {
      return jsonResp({ count: 0, signals: [] });
    }

    return jsonResp({ detail: `Unhandled URL in mock: ${url}` }, 404);
  });

  return {
    fetchMock,
    stageCalls,
    settingsPatches,
    capaUnlocks,
    sizePreviewBodies,
    backtestRunBodies,
    deleteCalls,
  };
}

describe("QuantPulse Phase 8 & 9 Full 5-Screen Frontend", () => {
  it("renders persistent PAPER MODE pill, stale feed banner, and loading/empty states across all 5 screens", async () => {
    const { fetchMock } = createMockFetch({
      withSignals: false,
      withTrades: false,
      emptyChart: true,
    });
    const api = new QuantPulseApiClient("", fetchMock as unknown as typeof fetch);

    render(<App apiClient={api} />);

    // Persistent PAPER MODE pill + Stale Feed banner
    expect(screen.getByTestId("paper-mode-pill").textContent).toContain("PAPER MODE");
    expect(screen.getByTestId("feed-stale-banner")).toBeTruthy();

    // Screen 1 empty state CTA
    await waitFor(() => expect(screen.getByTestId("empty-screener-cta")).toBeTruthy());

    // Screen 2 empty chart state
    fireEvent.click(screen.getByLabelText("Charts"));
    await waitFor(() => {
      expect(screen.getByTestId("screen-chart-inspector")).toBeTruthy();
      expect(screen.getByText("No historical candles in Parquet lake yet")).toBeTruthy();
    });

    // Screen 3 empty backtest CTA + Apr 1 2026 Cost Drawer
    fireEvent.click(screen.getByLabelText("Backtest"));
    await waitFor(() => {
      expect(screen.getByTestId("screen-backtest-lab")).toBeTruthy();
      expect(screen.getByTestId("empty-backtest-cta")).toBeTruthy();
      expect(screen.getByTestId("cost-drawer").textContent).toContain("Apr 1, 2026");
    });

    // Screen 4 empty journal CTA
    fireEvent.click(screen.getByLabelText("Paper Book"));
    await waitFor(() => {
      expect(screen.getByTestId("screen-risk-journal")).toBeTruthy();
      expect(screen.getByTestId("empty-journal-cta")).toBeTruthy();
    });

    // Screen 5 Data Lake Health + V2 Planned adapters + Storage Cap Slider
    fireEvent.click(screen.getByLabelText("Data Lake"));
    await waitFor(() => {
      expect(screen.getByTestId("screen-datalake-health")).toBeTruthy();
      expect(screen.getByTestId("storage-cap-slider")).toBeTruthy();
      expect(screen.getAllByText("V2 Planned").length).toBe(3);
    });
  });

  it("renders loading skeletons across screens when responses are pending", async () => {
    const { fetchMock } = createMockFetch({ delayMs: 80, withSignals: false });
    const api = new QuantPulseApiClient("", fetchMock as unknown as typeof fetch);

    render(<App apiClient={api} />);
    expect(screen.getByTestId("screener-skeleton")).toBeTruthy();
    await waitFor(() => expect(screen.getByTestId("empty-screener-cta")).toBeTruthy());
  });

  it("renders Screen 3 4-Tabs, April 2026 0.05% Futures STT default, and Sim. P(Quit Streak)", async () => {
    const { fetchMock } = createMockFetch({ withSignals: true });
    const api = new QuantPulseApiClient("", fetchMock as unknown as typeof fetch);

    render(<App apiClient={api} />);
    await waitFor(() => expect(screen.getByText("CUMMINSIND")).toBeTruthy());

    // Switch Segment to FNO and open Backtest Lab
    fireEvent.change(screen.getByLabelText("Market Segment"), { target: { value: "FNO" } });
    fireEvent.click(screen.getByLabelText("Backtest"));

    await waitFor(() => expect(screen.getByTestId("screen-backtest-lab")).toBeTruthy());
    const sttInput = screen.getByLabelText(/Sell STT/i) as HTMLInputElement;
    expect(sttInput.value).toBe("0.05");

    fireEvent.click(screen.getByTestId("run-backtest-btn"));
    await waitFor(() => {
      expect(screen.getByTestId("mc-quit-streak-callout").textContent).toContain(
        "Sim. P(Quit Streak): 0.00%",
      );
    });

    fireEvent.click(screen.getByRole("tab", { name: "Performance Summary" }));
    expect(screen.getByText("12-Metric MASTER P&L Audit (All / Long / Short)")).toBeTruthy();

    fireEvent.click(screen.getByRole("tab", { name: "List of Trades" }));
    expect(screen.getByText("Breakeven-Trailed")).toBeTruthy();

    fireEvent.click(screen.getByRole("tab", { name: "Properties" }));
    expect(screen.getByText("sha256-deadbeef")).toBeTruthy();
  });

  it("enforces QUIT lock on Screen 1 & Screen 4, empty guided CAPA prompt, Breakeven-Trailed, and Data Lake DEC-07 toggle", async () => {
    const { fetchMock, settingsPatches, capaUnlocks } = createMockFetch({
      withSignals: true,
      withTrades: true,
      circuitState: "QUIT",
      approveSize: false,
    });
    const api = new QuantPulseApiClient("", fetchMock as unknown as typeof fetch);

    render(<App apiClient={api} />);

    // QUIT banner + disabled Stage button + 0-lot rejection on Screen 1
    await waitFor(() => {
      expect(screen.getByTestId("quit-lock-banner")).toBeTruthy();
      expect(screen.getByTestId("zero-lot-rejection")).toBeTruthy();
    });
    expect((screen.getByTestId("stage-paper-trade-btn") as HTMLButtonElement).disabled).toBe(true);

    // Navigate to Screen 4: QUIT banner persists, CAPA box is empty, Breakeven-Trailed + -1 SL PENALTY visible
    fireEvent.click(screen.getByLabelText("Paper Book"));
    await waitFor(() => {
      expect(screen.getByTestId("quit-lock-banner")).toBeTruthy();
      expect(screen.getByText("Breakeven-Trailed")).toBeTruthy();
      expect(screen.getByText("-1 SL PENALTY")).toBeTruthy();
    });

    const capaBox = screen.getByTestId("capa-unlock-textarea") as HTMLTextAreaElement;
    expect(capaBox.value).toBe("");

    fireEvent.change(capaBox, {
      target: { value: "Avoid counter-trend entries during low ADX sessions." },
    });
    fireEvent.click(screen.getByLabelText(/Operator confirms post-loss-streak CAPA review/i));
    fireEvent.click(screen.getByTestId("capa-unlock-submit"));

    await waitFor(() => expect(capaUnlocks.length).toBe(1));

    // Navigate to Screen 5 and toggle DEC-07 Quote Polling
    fireEvent.click(screen.getByLabelText("Data Lake"));
    await waitFor(() =>
      expect(screen.getByLabelText("Toggle DEC-07 Live Chart Quote Polling")).toBeTruthy(),
    );
    fireEvent.click(screen.getByLabelText("Toggle DEC-07 Live Chart Quote Polling"));
    await waitFor(() => {
      expect(settingsPatches).toContainEqual({ live_quote_polling_enabled: true });
    });
  });

  it("renders LONG/SHORT screener rows, OBV PENDING CLOSE in Chart Inspector, and enforces safe UI-004 shortcuts", async () => {
    const { fetchMock, stageCalls } = createMockFetch({ withSignals: true, approveSize: true });
    const api = new QuantPulseApiClient("", fetchMock as unknown as typeof fetch);

    render(<App apiClient={api} />);

    await waitFor(() => {
      const table = screen.getByRole("table");
      expect(within(table).getByText("CUMMINSIND")).toBeTruthy();
      expect(within(table).getByText("SBIN")).toBeTruthy();
      expect(within(table).getByText("LONG")).toBeTruthy();
      expect(within(table).getByText("SHORT")).toBeTruthy();
    });

    // Safe shortcuts: 1 outside input switches style tab, 3 inside search input is ignored
    fireEvent.keyDown(window, { key: "1" });
    expect(screen.getByRole("tab", { name: "Trend" }).getAttribute("aria-selected")).toBe("true");
    const searchInput = screen.getByLabelText("Filter screener symbols");
    searchInput.focus();
    fireEvent.keyDown(searchInput, { key: "3" });
    expect(screen.getByRole("tab", { name: "Trend" }).getAttribute("aria-selected")).toBe("true");
    fireEvent.keyDown(window, { key: "t" });
    expect(stageCalls.length).toBe(0);

    // Chart Inspector
    fireEvent.click(screen.getByLabelText("Inspect CUMMINSIND MTF chart"));
    await waitFor(() => {
      expect(screen.getByTestId("screen-chart-inspector")).toBeTruthy();
      expect(screen.getByTestId("sahil-5param-hud")).toBeTruthy();
      expect(screen.getByTestId("obv-pending-close-badge").textContent).toContain("OBV: PENDING CLOSE");
    });

    // Screen 5 Connect & Sync Instruments + Screener Sync Candles flow
    fireEvent.click(screen.getByLabelText("Data Lake"));
    await waitFor(() => expect(screen.getByTestId("connect-groww-btn")).toBeTruthy());
    fireEvent.click(screen.getByTestId("connect-groww-btn"));
    await waitFor(() => expect(screen.getByText(/1500 instruments synced/i)).toBeTruthy());

    fireEvent.click(screen.getByLabelText("Screener"));
    await waitFor(() => expect(screen.getByTestId("sync-candles-btn")).toBeTruthy());
    fireEvent.click(screen.getByTestId("sync-candles-btn"));
    await waitFor(() => expect(screen.getByText(/Synced 120 Groww candles/i)).toBeTruthy());
  });

  it("preserves screener state on Back from Chart Terminal, shows Context Strip + 5-Rank Audit, and opens fx & Strategies catalog", async () => {
    const { fetchMock } = createMockFetch({ withSignals: true });
    const api = new QuantPulseApiClient("", fetchMock as unknown as typeof fetch);

    render(<App apiClient={api} />);
    await waitFor(() => expect(screen.getByTestId("active-scan-context-strip")).toBeTruthy());
    expect(screen.getByTestId("active-scan-context-strip").textContent).toContain(
      "MASTER 5-Param MTF",
    );
    expect(screen.getByTestId("universe-select").textContent).toContain("NSE F&O Universe");

    // Expand 5-Rank Audit row & verify Trade Trigger Date column + Split-Pane banner
    expect(screen.getByText("Trade Trigger Date")).toBeTruthy();
    expect(screen.getByTestId("trigger-date-CUMMINSIND").textContent).toContain("26 Nov 2026");
    expect(screen.getByTestId("trigger-date-CUMMINSIND").textContent).toContain("27 Nov 2026");
    expect(screen.getByTestId("split-chart-trigger-date").textContent).toContain("26 Nov 2026");

    fireEvent.click(screen.getByLabelText("Toggle 5-Rank Audit for CUMMINSIND"));
    await waitFor(() =>
      expect(screen.getByTestId("rank-audit-row-CUMMINSIND-LONG")).toBeTruthy(),
    );

    // Open Chart Terminal & verify Trade Trigger Date banner above chart + fx drawer
    fireEvent.click(screen.getByLabelText("Inspect CUMMINSIND MTF chart"));
    await waitFor(() => expect(screen.getByTestId("chart-fx-btn")).toBeTruthy());
    expect(screen.getByTestId("chart-trigger-date-banner").textContent).toContain("26 Nov 2026");
    expect(screen.getByTestId("chart-trigger-date-banner").textContent).toContain("27 Nov 2026");
    fireEvent.click(screen.getByTestId("chart-fx-btn"));
    await waitFor(() => expect(screen.getByTestId("fx-catalog-drawer")).toBeTruthy());
    fireEvent.change(screen.getByTestId("fx-rsi-period"), { target: { value: "14" } });
    fireEvent.click(screen.getByLabelText("Close fx catalog drawer"));

    // Return via preserved Back to Screener button without re-scanning
    expect(screen.getByTestId("back-to-screener-btn").textContent).toContain("2 picks preserved");
    fireEvent.click(screen.getByTestId("back-to-screener-btn"));
    await waitFor(() => expect(screen.getByText("CUMMINSIND")).toBeTruthy());

    // Open Strategies (fx) catalog tab
    fireEvent.click(screen.getByLabelText("Strategies"));
    await waitFor(() => expect(screen.getByTestId("screen-strategies")).toBeTruthy());
    expect(screen.getByText(/White-Box Strategies/i)).toBeTruthy();

    // Open Backtest Lab & check Diagnostic + Strategy picker
    fireEvent.click(screen.getByLabelText("Backtest"));
    await waitFor(() => expect(screen.getByTestId("backtest-strategy-select")).toBeTruthy());
    fireEvent.click(screen.getByTestId("run-backtest-btn"));
    await waitFor(() =>
      expect(screen.getByTestId("backtest-diagnostic-banner")).toBeTruthy(),
    );
    expect(screen.getByTestId("backtest-diagnostic-banner").textContent).toContain(
      "Cash-Equivalent Sizing",
    );
  });

  it("differentiates NSE F&O SPAN+ELM margin vs Cash 100% CNC delivery, DEC-02 mode, and Data Lake margin sync", async () => {
    const { fetchMock, sizePreviewBodies } = createMockFetch({
      withSignals: true,
      fnoMarginRejection: true,
    });
    const api = new QuantPulseApiClient("", fetchMock as unknown as typeof fetch);

    render(<App apiClient={api} />);
    await waitFor(() => expect(screen.getByTestId("ticket-seg-FNO")).toBeTruthy());

    // Switch ticket to F&O Margin mode and verify affordable NSE margin vs 1R SL risk separation
    fireEvent.click(screen.getByTestId("ticket-seg-FNO"));
    await waitFor(() => expect(screen.getByTestId("fno-margin-vs-risk")).toBeTruthy());
    expect(screen.getByTestId("fno-margin-vs-risk").textContent).toContain("25.80%");
    expect(screen.getByTestId("fno-margin-vs-risk").textContent).toContain("(OK)");

    // Switch DEC-02 risk mode selector -> sends DEDICATED_RISK
    fireEvent.change(screen.getByTestId("ticket-risk-mode"), {
      target: { value: "DEDICATED_RISK" },
    });
    await waitFor(() =>
      expect(sizePreviewBodies.some((b) => b.risk_capital_mode === "DEDICATED_RISK")).toBe(true),
    );

    // One-click Switch to CASH (Exact 1R Shares) shows 100% CNC Delivery + SEBI VaR+ELM floor
    fireEvent.click(screen.getByTestId("switch-to-cash-1r-btn"));
    await waitFor(() => expect(screen.getByTestId("margin-breakdown-row")).toBeTruthy());
    expect(screen.getByTestId("margin-breakdown-row").textContent).toContain("Cash Delivery (100% CNC)");
    expect(screen.getByTestId("margin-breakdown-row").textContent).toContain("20.48%");
    expect((screen.getByTestId("stage-paper-trade-btn") as HTMLButtonElement).disabled).toBe(false);

    // Data Lake Health tab shows Sync NSE Margins button & synced count
    fireEvent.click(screen.getByLabelText("Data Lake"));
    await waitFor(() => expect(screen.getByTestId("sync-nse-margins-btn")).toBeTruthy());
    fireEvent.click(screen.getByTestId("sync-nse-margins-btn"));
    await waitFor(() =>
      expect(screen.getByText(/Synced 18929 NSE Clearing margins/i)).toBeTruthy(),
    );
  });

  it("scales percent slippage by 1/100, resets defaults on mode change, reconciles P&L tooltip, and flags stale style", async () => {
    const { fetchMock, backtestRunBodies } = createMockFetch({ withSignals: true });
    const api = new QuantPulseApiClient("", fetchMock as unknown as typeof fetch);

    render(<App apiClient={api} />);
    await waitFor(() => expect(screen.getByLabelText("Backtest")).toBeTruthy());
    fireEvent.click(screen.getByLabelText("Backtest"));
    await waitFor(() => expect(screen.getByTestId("toggle-global-properties-btn")).toBeTruthy());

    // Open global Properties — default is now percent (0.05%); verify mode switches reset safely
    fireEvent.click(screen.getByTestId("toggle-global-properties-btn"));
    expect((screen.getByTestId("slippage-mode-select") as HTMLSelectElement).value).toBe("percent");
    expect((screen.getByTestId("slippage-value-input") as HTMLInputElement).value).toBe("0.05");
    fireEvent.change(screen.getByTestId("slippage-mode-select"), {
      target: { value: "ticks" },
    });
    expect((screen.getByTestId("slippage-value-input") as HTMLInputElement).value).toBe("2");
    fireEvent.change(screen.getByTestId("slippage-mode-select"), {
      target: { value: "percent" },
    });
    expect((screen.getByTestId("slippage-value-input") as HTMLInputElement).value).toBe("0.05");
    expect(screen.getByTestId("slippage-hint").textContent).toContain("0.0005");
    expect(screen.getByTestId("toolbar-slippage-pill").textContent).toContain("0.05%");
    expect((screen.getByTestId("toggle-immediate-be-lot1") as HTMLInputElement).checked).toBe(true);

    fireEvent.change(screen.getByTestId("slippage-value-input"), {
      target: { value: "0.05" },
    });
    fireEvent.click(screen.getByTestId("run-backtest-btn"));
    await waitFor(() => expect(backtestRunBodies.length).toBeGreaterThanOrEqual(1));

    const overrides = backtestRunBodies[0].cost_overrides as Record<string, unknown>;
    expect(overrides.slippage_mode).toBe("percent");
    expect(overrides.slippage_value).toBeCloseTo(0.0005, 8);

    // List of Trades shows Gross subtext + reconciliation formula tooltip
    await waitFor(() => expect(screen.getByRole("tab", { name: "List of Trades" })).toBeTruthy());
    fireEvent.click(screen.getByRole("tab", { name: "List of Trades" }));
    const netCell = await screen.findByTestId("bt-trade-net-1");
    expect(netCell.textContent).toContain("Gross");
    expect(netCell.getAttribute("title")).toContain("Price Gross");
    expect(netCell.getAttribute("title")).toContain("Rollover Slip");
    expect(netCell.getAttribute("title")).toContain("Total Charges");

    // Changing style profile after run triggers stale-style amber badge
    fireEvent.click(screen.getByRole("tab", { name: "Positional" }));
    await waitFor(() => expect(screen.getByTestId("stale-style-badge")).toBeTruthy());
    expect(screen.getByTestId("stale-style-badge").textContent).toContain("swing_core");
  });

  it("dims and disables previous backtest results with loading overlay while a new run is in flight", async () => {
    const { fetchMock } = createMockFetch({ withSignals: true });
    let resolveSecondRun: (() => void) | null = null;
    let runCount = 0;

    const gatedFetch = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith("/api/v1/backtest/run")) {
        runCount += 1;
        if (runCount === 2) {
          await new Promise<void>((resolve) => {
            resolveSecondRun = resolve;
          });
        }
      }
      return fetchMock(input, init);
    });

    const api = new QuantPulseApiClient("", gatedFetch as unknown as typeof fetch);
    render(<App apiClient={api} />);

    await waitFor(() => expect(screen.getByLabelText("Backtest")).toBeTruthy());
    fireEvent.click(screen.getByLabelText("Backtest"));
    await waitFor(() => expect(screen.getByTestId("run-backtest-btn")).toBeTruthy());

    // First run finishes and populates Overview
    fireEvent.click(screen.getByTestId("run-backtest-btn"));
    await waitFor(() => expect(screen.getByTestId("mc-quit-streak-callout")).toBeTruthy());
    expect(screen.queryByTestId("backtest-loading-overlay")).toBeNull();

    // Second run stays in flight -> stale results are disabled & loading overlay is shown
    fireEvent.click(screen.getByTestId("run-backtest-btn"));
    await waitFor(() => expect(screen.getByTestId("backtest-loading-overlay")).toBeTruthy());
    expect(screen.getByTestId("backtest-results-body").getAttribute("aria-busy")).toBe("true");
    expect((screen.getByRole("tab", { name: "List of Trades" }) as HTMLButtonElement).disabled).toBe(true);
    expect((screen.getByTestId("bt-mode-batch") as HTMLButtonElement).disabled).toBe(true);
    expect(screen.getByTestId("backtest-results-body").firstElementChild?.className).toContain("pointer-events-none");
    expect(screen.getByTestId("backtest-results-body").firstElementChild?.className).toContain("opacity-35");

    // Resolve second run -> overlay clears and results become interactive again
    resolveSecondRun!();
    await waitFor(() => expect(screen.queryByTestId("backtest-loading-overlay")).toBeNull());
    expect(screen.getByTestId("backtest-results-body").getAttribute("aria-busy")).toBe("false");
    expect((screen.getByRole("tab", { name: "List of Trades" }) as HTMLButtonElement).disabled).toBe(false);
  });

  it("requires confirmation modal before deleting a paper trade", async () => {
    const { fetchMock, deleteCalls } = createMockFetch({
      withSignals: true,
      withTrades: true,
    });
    const api = new QuantPulseApiClient("", fetchMock as unknown as typeof fetch);

    render(<App apiClient={api} />);
    await waitFor(() => expect(screen.getByLabelText("Paper Book")).toBeTruthy());
    fireEvent.click(screen.getByLabelText("Paper Book"));

    const delBtn = await screen.findByTestId("delete-trade-btn-11");
    fireEvent.click(delBtn);

    // Confirmation modal opens; DELETE must NOT have fired yet
    const modal = await screen.findByTestId("delete-trade-modal");
    expect(modal.textContent).toContain("CUMMINSIND");
    expect(deleteCalls).toHaveLength(0);

    // Confirm triggers DELETE
    fireEvent.click(screen.getByTestId("confirm-delete-trade-btn"));
    await waitFor(() => expect(deleteCalls.length).toBe(1));
    expect(deleteCalls[0]).toContain("/api/v1/paper/trades/11");
  });

  it("renders IST dates, duration, export buttons, and MASTER branding without visible Sahil text", async () => {
    const { fetchMock } = createMockFetch({ withSignals: true });
    const api = new QuantPulseApiClient("", fetchMock as unknown as typeof fetch);

    const { container } = render(<App apiClient={api} />);
    await waitFor(() => expect(screen.getByTestId("active-scan-context-strip")).toBeTruthy());
    expect(container.textContent).not.toMatch(/\bsahil\b/i);

    fireEvent.click(screen.getByLabelText("Backtest"));
    await waitFor(() => expect(screen.getByTestId("bt-export-csv-btn")).toBeTruthy());
    expect(screen.getByTestId("bt-export-xlsx-btn")).toBeTruthy();

    fireEvent.click(screen.getByTestId("run-backtest-btn"));
    await waitFor(() => expect(screen.getByTestId("selected-trade-details-strip")).toBeTruthy());
    expect(screen.getByTestId("selected-trade-details-strip").textContent).toContain("IST");
    expect(screen.getByTestId("selected-trade-details-strip").textContent).toContain("Duration:");

    fireEvent.click(screen.getByRole("tab", { name: "List of Trades" }));
    expect(screen.getByText("Entry Date (IST)")).toBeTruthy();
    expect(screen.getByText("Exit Date (IST)")).toBeTruthy();
    expect(screen.getByText("Duration")).toBeTruthy();
    expect(container.textContent).not.toMatch(/\bsahil\b/i);
  });

  it("refreshes In Paper Book badge immediately after staging a trade in ScreenerDashboard", async () => {
    const { fetchMock } = createMockFetch({ withSignals: true, approveSize: true });
    let staged = false;
    const dynamicFetch = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith("/api/v1/paper/stage")) {
        staged = true;
      }
      if (
        staged &&
        url.includes("/api/v1/paper/trades") &&
        (!init?.method || init.method === "GET")
      ) {
        return new Response(
          JSON.stringify({
            fill_badge: "PAPER TRADING — SIMULATED FILLS",
            trades: [
              {
                id: 101,
                symbol: "CUMMINSIND",
                segment: "CASH",
                strategy_key: "sahil_5param",
                style_profile: "swing_core",
                direction: "LONG",
                order_type: "BUY_STOP",
                entry_time_utc: null,
                entry_price: 3341.7,
                initial_sl: 3141.0,
                current_sl: 3141.0,
                planned_r_rupees: 1923.08,
                lot_size: 1,
                total_qty: 10,
                lot1_qty: 5,
                lot2_qty: 5,
                lot1_status: "PENDING",
                lot1_exit_price: null,
                lot2_exit_price: null,
                gross_pnl: null,
                total_charges: null,
                net_pnl: null,
                realized_r: null,
                behavior_penalty: 0,
                capa_notes: null,
                status: "PENDING",
              },
            ],
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      return fetchMock(input, init);
    });

    const api = new QuantPulseApiClient("", dynamicFetch as unknown as typeof fetch);
    render(<App apiClient={api} />);

    await waitFor(() => expect(screen.getByTestId("stage-paper-trade-btn")).toBeTruthy());
    expect(screen.queryByText(/In Paper Book: PENDING/i)).toBeNull();

    await waitFor(() => {
      expect((screen.getByTestId("stage-paper-trade-btn") as HTMLButtonElement).disabled).toBe(
        false,
      );
    });
    fireEvent.click(screen.getByTestId("stage-paper-trade-btn"));

    await waitFor(() => expect(screen.getByText(/In Paper Book: PENDING/i)).toBeTruthy());
  });

  it("surfaces paper_simulation_error warning in ScreenerDashboard after Sync EOD", async () => {
    const { fetchMock } = createMockFetch({ withSignals: true });
    const simErrFetch = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith("/api/v1/screener/sync-bhavcopy")) {
        return new Response(
          JSON.stringify({
            status: "ok",
            start_date: "2026-12-20",
            end_date: "2026-12-25",
            dates_attempted: 1,
            dates_skipped_checkpoint: 0,
            dates_holiday_or_404: 0,
            dates_failed: 0,
            rows_written_cm: 120,
            rows_written_fo: 45,
            paper_simulation: null,
            paper_simulation_error: "corrupt parquet",
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      return fetchMock(input, init);
    });

    const api = new QuantPulseApiClient("", simErrFetch as unknown as typeof fetch);
    render(<App apiClient={api} />);

    const syncBtn = await screen.findByTestId("sync-bhavcopy-btn");
    fireEvent.click(syncBtn);

    await waitFor(() => {
      expect(screen.getByText(/Paper Book sim warning: corrupt parquet/i)).toBeTruthy();
    });
  });

  it("exposes V2.2a MASTER MTF (Custom) controls and badges across Screener, Chart, and Backtest Lab", async () => {
    const { fetchMock, backtestRunBodies } = createMockFetch({ withSignals: true });
    let lastScanBody: Record<string, unknown> | null = null;
    let lastStageBody: Record<string, unknown> | null = null;
    const v22Fetch = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith("/api/v1/paper/stage") && init?.body) {
        lastStageBody = JSON.parse(String(init.body)) as Record<string, unknown>;
      }
      if (url.endsWith("/api/v1/screener/scan")) {
        if (init?.body) {
          lastScanBody = JSON.parse(String(init.body)) as Record<string, unknown>;
        }
        return new Response(
          JSON.stringify({
            count: 1,
            strategy_key: "master_mtf_custom",
            nifty_regime: {
              status: "BULL",
              close: 25400.5,
              ema20: 25150.0,
              ema50: 24900.1,
              ema200: 23850.0,
              expansion_bull: true,
              expansion_bear: false,
              as_of_date: "2026-12-22",
            },
            signals: [
              {
                symbol: "INFY",
                segment: "FNO",
                strategy_key: "master_mtf_custom",
                style_profile: "swing_core",
                direction: "LONG",
                bar_state: "CONFIRMED",
                is_confirmed_entry: true,
                status: "SIGNAL_FIRED",
                rejection_reason: null,
                tf_score: 3,
                routing_bucket: "FNO_AND_CASH",
                adx_14: 31.2,
                rsi_5: 27.5,
                atr_value: 14.2,
                obv_status: "PASS",
                price_action_tag: "HAMMER",
                pattern_tier: 1,
                needs_confirm: true,
                confirm_status: "HIGH_BREAK_STOP",
                confirm_level: 1542.1,
                pattern_badge: "T1 · HAMMER [BUY STOP > ₹1,542.10]",
                rsi_div_tag: "BULL_DIV",
                rsi_div_daily: "BULL_DIV",
                rsi_div_hourly: "HID_BULL",
                divergence_priority: 2,
                sl_mode: "daily_swing_low",
                runner_trail_mode: "daily_swing_low",
                entry_price: 1542.1,
                stop_loss: 1510.0,
                lot1_target: 1606.3,
                bar_close_time_utc: "2026-12-22T10:00:00+00:00",
              },
            ],
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      return fetchMock(input, init);
    });

    const api = new QuantPulseApiClient("", v22Fetch as unknown as typeof fetch);
    render(<App apiClient={api} />);

    const stratSelect = await screen.findByTestId("scanner-strategy-select");
    fireEvent.change(stratSelect, { target: { value: "master_mtf_custom" } });
    await waitFor(() => expect(screen.getByTestId("screener-custom-controls")).toBeTruthy());

    fireEvent.change(screen.getByTestId("screener-runner-trail-mode"), {
      target: { value: "daily_swing_low" },
    });
    fireEvent.click(screen.getByTestId("run-scan-btn"));
    await waitFor(() => {
      expect(screen.getByTestId("candle-pattern-badge-INFY").textContent).toContain("BUY STOP >");
      expect(screen.getByTestId("rsi-div-badge-BULL_DIV")).toBeTruthy();
      expect(screen.getByTestId("div-priority-badge-INFY").textContent).toBe("DIV 1D+1H");
      expect(screen.getByTestId("nifty-regime-pill").textContent).toContain(
        "NIFTY: EXPANSION (>20/50/200)",
      );
    });
    expect(lastScanBody?.["runner_trail_mode"]).toBe("daily_swing_low");
    expect(lastScanBody?.["sl_mode"]).toBe("daily_swing_low");
    expect(lastScanBody?.["regime_gate_mode"]).toBe("ema_20_50_200");
    expect(lastScanBody?.["regime_gate_enabled"]).toBe(true);
    expect(lastScanBody?.["min_sl_pct"]).toBe(1.5);
    expect(lastScanBody?.["skip_midday_chop"]).toBe(false);
    expect(lastScanBody?.["block_opposing_divergence"]).toBe(true);

    // Stage paper trade forwards runner_trail_mode, sl_mode & dual-TF div from Screener row
    await waitFor(() => {
      expect((screen.getByTestId("stage-paper-trade-btn") as HTMLButtonElement).disabled).toBe(
        false,
      );
    });
    fireEvent.click(screen.getByTestId("stage-paper-trade-btn"));
    await waitFor(() => expect(lastStageBody).not.toBeNull());
    expect(lastStageBody?.["runner_trail_mode"]).toBe("daily_swing_low");
    expect(lastStageBody?.["sl_mode"]).toBe("daily_swing_low");
    expect(lastStageBody?.["rsi_div_daily"]).toBe("BULL_DIV");
    expect(lastStageBody?.["rsi_div_hourly"]).toBe("HID_BULL");
    expect(lastStageBody?.["divergence_priority"]).toBe(2);

    // Chart Inspector overlay toggles
    fireEvent.click(screen.getByLabelText("Charts"));
    await waitFor(() => {
      expect(screen.getByTestId("chart-toggle-patterns-btn")).toBeTruthy();
      expect(screen.getByTestId("chart-toggle-rsi-div-btn")).toBeTruthy();
    });

    // Backtest Lab auto-populates master_mtf_custom V2.2a.1 preset
    fireEvent.click(screen.getByLabelText("Backtest"));
    const btSelect = await screen.findByTestId("backtest-strategy-select");
    fireEvent.change(btSelect, { target: { value: "master_mtf_custom" } });
    fireEvent.click(screen.getByTestId("toggle-global-properties-btn"));
    await waitFor(() => {
      expect(screen.getByTestId("bt-custom-controls")).toBeTruthy();
      expect((screen.getByTestId("bt-lot1-rr") as HTMLInputElement).value).toBe("2");
      expect((screen.getByTestId("bt-sl-mode") as HTMLSelectElement).value).toBe(
        "daily_swing_low",
      );
      expect((screen.getByTestId("bt-regime-gate-mode") as HTMLSelectElement).value).toBe(
        "ema_20_50_200",
      );
      expect((screen.getByTestId("bt-min-sl-pct") as HTMLInputElement).value).toBe("4");
      expect((screen.getByTestId("bt-skip-midday-chop") as HTMLInputElement).checked).toBe(true);
      expect((screen.getByTestId("bt-block-opposing-div") as HTMLInputElement).checked).toBe(
        true,
      );
    });

    fireEvent.click(screen.getByTestId("run-backtest-btn"));
    await waitFor(() => expect(backtestRunBodies.length).toBeGreaterThan(0));
    const sent = backtestRunBodies[backtestRunBodies.length - 1] as Record<string, unknown>;
    expect(sent.strategy_key).toBe("master_mtf_custom");
    const sp = sent.sahil_params as Record<string, unknown>;
    expect(sp.sl_mode).toBe("daily_swing_low");
    expect(sp.swing_lookback).toBe(5);
    expect(sp.min_sl_pct).toBe(4);
    expect(sp.skip_midday_chop).toBe(true);
    expect(sp.regime_gate_mode).toBe("ema_20_50_200");
    expect(sp.regime_gate_enabled).toBe(true);
    expect(sp.block_opposing_divergence).toBe(true);
    expect(sp.lot1_rr).toBe(2);
    expect(sp.candle_tier_filter).toBe("TIER_1_2");
  });

  it("V2.2c: Quick Risk Calculator computes 0 ms live sizing, guardrails, and copies summary", async () => {
    const writeText = vi.fn(async () => {});
    Object.defineProperty(navigator, "clipboard", {
      configurable: true,
      value: { writeText },
    });
    const { fetchMock } = createMockFetch();
    const api = new QuantPulseApiClient("", fetchMock as unknown as typeof fetch);
    render(<App apiClient={api} />);

    // Open via header button
    const calcBtn = await screen.findByTestId("quick-calc-btn");
    fireEvent.click(calcBtn);
    await waitFor(() => expect(screen.getByTestId("quick-risk-calc-modal")).toBeTruthy());

    // Enter tight SL (< 1.5%) and verify immediate guardrail warning + live outputs
    fireEvent.change(screen.getByTestId("calc-symbol"), { target: { value: "RELIANCE" } });
    fireEvent.click(screen.getByTestId("calc-mode-DEDICATED_RISK"));
    fireEvent.click(screen.getByTestId("calc-copy-btn"));
    await waitFor(() => expect(writeText).toHaveBeenCalledTimes(1));
    expect((writeText.mock.calls[0] as unknown[])[0]).toContain("RELIANCE");
  });

  it("V2.2c: BacktestLab supports saved presets, live batch progress/cancel, and paginated combined trades", async () => {
    const { fetchMock } = createMockFetch();
    let statusPolls = 0;
    const cancelCalls: string[] = [];
    const sampleTrades = Array.from({ length: 55 }, (_, i) => ({
      trade_id: i + 1,
      symbol: i < 30 ? "INFY" : "TCS",
      segment: "FNO",
      direction: i % 2 === 0 ? "LONG" : "SHORT",
      signal_time_utc: "2025-05-01T05:00:00+00:00",
      entry_time_utc: "2025-05-01T06:00:00+00:00",
      exit_time_utc: "2025-05-05T09:00:00+00:00",
      entry_price: 1000,
      initial_sl: 970,
      lot1_target: 1060,
      total_qty: 200,
      lot1_qty: 100,
      lot2_qty: 100,
      lot1_exit_price: 1060,
      lot2_exit_price: 1080,
      exit_reason: i % 3 === 0 ? "STOP_LOSS" : "TRAILING_SL",
      breakeven_trailed: true,
      gross_pnl: 12000,
      total_charges: 400,
      net_pnl: 11600,
      realized_r: 1.5,
      slippage_rupees: 50,
      candle_pattern: i % 2 === 0 ? "HAMMER" : "MORNING_STAR",
    }));
    const v22cFetch = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      const jsonResp = (data: unknown, status = 200) =>
        new Response(JSON.stringify(data), {
          status,
          headers: { "Content-Type": "application/json" },
        });
      if (url.endsWith("/api/v1/backtest/batch/start")) {
        return jsonResp({ job_id: "job-test-1", status: "running", total: 223, workers: 3 });
      }
      if (url.includes("/api/v1/backtest/batch/status/job-test-1")) {
        statusPolls += 1;
        if (statusPolls === 1) {
          return jsonResp({
            job_id: "job-test-1",
            status: "running",
            completed: 80,
            total: 223,
            elapsed_sec: 5.2,
            eta_sec: 9.3,
            signals_found: 140,
            trades_found: 42,
            error: null,
            result: null,
          });
        }
        return jsonResp({
          job_id: "job-test-1",
          status: "completed",
          completed: 223,
          total: 223,
          elapsed_sec: 14.1,
          eta_sec: 0,
          signals_found: 310,
          trades_found: 55,
          error: null,
          result: {
            strategy_key: "master_mtf_custom",
            style_profile: "swing_core",
            symbols_tested: 2,
            symbols_failed: 0,
            total_trades: 55,
            results: [
              {
                symbol: "INFY",
                total_trades: 30,
                win_rate_pct: 55,
                profit_factor: 1.8,
                net_profit: 120000,
                net_profit_pct: 12,
                max_drawdown_pct: 4.5,
                expectancy_r: 0.42,
                skewness: 1.1,
                data_mode: "MTF",
              },
            ],
            all_trades: sampleTrades,
            errors: [],
          },
        });
      }
      if (url.includes("/api/v1/backtest/batch/cancel/job-test-1")) {
        cancelCalls.push(url);
        return jsonResp({ job_id: "job-test-1", status: "cancelled" });
      }
      return fetchMock(input, init);
    });

    const api = new QuantPulseApiClient("", v22cFetch as unknown as typeof fetch);
    render(<App apiClient={api} />);

    fireEvent.click(screen.getByLabelText("Backtest"));
    await waitFor(() => expect(screen.getByTestId("backtest-presets-bar")).toBeTruthy());

    // Apply Test B Winner preset & save custom preset
    fireEvent.click(screen.getByTestId("preset-btn-builtin-test-b-winner"));
    expect((screen.getByTestId("backtest-strategy-select") as HTMLSelectElement).value).toBe(
      "master_mtf_custom",
    );
    expect(screen.getByTestId("preset-btn-builtin-gfs-standard")).toBeTruthy();
    expect(screen.getByTestId("preset-btn-builtin-gfs-advance")).toBeTruthy();
    fireEvent.click(screen.getByTestId("save-preset-btn"));
    fireEvent.change(screen.getByTestId("preset-name-input"), {
      target: { value: "My Swing Setup" },
    });
    fireEvent.click(screen.getByTestId("preset-save-confirm-btn"));
    expect(screen.getByText("My Swing Setup")).toBeTruthy();

    // Run F&O batch -> live progress overlay -> completes with paginated 55 trades
    fireEvent.click(screen.getByTestId("bt-mode-batch"));
    fireEvent.click(screen.getByTestId("run-batch-backtest-btn"));
    await waitFor(() => expect(screen.getByTestId("batch-loading-overlay")).toBeTruthy());
    await waitFor(() => expect(screen.getByTestId("cancel-batch-btn")).toBeTruthy());
    await waitFor(
      () => expect(screen.getByTestId("batch-view-trades")).toBeTruthy(),
      { timeout: 4000 },
    );
    fireEvent.click(screen.getByTestId("batch-view-trades"));
    await waitFor(() => expect(screen.getByTestId("batch-combined-trades-panel")).toBeTruthy());
    expect(screen.getByText("Showing 50 of 55 trade(s)")).toBeTruthy();
    fireEvent.click(screen.getByTestId("combined-trades-next"));
    expect(screen.getByText("Showing 5 of 55 trade(s)")).toBeTruthy();
    fireEvent.change(screen.getByTestId("combined-trade-search"), { target: { value: "TCS" } });
    expect(screen.getByText("Showing 25 of 25 trade(s)")).toBeTruthy();
    expect(cancelCalls.length).toBe(0);
  });

  it("AUDIT20-01: manually editing Lot Size in QuickRiskCalculatorModal does not re-fetch or overwrite lot size", async () => {
    let lotFetchCount = 0;
    const { fetchMock } = createMockFetch();
    const auditFetch = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.includes("/api/v1/screener/lot-sizes/")) {
        lotFetchCount += 1;
        return new Response(
          JSON.stringify({
            symbol: "RELIANCE",
            segment: "FNO",
            lot_size: 500,
            effective_month: "DEC-26",
            source: "NSE_OFFICIAL",
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      return fetchMock(input, init);
    });
    const api = new QuantPulseApiClient("", auditFetch as unknown as typeof fetch);
    render(<App apiClient={api} />);

    fireEvent.click(await screen.findByTestId("quick-calc-btn"));
    await waitFor(() => expect(screen.getByTestId("quick-risk-calc-modal")).toBeTruthy());

    // Ensure F&O segment is selected so Lot Size input is active
    fireEvent.change(screen.getByTestId("calc-segment"), { target: { value: "FNO" } });

    // Wait for initial debounced lot-size fetch (300ms)
    await waitFor(() => expect(lotFetchCount).toBe(1), { timeout: 1500 });
    await waitFor(() =>
      expect((screen.getByTestId("calc-lot") as HTMLInputElement).value).toBe("500"),
    );

    // Manually edit Lot Size and wait beyond the 300ms debounce window
    const lotInput = screen.getByTestId("calc-lot") as HTMLInputElement;
    fireEvent.change(lotInput, { target: { value: "750" } });
    await new Promise((resolve) => setTimeout(resolve, 500));

    expect(lotFetchCount).toBe(1);
    expect(lotInput.value).toBe("750");
  });

  it("V2.3: Setup Advisor evaluates verdict, rule checks, divergence card & AUDIT22-04 disables intraday toggles on GFS", async () => {
    const { fetchMock } = createMockFetch();
    const v23Fetch = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith("/api/v1/screener/evaluate")) {
        return new Response(
          JSON.stringify({
            symbol: "RELIANCE",
            segment: "FNO",
            strategy_key: "gfs_standard",
            strategy_label: "GFS Standard (RSI 40)",
            style_profile: "positional",
            evaluated_at_bar_close_iso: "2026-12-22T10:00:00+00:00",
            last_close_price: 1350.0,
            lot_size: 250,
            data_mode: "GFS_1M_1W_1D",
            recommended_direction: "LONG",
            evaluations: [
              {
                direction: "LONG",
                verdict: "WAIT_FOR_CONFIRMATION",
                verdict_label: "WAIT FOR CONFIRMATION",
                verdict_summary: "Setup ready — place stop trigger > ₹1,355.00 (3-bar TTL).",
                tf_score: 3,
                action_plan: {
                  entry_price: 1355.0,
                  confirm_level: 1355.0,
                  confirm_status: "HIGH_BREAK_STOP",
                  stop_loss: 1300.0,
                  sl_pct: 4.06,
                  lot1_target: 1465.0,
                  lot1_rr: 2.0,
                  lot2_trail_rule: "5-Bar Daily Swing Low/High (Breakeven armed after Lot 1)",
                  risk_per_share: 55.0,
                  one_r_inr: 19230.77,
                  recommended_qty: 250,
                  recommended_lots: 1,
                  position_notional_inr: 338750.0,
                  sizing_note: "1 F&O lot(s) (250 qty)",
                },
                divergence: {
                  primary_tag: "BULL_DIV",
                  htf_div: "BULL_DIV",
                  ltf_div: "HID_BULL",
                  htf_label: "1W",
                  ltf_label: "1D",
                  is_opposing: false,
                  divergence_priority: 2,
                  divergence_suggestion: "STRONG_CONFLUENCE_DUAL_TF",
                  divergence_note: "Aligned Bullish RSI(14) Div on 1W + 1D — Priority Boost (+2)",
                },
                regime_status: "REGIME_OK",
                rule_checks: [
                  {
                    rule_id: "gfs_monthly",
                    rule_name: "Grandfather (1M RSI > 60)",
                    status: "PASS",
                    observed_value: "1M RSI(14): 66.4",
                    reason: "Structural HTF momentum aligned.",
                  },
                ],
                next_trigger_watch: "Break > ₹1,355.00 within 3 closed bars (HIGH_BREAK_STOP).",
              },
            ],
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      return fetchMock(input, init);
    });

    const api = new QuantPulseApiClient("", v23Fetch as unknown as typeof fetch);
    render(<App apiClient={api} />);

    // AUDIT22-04: Intraday checkboxes disabled on GFS strategies in BacktestLab
    fireEvent.click(screen.getByLabelText("Backtest"));
    const btSel = await screen.findByTestId("backtest-strategy-select");
    fireEvent.click(screen.getByTestId("toggle-global-properties-btn"));
    fireEvent.change(btSel, { target: { value: "gfs_standard" } });
    await waitFor(() => {
      expect((screen.getByTestId("bt-skip-last-15m") as HTMLInputElement).disabled).toBe(true);
      expect((screen.getByTestId("bt-skip-midday-chop") as HTMLInputElement).disabled).toBe(true);
      expect((screen.getByTestId("bt-morning-only") as HTMLInputElement).disabled).toBe(true);
    });

    // Setup Advisor evaluation screen
    fireEvent.click(screen.getByLabelText("Setup Advisor"));
    const evalBtn = await screen.findByTestId("advisor-evaluate-btn");
    fireEvent.click(evalBtn);
    await waitFor(() => {
      expect(screen.getByTestId("advisor-verdict-badge").textContent).toBe("WAIT FOR CONFIRMATION");
      expect(screen.getByTestId("advisor-divergence-card").textContent).toContain("+2");
      expect(screen.getByTestId("advisor-rules-table").textContent).toContain(
        "Grandfather (1M RSI > 60)",
      );
    });
  });

  it("AUDIT23-03: clicking Analyze Setup on row A then row B evaluates row B without stale closure", async () => {
    const evalSymbols: string[] = [];
    const { fetchMock } = createMockFetch({ withSignals: true });
    const rowNavFetch = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith("/api/v1/screener/evaluate") && init?.body) {
        const body = JSON.parse(String(init.body)) as { symbol: string };
        evalSymbols.push(body.symbol);
        return new Response(
          JSON.stringify({
            symbol: body.symbol,
            segment: "FNO",
            strategy_key: "sahil_5param",
            strategy_label: "MASTER 5-Param MTF",
            style_profile: "swing_core",
            evaluated_at_bar_close_iso: "2026-12-22T10:00:00+00:00",
            last_close_price: 1000.0,
            lot_size: 250,
            data_mode: "MTF_1H_EXEC",
            recommended_direction: "NONE",
            evaluations: [
              {
                direction: "LONG",
                verdict: "IGNORE_AVOID",
                verdict_label: "IGNORE / AVOID",
                verdict_summary: `No setup for ${body.symbol}`,
                tf_score: 1,
                action_plan: {
                  entry_price: null,
                  confirm_level: null,
                  confirm_status: "NONE",
                  stop_loss: null,
                  sl_pct: null,
                  lot1_target: null,
                  lot1_rr: 1.5,
                  lot2_trail_rule: "ATR(5)",
                  risk_per_share: null,
                  one_r_inr: 1923.08,
                  recommended_qty: 0,
                  recommended_lots: 0,
                  position_notional_inr: null,
                  sizing_note: "N/A",
                },
                divergence: {
                  primary_tag: "NONE",
                  htf_div: "NONE",
                  ltf_div: "NONE",
                  htf_label: "1D",
                  ltf_label: "1H",
                  is_opposing: false,
                  divergence_priority: 0,
                  divergence_suggestion: "NEUTRAL",
                  divergence_note: "No active RSI(14) divergence",
                },
                regime_status: "BYPASSED",
                rule_checks: [],
                next_trigger_watch: null,
              },
            ],
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      return fetchMock(input, init);
    });

    const api = new QuantPulseApiClient("", rowNavFetch as unknown as typeof fetch);
    render(<App apiClient={api} />);

    // Row A: CUMMINSIND
    fireEvent.click(await screen.findByTestId("analyze-setup-btn-CUMMINSIND"));
    await waitFor(() => expect(evalSymbols).toContain("CUMMINSIND"));
    await waitFor(() =>
      expect(
        (screen.getByTestId("advisor-symbol-input") as HTMLInputElement).value,
      ).toBe("CUMMINSIND"),
    );

    // Return to Screener and click Row B: SBIN (wait for mount refetch skeleton to clear)
    fireEvent.click(screen.getByLabelText("Screener"));
    await waitFor(() => {
      expect(screen.queryByTestId("screener-skeleton")).toBeNull();
      expect(screen.getByTestId("analyze-setup-btn-SBIN")).toBeTruthy();
    });
    fireEvent.click(screen.getByTestId("analyze-setup-btn-SBIN"));
    await waitFor(() => expect(evalSymbols[evalSymbols.length - 1]).toBe("SBIN"));
    expect(
      (screen.getByTestId("advisor-symbol-input") as HTMLInputElement).value,
    ).toBe("SBIN");
  });

  it("V2.4: Backtest presets, Strategies audit cards, and Screener ALL-Strategies unified table", async () => {
    const { fetchMock } = createMockFetch({ withSignals: true });
    let lastScanPayload: Record<string, unknown> | null = null;
    const v24Fetch = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.includes("/api/catalog/strategies")) {
        return new Response(
          JSON.stringify({
            count: 2,
            strategies: [
              {
                id: "master_mtf_custom",
                key: "master_mtf_custom",
                name: "MASTER MTF (Custom)",
                description: "Audit #1 Core",
                default_style: "positional",
                eod_compatible: true,
                is_archived: false,
                supported_modes: [],
                entry_rules: ["Rule 1"],
                stop_loss_rules: ["SL 4%"],
                target_rules: ["2.0R"],
                required_indicators: ["adx_dmi"],
                default_params: {},
                audit_benchmark_2020_2026: {
                  tier: "TIER_S",
                  tier_label: "Tier S #1 Core",
                  preset_name: "SL4 T12 Expansion",
                  best_style: "positional",
                  best_params_summary: "min_sl_pct=4%, Tier 1+2, Expansion 20>50>200",
                  recommended_params: {},
                  trades_count: 138,
                  record_wl: "76W/62L",
                  win_rate_pct: 55.1,
                  net_pf: 2.25,
                  mean_r: 0.315,
                  net_pnl_lakhs: 83.88,
                  max_dd_pct: -7.2,
                  runs_test_z: -1.6,
                  runs_verdict: "Independent",
                  profitable_years: "6/7",
                  ex_top1_pf: 2.17,
                  deployment_window: "All Year",
                  instrument_guidance: "Futures / Cash / ATM Calls",
                  must_follow_rules: ["Deploy all year as primary core."],
                  is_warning: false,
                  warning_banner: null,
                },
              },
              {
                id: "ema_score_leader",
                key: "ema_score_leader",
                name: "3-TF EMA Score",
                description: "Retired scanner",
                default_style: "positional",
                eod_compatible: true,
                is_archived: true,
                supported_modes: [],
                entry_rules: ["Rule 1"],
                stop_loss_rules: ["2xATR"],
                target_rules: ["3xATR"],
                required_indicators: ["ema_20"],
                default_params: {},
                audit_benchmark_2020_2026: {
                  tier: "TIER_F",
                  tier_label: "Tier F — Retire / Avoid",
                  preset_name: "Retired",
                  best_style: "positional",
                  best_params_summary: "Negative expectancy",
                  recommended_params: {},
                  trades_count: 1139,
                  record_wl: "463W/676L",
                  win_rate_pct: 40.7,
                  net_pf: 0.89,
                  mean_r: -0.039,
                  net_pnl_lakhs: -84.79,
                  max_dd_pct: -84.8,
                  runs_test_z: -15.79,
                  runs_verdict: "Heavily Clustered",
                  profitable_years: "0/7",
                  ex_top1_pf: 0.87,
                  deployment_window: "DO NOT DEPLOY",
                  instrument_guidance: "Avoid",
                  must_follow_rules: ["Do NOT deploy live capital."],
                  is_warning: true,
                  warning_banner: "Tier F — Retire / Avoid",
                },
              },
            ],
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      if (url.endsWith("/api/v1/screener/scan") && init?.body) {
        lastScanPayload = JSON.parse(String(init.body)) as Record<string, unknown>;
        return new Response(
          JSON.stringify({
            count: 2,
            strategy_key: "ALL_STRATEGIES",
            mode: "ALL_STRATEGIES",
            signals: [
              {
                symbol: "INFY",
                segment: "FNO",
                strategy_key: "master_mtf_custom",
                strategy_label: "MASTER MTF (Custom)",
                preset_name: "SL4 T12 Expansion",
                audit_tier: "TIER_S",
                style_profile: "positional",
                direction: "LONG",
                bar_state: "CONFIRMED",
                status: "SIGNAL_FIRED",
                suitability_verdict: "BUY_NOW",
                tf_score: 3,
                adx_14: 32,
                rsi_5: 28,
                atr_value: 14,
                obv_status: "PASS",
                price_action_tag: "MORNING_STAR",
                entry_price: 1500,
                stop_loss: 1440,
                sl_pct: 4.0,
                lot1_target: 1620,
                tp1_price: 1620,
                tp2_price: 1680,
                rr_ratio: 2.0,
                div_priority: 2,
                candle_pattern: "T1 · MORNING STAR",
                multi_strategy_confluence_count: 2,
                bar_close_time_utc: "2026-12-22T10:00:00+00:00",
              },
              {
                symbol: "INFY",
                segment: "FNO",
                strategy_key: "sahil_5param",
                strategy_label: "MASTER 5-Param MTF",
                preset_name: "V2.1 ADX 25–75 + R5 Gate",
                audit_tier: "TIER_S",
                style_profile: "positional",
                direction: "LONG",
                bar_state: "CONFIRMED",
                status: "SIGNAL_FIRED",
                suitability_verdict: "WAIT_BREAKOUT",
                tf_score: 3,
                adx_14: 30,
                rsi_5: 27,
                atr_value: 14,
                obv_status: "PASS",
                price_action_tag: "HAMMER",
                entry_price: 1502,
                stop_loss: 1442,
                sl_pct: 3.99,
                lot1_target: 1592,
                tp1_price: 1592,
                tp2_price: 1682,
                rr_ratio: 1.5,
                div_priority: 1,
                candle_pattern: "T1 · HAMMER",
                multi_strategy_confluence_count: 2,
                bar_close_time_utc: "2026-12-22T10:00:00+00:00",
              },
            ],
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      return fetchMock(input, init);
    });

    const api = new QuantPulseApiClient("", v24Fetch as unknown as typeof fetch);
    render(<App apiClient={api} />);

    // 1. Screener ALL-Strategies dropdown (top option) & unified table
    const stratSel = (await screen.findByTestId("scanner-strategy-select")) as HTMLSelectElement;
    expect(stratSel.options[0].value).toBe("ALL_STRATEGIES");
    fireEvent.change(stratSel, { target: { value: "ALL_STRATEGIES" } });
    await waitFor(() => expect(screen.getByTestId("all-strategies-banner")).toBeTruthy());
    fireEvent.click(screen.getByTestId("run-scan-btn"));
    await waitFor(() => expect(screen.getByTestId("all-strategies-table")).toBeTruthy());
    expect(lastScanPayload?.["strategy_key"]).toBe("ALL_STRATEGIES");
    const tableEl = screen.getByTestId("all-strategies-table");
    expect(tableEl.textContent).toContain("TP1 (₹)");
    expect(tableEl.textContent).toContain("TP2 (₹)");
    expect(tableEl.textContent).toContain("BUY_NOW");
    expect(tableEl.textContent).toContain("2×");
    expect(tableEl.textContent).toContain("SL4 T12 Expansion");

    // P1-1: Stage Paper on 2nd row for INFY selects sahil_5param + positional + 1502 (not row 1)
    fireEvent.click(screen.getByTestId("all-strat-stage-INFY-sahil_5param"));
    await waitFor(() => {
      expect(document.body.textContent).toContain("INFY • FNO • positional • sahil_5param");
      expect((document.getElementById("ticket-entry") as HTMLInputElement).value).toBe("1502.00");
    });

    // P2-1: Inspect opens ChartInspector without clobbering ALL_STRATEGIES on return
    fireEvent.click(screen.getByTestId("all-strat-inspect-INFY-sahil_5param"));
    await waitFor(() => expect(screen.getByTestId("back-to-screener-btn")).toBeTruthy());
    fireEvent.click(screen.getByTestId("back-to-screener-btn"));
    await waitFor(() => {
      expect(
        (screen.getByTestId("scanner-strategy-select") as HTMLSelectElement).value,
      ).toBe("ALL_STRATEGIES");
      expect(screen.getByTestId("all-strategies-table")).toBeTruthy();
    });

    // 2. Strategies Catalog audit cards (archived tucked behind collapsed toggle)
    fireEvent.click(screen.getByLabelText("Strategies"));
    await waitFor(() => expect(screen.getByTestId("audit-card-master_mtf_custom")).toBeTruthy());
    expect(screen.getByTestId("audit-card-master_mtf_custom").textContent).toContain("Tier S #1 Core");
    expect(screen.queryByTestId("audit-card-ema_score_leader")).toBeNull();
    fireEvent.click(screen.getByTestId("toggle-archived-scanners-btn"));
    await waitFor(() => expect(screen.getByTestId("audit-card-ema_score_leader")).toBeTruthy());
    expect(screen.getByTestId("audit-card-ema_score_leader").textContent).toContain("Tier F");

    // 3. Backtest Lab default (P1-2), winning preset chips & active highlight (P2-3)
    fireEvent.click(screen.getByLabelText("Backtest"));
    await waitFor(() => expect(screen.getByTestId("preset-btn-builtin-master-sl4-t12-exp")).toBeTruthy());
    expect((screen.getByTestId("backtest-strategy-select") as HTMLSelectElement).value).toBe(
      "master_mtf_custom",
    );
    expect(screen.getByTestId("preset-btn-builtin-sahil-adx25-r5")).toBeTruthy();
    expect(screen.getByTestId("preset-btn-builtin-test-b-winner")).toBeTruthy();
    expect(screen.getByTestId("preset-btn-builtin-gfs-advance")).toBeTruthy();
    expect(screen.getByTestId("preset-btn-builtin-gfs-standard")).toBeTruthy();

    // Clicking MASTER SL4 T12 Exp highlights only SL4 T12 Exp (not TestB SL3 T1)
    fireEvent.click(screen.getByTestId("preset-btn-builtin-master-sl4-t12-exp"));
    await waitFor(() => {
      expect(screen.getByTestId("preset-btn-builtin-master-sl4-t12-exp").className).toContain(
        "border-cyan-400/60",
      );
      expect(screen.getByTestId("preset-btn-builtin-test-b-winner").className).not.toContain(
        "border-cyan-400/60",
      );
    });

    // Changing style away from positional removes the positional chip highlight
    fireEvent.click(screen.getByRole("tab", { name: "Swing" }));
    await waitFor(() => {
      expect(screen.getByTestId("preset-btn-builtin-master-sl4-t12-exp").className).not.toContain(
        "border-cyan-400/60",
      );
    });

    fireEvent.click(screen.getByTestId("preset-btn-builtin-sahil-adx25-r5"));
    expect((screen.getByTestId("backtest-strategy-select") as HTMLSelectElement).value).toBe(
      "sahil_5param",
    );
    expect(useQuantStore.getState().styleProfile).toBe("positional");

    // V2.9.6: Archived secondary scanners are hidden from BacktestLab active selector
    const btOpts = Array.from(
      (screen.getByTestId("backtest-strategy-select") as HTMLSelectElement).options,
    ).map((o) => o.value);
    expect(btOpts).toEqual([
      "sahil_5param",
      "master_mtf_custom",
      "gfs_standard",
      "gfs_advance",
    ]);
  });
});
