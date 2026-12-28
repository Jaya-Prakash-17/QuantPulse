import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { QuantPulseApiClient } from "../api/client";
import type { PaperTradesListResponse, RiskStateResponse } from "../types/api";
import { RiskJournalScreen } from "./RiskJournalScreen";

afterEach(() => {
  cleanup();
});

const baseRisk: RiskStateResponse = {
  state: {
    strategy_key: "sahil_5param",
    style_profile: "positional",
    total_capital: 1_000_000,
    risk_mode: "CONSERVATIVE",
    logged_losses_count: 0,
    system_accuracy_pct: 21,
    current_loss_streak: 0,
    circuit_state: "INDIFFERENT",
    current_obs_pct: 0.19,
    current_oas: 520,
    current_r_value: 1923,
    size_multiplier: 1.0,
  },
  matrix_13_tiers: [],
  audit_log: [],
};

const baseTrades: PaperTradesListResponse = {
  fill_badge: "PAPER TRADING — SIMULATED FILLS",
  last_reconcile: {
    ran_at_utc: "2026-12-28T04:00:00+00:00",
    trigger: "startup",
    checked: 2,
    filled: 1,
    lot1_booked: 0,
    closed: 1,
    expired: 0,
    updated_trade_ids: [1, 2],
    error: null,
  },
  trades: [],
};

describe("RiskJournalScreen — V2.9.4 Manual Entry & Reconcile Pill", () => {
  it("renders last_reconcile startup pill and submits OPEN and CLOSED manual trades", async () => {
    const addManualTrade = vi
      .fn()
      .mockResolvedValueOnce({
        trade_id: 101,
        symbol: "RELIANCE",
        status: "OPEN",
        fill_badge: "PAPER TRADING — SIMULATED FILLS",
        entry_price: 1300,
        net_pnl: null,
        realized_r: null,
        behavior_penalty: 0,
        warning: null,
      })
      .mockResolvedValueOnce({
        trade_id: 102,
        symbol: "TCS",
        status: "CLOSED",
        fill_badge: "PAPER TRADING — SIMULATED FILLS",
        entry_price: 3200,
        net_pnl: 4500,
        realized_r: 1.5,
        behavior_penalty: 0,
        warning: null,
      });

    const mockApi = {
      fetchRiskState: vi.fn().mockResolvedValue(baseRisk),
      fetchPaperTrades: vi.fn().mockResolvedValue(baseTrades),
      fetchFnoLotSize: vi.fn().mockResolvedValue({
        symbol: "RELIANCE",
        segment: "FNO",
        lot_size: 250,
        next_lot_size: null,
        far_lot_size: null,
        effective_month: "2026-12",
        monthly_lots: {},
        source: "NSE_TEST",
      }),
      addManualTrade,
    } as unknown as QuantPulseApiClient;

    render(<RiskJournalScreen api={mockApi} styleProfile="positional" />);

    const pill = await screen.findByTestId("last-reconcile-pill");
    expect(pill.textContent).toContain("Auto-reconciled on start");
    expect(pill.textContent).toContain("2 updated");

    // 1) Submit OPEN manual trade
    fireEvent.click(screen.getByTestId("add-manual-trade-btn"));
    expect(screen.getByTestId("manual-trade-modal")).toBeTruthy();

    fireEvent.change(screen.getByLabelText("Symbol"), { target: { value: "RELIANCE" } });
    fireEvent.change(screen.getByLabelText("Entry Price"), { target: { value: "1300" } });
    fireEvent.change(screen.getByLabelText("Initial SL"), { target: { value: "1250" } });
    fireEvent.change(screen.getByLabelText(/Quantity/i), { target: { value: "20" } });
    fireEvent.click(screen.getByTestId("submit-manual-trade-btn"));

    await waitFor(() => {
      expect(addManualTrade).toHaveBeenCalledTimes(1);
    });
    expect(addManualTrade.mock.calls[0][0]).toMatchObject({
      status_mode: "OPEN",
      symbol: "RELIANCE",
      segment: "CASH",
      direction: "LONG",
      entry_price: 1300,
      initial_sl: 1250,
      total_qty: 20,
    });
    expect(await screen.findByRole("status")).toBeTruthy();

    // 2) Submit CLOSED historical manual trade
    fireEvent.click(screen.getByTestId("add-manual-trade-btn"));
    fireEvent.click(screen.getByTestId("manual-mode-CLOSED"));
    fireEvent.change(screen.getByLabelText("Symbol"), { target: { value: "TCS" } });
    fireEvent.change(screen.getByLabelText("Entry Price"), { target: { value: "3200" } });
    fireEvent.change(screen.getByLabelText("Initial SL"), { target: { value: "3100" } });
    fireEvent.change(screen.getByLabelText(/Quantity/i), { target: { value: "50" } });
    fireEvent.change(screen.getByLabelText("Exit Price"), { target: { value: "3300" } });
    fireEvent.click(screen.getByTestId("submit-manual-trade-btn"));

    await waitFor(() => {
      expect(addManualTrade).toHaveBeenCalledTimes(2);
    });
    expect(addManualTrade.mock.calls[1][0]).toMatchObject({
      status_mode: "CLOSED",
      symbol: "TCS",
      exit_price: 3300,
      update_risk_state: true,
    });
  });
});
