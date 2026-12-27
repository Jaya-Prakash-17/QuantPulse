import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { QuantPulseApiClient } from "../api/client";
import type { SetupEvaluateResponse } from "../types/api";
import { SetupAdvisor } from "./SetupAdvisor";

afterEach(() => {
  cleanup();
});

describe("SetupAdvisor — V2.7 CASH vs. F&O Option Trade Suggester", () => {
  it("renders 3 comparison cards, price source badge, liquidity warning, and triggers EOD refresh", async () => {
    const mockEval: SetupEvaluateResponse = {
      symbol: "RELIANCE",
      segment: "FNO",
      strategy_key: "master_mtf_custom",
      strategy_label: "MASTER MTF (Custom)",
      style_profile: "positional",
      evaluated_at_bar_close_iso: "2026-12-24T10:00:00+00:00",
      last_close_price: 1300.0,
      lot_size: 500,
      data_mode: "MTF_1D_EXEC",
      recommended_direction: "LONG",
      evaluations: [
        {
          direction: "LONG",
          verdict: "ENTER_CONFIRMED",
          verdict_label: "ENTER / CONFIRMED",
          verdict_summary: "Confirmed LONG setup on closed bar.",
          tf_score: 3,
          regime_status: "REGIME_OK",
          action_plan: {
            entry_price: 1300.0,
            stop_loss: 1250.0,
            sl_pct: 3.85,
            lot1_target: 1400.0,
            lot1_rr: 2.0,
            lot2_trail_rule: "5-Bar Daily Swing Low/High",
            risk_per_share: 50.0,
            one_r_inr: 19230.77,
            recommended_qty: 500,
            recommended_lots: 1,
            position_notional_inr: 650000,
            sizing_note: "Single-lot fallback.",
            confirm_level: null,
            confirm_status: "NONE",
          },
          divergence: {
            primary_tag: "NONE",
            htf_div: "NONE",
            ltf_div: "NONE",
            htf_label: "1W",
            ltf_label: "1D",
            is_opposing: false,
            divergence_priority: 0,
            divergence_suggestion: "NEUTRAL",
            divergence_note: "No active RSI(14) divergence",
          },
          rule_checks: [],
          next_trigger_watch: null,
        },
      ],
      trade_suggester: {
        symbol: "RELIANCE",
        direction: "LONG",
        option_type: "CE",
        price_source: "EOD_BHAVCOPY",
        snapshot_date: "2026-12-24",
        expiry_date: "2027-01-26",
        dte_days: 33,
        rollover_dte_days: 7,
        expiry_preference: "auto",
        option_lots: 2,
        recommended_vehicle: "CASH_EQUITY",
        recommendation_reason: "Low option liquidity — prefer CASH equity.",
        stt_sell_pct_used: 0.0015,
        cash: {
          shares: 384,
          capital_required_inr: 499200,
          entry_price: 1300,
          stop_loss: 1250,
          target_1: 1400,
          risk_per_share: 50,
          net_1r_risk_inr: 19200,
          est_charges_inr: 1120,
        },
        atm_option: {
          role: "ATM",
          contract_name: "RELIANCE 26JAN 1300 CE",
          expiry_date: "2027-01-26",
          dte_days: 33,
          strike_price: 1300,
          option_type: "CE",
          lot_size: 500,
          option_lots: 2,
          total_qty: 1000,
          entry_premium: 42.5,
          total_outlay_inr: 42500,
          hard_zero_risk_inr: 42500,
          spot_mapped_sl_price: 18.2,
          spot_mapped_sl_loss_inr: 24300,
          tp1_100pct_price: 85.0,
          tp1_spot_mapped_price: 94.1,
          est_charges_inr: 265,
          iv_pct: 24.5,
          delta: 0.54,
          gamma: 0.0041,
          theta_per_day: -0.78,
          oi: 5000,
          volume: 1000,
          oi_lots: 10,
          volume_lots: 2,
          bid_ask_spread_pct: null,
          liquidity_grade: "ILLIQUID",
          liquidity_warning: "Low option liquidity — prefer CASH equity",
          sl_trigger_note: "Trigger SL on Spot level, not option noise.",
        },
        otm_option: {
          role: "1OTM",
          contract_name: "RELIANCE 26JAN 1320 CE",
          expiry_date: "2027-01-26",
          dte_days: 33,
          strike_price: 1320,
          option_type: "CE",
          lot_size: 500,
          option_lots: 2,
          total_qty: 1000,
          entry_premium: 31.0,
          total_outlay_inr: 31000,
          hard_zero_risk_inr: 31000,
          spot_mapped_sl_price: 12.1,
          spot_mapped_sl_loss_inr: 18900,
          tp1_100pct_price: 62.0,
          tp1_spot_mapped_price: 78.5,
          est_charges_inr: 228,
          iv_pct: 23.8,
          delta: 0.44,
          gamma: 0.0039,
          theta_per_day: -0.72,
          oi: 2000,
          volume: 500,
          oi_lots: 4,
          volume_lots: 1,
          bid_ask_spread_pct: null,
          liquidity_grade: "ILLIQUID",
          liquidity_warning: "Low option liquidity — prefer CASH equity",
          sl_trigger_note: "Trigger SL on Spot level, not option noise.",
        },
      },
    };

    const syncOptionsSnapshot = vi.fn().mockResolvedValue({
      status: "ok",
      source_trade_date: "2026-12-24",
      exists: true,
      snapshot_date: "2026-12-24",
      row_count: 14500,
      symbols_count: 223,
      file_size_kb: 2450.2,
    });
    const evaluateSetup = vi.fn().mockResolvedValue(mockEval);
    const mockApi = {
      fetchScreenerUniverse: vi.fn().mockResolvedValue({ symbols: ["RELIANCE"] }),
      evaluateSetup,
      syncOptionsSnapshot,
      fetchWatchlists: vi.fn().mockResolvedValue([]),
      createWatchlist: vi.fn().mockResolvedValue({}),
    } as unknown as QuantPulseApiClient;

    render(
      <SetupAdvisor
        api={mockApi}
        exchange="NSE"
        defaultSegment="FNO"
        defaultStyle="positional"
      />,
    );

    fireEvent.click(screen.getByTestId("advisor-evaluate-btn"));
    await waitFor(() => {
      expect(screen.getByTestId("advisor-trade-suggester")).toBeTruthy();
    });

    expect(screen.getByTestId("suggester-vehicle-pill").textContent).toContain("PREFER CASH");
    expect(screen.getByTestId("suggester-source-badge").textContent).toContain(
      "EOD (NSE Bhavcopy)",
    );
    expect(screen.getByTestId("suggester-card-cash").textContent).toContain("384 shares");
    expect(screen.getByTestId("suggester-card-atm").textContent).toContain(
      "RELIANCE 26JAN 1300 CE",
    );
    expect(screen.getByTestId("suggester-card-otm").textContent).toContain(
      "RELIANCE 26JAN 1320 CE",
    );
    expect(
      screen.getAllByText(/Low option liquidity — prefer CASH equity/i).length,
    ).toBeGreaterThanOrEqual(2);
    expect(screen.getByText(/Stop-loss is Spot-triggered/i)).toBeTruthy();

    fireEvent.click(screen.getByTestId("suggester-refresh-eod-btn"));
    await waitFor(() => {
      expect(syncOptionsSnapshot).toHaveBeenCalledTimes(1);
    });
  });
});
