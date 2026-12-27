import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeAll, afterEach, describe, expect, it, vi } from "vitest";

import type { QuantPulseApiClient } from "../api/client";
import { useQuantStore } from "../store/useQuantStore";
import type { BacktestReportResponse } from "../types/api";
import { BacktestLab } from "./BacktestLab";

beforeAll(() => {
  if (typeof globalThis.ResizeObserver === "undefined") {
    globalThis.ResizeObserver = class ResizeObserver {
      observe() {}
      unobserve() {}
      disconnect() {}
    } as unknown as typeof ResizeObserver;
  }
});

afterEach(() => {
  cleanup();
  useQuantStore.setState({ styleProfile: "positional" });
});

describe("BacktestLab — V2.9 Options Buying Mode", () => {
  it("auto-switches intraday styles to positional, sends options_config, and renders audit banner + option columns", async () => {
    useQuantStore.setState({ styleProfile: "swing_core" });

    const mockReport: BacktestReportResponse = {
      overview: {
        symbol: "RELIANCE",
        segment: "OPTIONS" as "FNO",
        style_profile: "positional",
        exec_tf: "1D",
        instrument_mode: "OPTIONS_BUY",
        initial_capital: 1_000_000,
        final_equity: 1_042_500,
        net_profit: 42_500,
        net_profit_pct: 4.25,
        max_drawdown_pct: 1.8,
        total_trades: 1,
        win_rate_pct: 100,
        profit_factor: null,
        skewness: null,
        coeff_of_variation: null,
        cv_status: "Insufficient Data",
        expense_ratio_gross_pct: 1.2,
        equity_curve: [
          { time: "2026-12-01T03:45:00+00:00", equity: 1_000_000, drawdown_pct: 0 },
          { time: "2026-12-10T10:00:00+00:00", equity: 1_042_500, drawdown_pct: 0 },
        ],
        options_audit: {
          total_signals_replayed: 3,
          trades_executed: 1,
          real_bhavcopy_exit_count: 1,
          real_bhavcopy_exit_pct: 100,
          bs_drift_fallback_count: 0,
          expiry_cutoff_count: 0,
          skipped_no_data_count: 1,
          skipped_illiquid_count: 1,
          skipped_ivp_count: 0,
          skipped_capital_count: 0,
          avg_entry_ivp: 42.5,
          avg_entry_dte: 28,
          avg_option_lots: 2,
        },
      },
      options_audit: {
        total_signals_replayed: 3,
        trades_executed: 1,
        real_bhavcopy_exit_count: 1,
        real_bhavcopy_exit_pct: 100,
        bs_drift_fallback_count: 0,
        expiry_cutoff_count: 0,
        skipped_no_data_count: 1,
        skipped_illiquid_count: 1,
        skipped_ivp_count: 0,
        skipped_capital_count: 0,
        avg_entry_ivp: 42.5,
        avg_entry_dte: 28,
        avg_option_lots: 2,
      },
      performance_summary: {},
      list_of_trades: [
        {
          trade_id: 1,
          symbol: "RELIANCE",
          segment: "OPTIONS" as "FNO",
          direction: "LONG",
          signal_time_utc: "2026-12-01T03:45:00+00:00",
          entry_time_utc: "2026-12-01T03:45:00+00:00",
          exit_time_utc: "2026-12-10T10:00:00+00:00",
          entry_price: 42.0,
          initial_sl: 1260.0,
          lot1_target: 1380.0,
          total_qty: 1000,
          lot1_qty: 0,
          lot2_qty: 1000,
          lot1_exit_price: null,
          lot2_exit_price: 85.0,
          exit_reason: "BREAKEVEN_TRAIL_SL",
          breakeven_trailed: false,
          gross_pnl: 43_000,
          total_charges: 500,
          slippage_rupees: 1200,
          net_pnl: 42_500,
          planned_r_rupees: 19_230,
          realized_r: 2.21,
          contract_name: "RELIANCE 29DEC26 1300 CE",
          expiry_date: "2026-12-29",
          strike_price: 1300,
          option_type: "CE",
          option_lots: 2,
          lot_size: 500,
          entry_premium: 42.0,
          exit_premium: 85.0,
          entry_iv_pct: 24.5,
          entry_ivp: 42.5,
          entry_dte: 28,
          exit_pricing_source: "BHAVCOPY_REAL",
        },
      ],
      properties: { instrument_mode: "OPTIONS_BUY" },
      monte_carlo: {
        n_runs: 10_000,
        mode: "bootstrap",
        sizing_mode: "fixed_R",
        random_seed: 42,
        initial_capital: 1_000_000,
        horizon_trades: 1,
        terminal_p5: 1_042_500,
        terminal_p25: 1_042_500,
        terminal_p50: 1_042_500,
        terminal_p75: 1_042_500,
        terminal_p95: 1_042_500,
        equity_band_p5: [1_000_000],
        equity_band_p50: [1_000_000],
        equity_band_p95: [1_000_000],
        max_drawdown_p95_pct: 0,
        max_drawdown_p99_pct: 0,
        sim_p_alert_streak: 0,
        sim_p_react_streak: 0,
        sim_p_quit_streak: 0,
        methodology_note: "Test",
      },
      warnings: [],
      data_hash: "abc",
      engine_version: "2.0.0",
      cost_schedule_version: "2026-04-01",
      random_seed: 42,
    };

    const runBacktest = vi.fn().mockResolvedValue(mockReport);
    const mockApi = {
      fetchBacktestRuns: vi.fn().mockResolvedValue([]),
      fetchFnoLotSize: vi.fn().mockResolvedValue({
        symbol: "RELIANCE",
        segment: "FNO",
        lot_size: 500,
        source: "NSE_OFFICIAL",
        effective_month: "DEC-26",
        next_lot_size: null,
      }),
      fetchChartSeries: vi.fn().mockResolvedValue({ candles: [] }),
      runBacktest,
    } as unknown as QuantPulseApiClient;

    render(
      <BacktestLab
        api={mockApi}
        exchange="NSE"
        segment="FNO"
        styleProfile="swing_core"
        initialSymbol="RELIANCE"
      />,
    );

    fireEvent.click(screen.getByTestId("bt-inst-options"));
    expect(useQuantStore.getState().styleProfile).toBe("positional");
    expect(screen.getByTestId("bt-options-guardrails-bar")).toBeTruthy();

    fireEvent.change(screen.getByTestId("opt-strike-tier"), { target: { value: "ITM_1" } });
    fireEvent.change(screen.getByTestId("opt-max-ivp"), { target: { value: "70" } });

    await waitFor(() => {
      expect(screen.getByTestId("run-backtest-btn").textContent).toContain("Run Backtest");
    });
    fireEvent.click(screen.getByTestId("run-backtest-btn"));

    await waitFor(() => {
      expect(runBacktest).toHaveBeenCalledTimes(1);
    });
    const sentPayload = runBacktest.mock.calls[0][0];
    expect(sentPayload.instrument_mode).toBe("OPTIONS_BUY");
    expect(sentPayload.options_config.strike_tier).toBe("ITM_1");
    expect(sentPayload.options_config.max_entry_ivp).toBe(70);

    await waitFor(() => {
      expect(screen.getByTestId("options-audit-banner")).toBeTruthy();
    });
    expect(screen.getByTestId("options-audit-banner").textContent).toContain("100.0%");
    expect(screen.getByTestId("options-audit-banner").textContent).toContain("Avg Entry IVP: 42.5%");

    fireEvent.click(screen.getByRole("tab", { name: "List of Trades" }));
    await waitFor(() => {
      expect(screen.getByTestId("bt-trade-row-1").textContent).toContain(
        "RELIANCE 29DEC26 1300 CE",
      );
    });
    expect(screen.getByTestId("bt-trade-row-1").textContent).toContain("BHAVCOPY_REAL");
    expect(screen.getByTestId("bt-trade-row-1").textContent).toContain("IVP 43%");
  });

  it("shows <15,000 max-lot warning banner, applies 1-click recommended sizing, and hints on zero-trade capital skips", async () => {
    const zeroReport: BacktestReportResponse = {
      overview: {
        symbol: "RELIANCE",
        segment: "OPTIONS" as "FNO",
        style_profile: "positional",
        exec_tf: "1D",
        instrument_mode: "OPTIONS_BUY",
        initial_capital: 1_000_000,
        final_equity: 1_000_000,
        net_profit: 0,
        net_profit_pct: 0,
        max_drawdown_pct: 0,
        total_trades: 0,
        win_rate_pct: 0,
        profit_factor: null,
        skewness: null,
        coeff_of_variation: null,
        cv_status: "Insufficient Data",
        expense_ratio_gross_pct: null,
        equity_curve: [],
        options_audit: {
          total_signals_replayed: 5,
          trades_executed: 0,
          real_bhavcopy_exit_count: 0,
          real_bhavcopy_exit_pct: 0,
          bs_drift_fallback_count: 0,
          expiry_cutoff_count: 0,
          skipped_no_data_count: 0,
          skipped_illiquid_count: 0,
          skipped_ivp_count: 0,
          skipped_capital_count: 5,
          avg_entry_ivp: null,
          avg_entry_dte: null,
          avg_option_lots: null,
        },
      },
      options_audit: {
        total_signals_replayed: 5,
        trades_executed: 0,
        real_bhavcopy_exit_count: 0,
        real_bhavcopy_exit_pct: 0,
        bs_drift_fallback_count: 0,
        expiry_cutoff_count: 0,
        skipped_no_data_count: 0,
        skipped_illiquid_count: 0,
        skipped_ivp_count: 0,
        skipped_capital_count: 5,
        avg_entry_ivp: null,
        avg_entry_dte: null,
        avg_option_lots: null,
      },
      performance_summary: {},
      list_of_trades: [],
      properties: {},
      monte_carlo: {
        n_runs: 0,
        mode: "bootstrap",
        sizing_mode: "fixed_R",
        random_seed: 42,
        initial_capital: 1_000_000,
        horizon_trades: 0,
        terminal_p5: 1_000_000,
        terminal_p25: 1_000_000,
        terminal_p50: 1_000_000,
        terminal_p75: 1_000_000,
        terminal_p95: 1_000_000,
        equity_band_p5: [],
        equity_band_p50: [],
        equity_band_p95: [],
        max_drawdown_p95_pct: 0,
        max_drawdown_p99_pct: 0,
        sim_p_alert_streak: 0,
        sim_p_react_streak: 0,
        sim_p_quit_streak: 0,
        methodology_note: "",
      },
      warnings: [],
      data_hash: "z",
      engine_version: "2.0.0",
      cost_schedule_version: "2026-04-01",
      random_seed: 42,
    };
    const runBacktest = vi.fn().mockResolvedValue(zeroReport);
    const mockApi = {
      fetchBacktestRuns: vi.fn().mockResolvedValue([]),
      fetchFnoLotSize: vi.fn().mockResolvedValue({
        symbol: "RELIANCE",
        segment: "FNO",
        lot_size: 500,
        source: "NSE_OFFICIAL",
        effective_month: "DEC-26",
        next_lot_size: null,
      }),
      fetchChartSeries: vi.fn().mockResolvedValue({ candles: [] }),
      runBacktest,
    } as unknown as QuantPulseApiClient;

    render(
      <BacktestLab
        api={mockApi}
        exchange="NSE"
        segment="FNO"
        styleProfile="positional"
        initialSymbol="RELIANCE"
      />,
    );

    fireEvent.click(screen.getByTestId("bt-inst-options"));
    // Default ₹10L + CONSERVATIVE + RISK_1R + 5% + 40% SL -> ₹4,808 max lot cost
    const warn = screen.getByTestId("opt-sizing-warning");
    expect(warn.textContent).toContain("₹4,808");
    expect(screen.getByTestId("opt-budget-pill").textContent).toContain("₹4,808");

    await waitFor(() => {
      expect(screen.getByTestId("run-backtest-btn").textContent).toContain("Run Backtest");
    });
    fireEvent.click(screen.getByTestId("run-backtest-btn"));
    await waitFor(() => {
      expect(screen.getByTestId("opt-zero-cap-hint")).toBeTruthy();
    });
    expect(screen.getByTestId("opt-zero-cap-hint").textContent).toContain("5");

    // 1-click fix switches to CAPITAL_PCT 10% + DEDICATED_RISK -> ₹1,00,000 max lot cost
    fireEvent.click(screen.getByTestId("opt-use-recommended-sizing"));
    expect((screen.getByTestId("opt-sizing-mode") as HTMLSelectElement).value).toBe("CAPITAL_PCT");
    expect((screen.getByTestId("opt-max-cap-pct") as HTMLInputElement).value).toBe("10.0");
    expect(screen.queryByTestId("opt-sizing-warning")).toBeNull();
    expect(screen.getByTestId("opt-budget-pill").textContent).toContain("₹1,00,000");
  });
});
