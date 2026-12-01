import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeAll, describe, expect, it, vi } from "vitest";

import App from "./App";
import { QuantPulseApiClient } from "./api/client";

beforeAll(() => {
  Object.defineProperty(HTMLCanvasElement.prototype, "getContext", {
    configurable: true,
    value: () => null,
  });
});

afterEach(() => {
  cleanup();
});

function createMockFetch(options?: {
  circuitState?: "INDIFFERENT" | "QUIT";
  approveSize?: boolean;
  withSignals?: boolean;
  withTrades?: boolean;
  emptyChart?: boolean;
  delayMs?: number;
}) {
  const stageCalls: unknown[] = [];
  const settingsPatches: unknown[] = [];
  const capaUnlocks: unknown[] = [];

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
        total_qty: 18,
        lot1_qty: 9,
        lot2_qty: 9,
        lots_count: 2,
        split_mode: "TWO_LOT_SPLIT",
        warning: null,
        planned_r_rupees: 20000,
        effective_r_rupees: 20000,
        notional_value: 60150.6,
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

    if (url.includes("/api/v1/backtest/runs")) {
      return jsonResp([]);
    }

    if (url.endsWith("/api/v1/backtest/run")) {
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

  return { fetchMock, stageCalls, settingsPatches, capaUnlocks };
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
    expect(screen.getByText("12-Metric Sahil P&L Audit (All / Long / Short)")).toBeTruthy();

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
    await waitFor(() => expect(screen.getByTestId("screen-datalake-health")).toBeTruthy());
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
});
