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
}) {
  const stageCalls: unknown[] = [];
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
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
          current_loss_streak: state === "QUIT" ? 13 : 0,
          circuit_state: state,
          current_obs_pct: 40,
          current_oas: 13,
          current_r_value: 20000,
          size_multiplier: state === "QUIT" ? 0 : 1,
        },
        matrix_13_tiers: [],
        audit_log: [],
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

    if (url.endsWith("/api/v1/screener/scan")) {
      return jsonResp({
        count: 1,
        signals: [
          {
            symbol: "CUMMINSIND",
            segment: "CASH",
            style_profile: "swing_core",
            direction: "LONG",
            bar_state: "CONFIRMED",
            is_confirmed_entry: true,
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
        ],
      });
    }

    if (url.includes("/api/v1/charts/")) {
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

    return jsonResp({ detail: `Unhandled URL in mock: ${url}` }, 404);
  });

  return { fetchMock, stageCalls };
}

describe("QuantPulse Phase 8 Frontend", () => {
  it("renders persistent PAPER MODE pill, stale feed banner, and empty watchlist CTA", async () => {
    const { fetchMock } = createMockFetch({ withSignals: false });
    const api = new QuantPulseApiClient("", fetchMock as unknown as typeof fetch);

    render(<App apiClient={api} />);

    expect(screen.getByTestId("paper-mode-pill").textContent).toContain("PAPER MODE");
    expect(screen.getByTestId("feed-stale-banner")).toBeTruthy();

    await waitFor(() => {
      expect(screen.getByTestId("empty-screener-cta")).toBeTruthy();
    });
  });

  it("renders LONG and SHORT signals, Chart Inspector OBV PENDING CLOSE, and attaches CSRF header on stage", async () => {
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

    // Trigger explicit button click to stage paper trade & verify X-QuantPulse-Token attached
    const stageBtn = screen.getByTestId("stage-paper-trade-btn");
    await waitFor(() => {
      expect((stageBtn as HTMLButtonElement).disabled).toBe(false);
    });
    fireEvent.click(stageBtn);

    await waitFor(() => {
      expect(screen.getByTestId("paper-stage-receipt").textContent).toContain("Paper Trade #101 Staged");
    });
    expect(stageCalls.length).toBe(1);
    const headers = stageCalls[0] as Record<string, string>;
    expect(headers["X-QuantPulse-Token"]).toBe("test-boot-token-123");

    // Open Chart Inspector & verify OBV: PENDING CLOSE badge + 5-Param HUD
    fireEvent.click(screen.getByLabelText("Inspect CUMMINSIND MTF chart"));
    await waitFor(() => {
      expect(screen.getByTestId("screen-chart-inspector")).toBeTruthy();
      expect(screen.getByTestId("sahil-5param-hud")).toBeTruthy();
      expect(screen.getByTestId("obv-pending-close-badge").textContent).toContain("OBV: PENDING CLOSE");
    });
  });

  it("enforces QUIT circuit-breaker lock banner + disables paper staging, and shows 0-lot rejection", async () => {
    const { fetchMock } = createMockFetch({
      withSignals: true,
      circuitState: "QUIT",
      approveSize: false,
    });
    const api = new QuantPulseApiClient("", fetchMock as unknown as typeof fetch);

    render(<App apiClient={api} />);

    await waitFor(() => {
      expect(screen.getByTestId("quit-lock-banner")).toBeTruthy();
      expect(screen.getByTestId("zero-lot-rejection").textContent).toContain(
        "INSUFFICIENT_CAPITAL_ZERO_LOTS",
      );
    });

    const stageBtn = screen.getByTestId("stage-paper-trade-btn") as HTMLButtonElement;
    expect(stageBtn.disabled).toBe(true);
  });

  it("ignores shortcuts inside input fields and never stages orders via keyboard", async () => {
    const { fetchMock, stageCalls } = createMockFetch({ withSignals: true });
    const api = new QuantPulseApiClient("", fetchMock as unknown as typeof fetch);

    render(<App apiClient={api} />);
    await waitFor(() => expect(screen.getByText("CUMMINSIND")).toBeTruthy());

    // Pressing "1" outside inputs switches style tab to Trend / Invest ("trend_invest")
    fireEvent.keyDown(window, { key: "1" });
    const trendTab = screen.getByRole("tab", { name: "Trend" });
    expect(trendTab.getAttribute("aria-selected")).toBe("true");

    // Pressing "3" inside search input must NOT switch style tab back to Swing
    const searchInput = screen.getByLabelText("Filter screener symbols");
    searchInput.focus();
    fireEvent.keyDown(searchInput, { key: "3" });
    expect(screen.getByRole("tab", { name: "Trend" }).getAttribute("aria-selected")).toBe("true");

    // Pressing Enter or T never submits a trade directly
    fireEvent.keyDown(window, { key: "t" });
    expect(stageCalls.length).toBe(0);
  });
});
