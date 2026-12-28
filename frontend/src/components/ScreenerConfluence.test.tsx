import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeAll, describe, expect, it, vi } from "vitest";

import type { QuantPulseApiClient } from "../api/client";
import { useQuantStore } from "../store/useQuantStore";
import type { ConfluenceMatchSummary, ScreenerSignalRow } from "../types/api";
import { ScreenerDashboard } from "./ScreenerDashboard";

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
  useQuantStore.setState({
    screenerSignals: [],
    strategyKey: "ALL_STRATEGIES",
    screenerSelectedSymbol: null,
  });
});

describe("ScreenerDashboard — V2.9.5 Multi-Strategy Confluence Breakdown", () => {
  it("renders 3x confluence breakdown card with timeframes & opposing conflict and switches active row on click", async () => {
    const matches: ConfluenceMatchSummary[] = [
      {
        strategy_key: "master_mtf_custom",
        strategy_label: "MASTER MTF (Custom)",
        preset_name: "SL4 T12 Expansion",
        audit_tier: "TIER_S",
        style_profile: "positional",
        exec_tf: "1D",
        timeframe_stack: "1W → 1D → 1D",
        direction: "LONG",
        suitability_verdict: "BUY_NOW",
        entry_price: 1500,
        stop_loss: 1440,
        tp1_price: 1620,
        rr_ratio: 2.0,
      },
      {
        strategy_key: "sahil_5param",
        strategy_label: "MASTER 5-Param MTF",
        preset_name: "V2.1 ADX 25-75",
        audit_tier: "TIER_A",
        style_profile: "positional",
        exec_tf: "1D",
        timeframe_stack: "1W → 1D → 1D",
        direction: "LONG",
        suitability_verdict: "WAIT_BREAKOUT",
        entry_price: 1510,
        stop_loss: 1450,
        tp1_price: 1600,
        rr_ratio: 1.5,
      },
      {
        strategy_key: "gfs_standard",
        strategy_label: "GFS Standard (RSI 40)",
        preset_name: "GFS Daily",
        audit_tier: "TIER_A",
        style_profile: "positional",
        exec_tf: "1D",
        timeframe_stack: "1M → 1W → 1D",
        direction: "LONG",
        suitability_verdict: "WATCHLIST",
        entry_price: 1505,
        stop_loss: 1435,
        tp1_price: 1645,
        rr_ratio: 2.0,
      },
    ];

    const opposing: ConfluenceMatchSummary[] = [
      {
        strategy_key: "adx_3atr_swing",
        strategy_label: "ADX + 3xATR Swing",
        preset_name: "Swing",
        audit_tier: "TIER_B",
        style_profile: "positional",
        exec_tf: "1D",
        timeframe_stack: "1W → 1D → 1D",
        direction: "SHORT",
        suitability_verdict: "WATCHLIST",
        entry_price: 1495,
        stop_loss: 1555,
        tp1_price: 1375,
        rr_ratio: 2.0,
      },
    ];

    const baseRow: Omit<ScreenerSignalRow, "strategy_key" | "strategy_label" | "entry_price" | "stop_loss" | "lot1_target" | "tp1_price" | "rr_ratio" | "suitability_verdict" | "audit_tier"> = {
      symbol: "INFY",
      segment: "FNO",
      style_profile: "positional",
      direction: "LONG",
      bar_state: "CONFIRMED",
      status: "SIGNAL_FIRED",
      tf_score: 3,
      adx_14: 32,
      rsi_5: 28,
      atr_value: 14,
      obv_status: "PASS",
      price_action_tag: "MORNING_STAR",
      bar_close_time_utc: "2026-12-24T10:00:00+00:00",
      multi_strategy_confluence_count: 3,
      confluence_matches: matches,
      opposing_strategy_matches: opposing,
    };

    const signals: ScreenerSignalRow[] = [
      {
        ...baseRow,
        strategy_key: "master_mtf_custom",
        strategy_label: "MASTER MTF (Custom)",
        audit_tier: "TIER_S",
        suitability_verdict: "BUY_NOW",
        entry_price: 1500,
        stop_loss: 1440,
        lot1_target: 1620,
        tp1_price: 1620,
        rr_ratio: 2.0,
      },
      {
        ...baseRow,
        strategy_key: "sahil_5param",
        strategy_label: "MASTER 5-Param MTF",
        audit_tier: "TIER_A",
        suitability_verdict: "WAIT_BREAKOUT",
        entry_price: 1510,
        stop_loss: 1450,
        lot1_target: 1600,
        tp1_price: 1600,
        rr_ratio: 1.5,
      },
      {
        ...baseRow,
        strategy_key: "gfs_standard",
        strategy_label: "GFS Standard (RSI 40)",
        audit_tier: "TIER_A",
        suitability_verdict: "WATCHLIST",
        entry_price: 1505,
        stop_loss: 1435,
        lot1_target: 1645,
        tp1_price: 1645,
        rr_ratio: 2.0,
      },
    ];

    useQuantStore.setState({
      screenerSignals: signals,
      strategyKey: "ALL_STRATEGIES",
      screenerSelectedSymbol: "INFY",
    });

    const mockApi = {
      fetchWatchlists: vi.fn().mockResolvedValue([]),
      fetchPaperTrades: vi.fn().mockResolvedValue({ fill_badge: "PAPER", trades: [] }),
      fetchScannerStrategies: vi.fn().mockResolvedValue([
        {
          key: "ALL_STRATEGIES",
          label: "ALL-Strategies",
          description: "Unified",
          default_style: "positional",
          eod_compatible: true,
        },
      ]),
      fetchScreenerUniverse: vi.fn().mockResolvedValue({
        exchange: "NSE",
        segment: "FNO",
        interval: "1D",
        count: 1,
        symbols: ["INFY"],
      }),
      fetchChartSeries: vi.fn().mockResolvedValue({
        symbol: "INFY",
        interval: "1D",
        obv_state: "CLOSED",
        candles: [],
      }),
      fetchFnoLotSize: vi.fn().mockResolvedValue({
        symbol: "INFY",
        segment: "FNO",
        lot_size: 400,
        next_lot_size: null,
        far_lot_size: null,
        effective_month: "2026-12",
        monthly_lots: {},
        source: "NSE_TEST",
      }),
      previewPositionSize: vi.fn().mockResolvedValue({
        approved: true,
        rejection_reason: null,
        total_qty: 400,
        lot1_qty: 0,
        lot2_qty: 400,
        lots_count: 1,
        split_mode: "SINGLE_LOT_FALLBACK",
        warning: null,
        planned_r_rupees: 24000,
        effective_r_rupees: 24000,
        notional_value: 600000,
      }),
    } as unknown as QuantPulseApiClient;

    render(
      <ScreenerDashboard
        api={mockApi}
        exchange="NSE"
        segment="FNO"
        styleProfile="positional"
        isFeedStale={false}
        circuitState="INDIFFERENT"
        latestTicks={{}}
        onSelectStyle={vi.fn()}
        onInspectSymbol={vi.fn()}
      />,
    );

    const card = await screen.findByTestId("confluence-breakdown-card");
    expect(card.textContent).toContain("INFY • 3× LONG Confluence");
    expect(card.textContent).toContain("3 Tier-S/A");
    expect(card.textContent).toContain("MASTER MTF (Custom)");
    expect(card.textContent).toContain("MASTER 5-Param MTF");
    expect(card.textContent).toContain("GFS Standard (RSI 40)");
    expect(card.textContent).toContain("1M→1W→1D");
    expect(card.textContent).toContain("1W→1D→1D");

    // Opposing signal warning surfaced cleanly
    const oppWarn = screen.getByTestId("opposing-confluence-warning");
    expect(oppWarn.textContent).toContain("ADX + 3xATR Swing (SHORT [1D])");

    // Click badge tooltip check
    const badges = screen.getAllByTestId("confluence-badge-INFY-LONG");
    expect(badges[0].getAttribute("title")).toContain(
      "3× LONG: MASTER MTF (Custom) [1D], MASTER 5-Param MTF [1D], GFS Standard (RSI 40) [1D]",
    );
    fireEvent.click(badges[0]);

    // Click 2nd strategy inside Confluence Breakdown card -> switches active row & Paper Trade Ticket
    fireEvent.click(screen.getByTestId("confluence-row-sahil_5param"));
    await waitFor(() => {
      expect(document.body.textContent).toContain("INFY • FNO • positional • sahil_5param");
      expect((document.getElementById("ticket-entry") as HTMLInputElement).value).toBe("1510.00");
    });
  });
});
