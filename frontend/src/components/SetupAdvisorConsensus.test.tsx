import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { QuantPulseApiClient } from "../api/client";
import type { SetupEvaluateResponse } from "../types/api";
import { SetupAdvisor } from "./SetupAdvisor";

afterEach(() => {
  cleanup();
});

function makeEval(dir: "LONG" | "SHORT", ep: number, sl: number, tp1: number, verdict: "ENTER_CONFIRMED" | "WAIT_FOR_CONFIRMATION" | "IGNORE_AVOID") {
  return {
    direction: dir,
    verdict,
    verdict_label: verdict.replace(/_/g, " "),
    verdict_summary: `Summary ${ep}`,
    tf_score: 3,
    action_plan: {
      entry_price: ep,
      confirm_level: null,
      confirm_status: "CONFIRMED",
      stop_loss: sl,
      sl_pct: 4.0,
      lot1_target: tp1,
      lot1_rr: 2.0,
      lot2_trail_rule: "Daily Swing Low",
      risk_per_share: ep - sl,
      one_r_inr: 19230,
      recommended_qty: 250,
      recommended_lots: 1,
      position_notional_inr: ep * 250,
      sizing_note: "1 lot",
    },
    divergence: {
      htf_label: "1W",
      ltf_label: "1D",
      htf_div: "NONE",
      ltf_div: "NONE",
      primary_tag: "NONE",
      divergence_priority: 0,
      divergence_suggestion: "NEUTRAL" as const,
      divergence_note: "No divergence",
      is_opposing: false,
    },
    regime_status: "REGIME_OK",
    rule_checks: [],
    next_trigger_watch: null,
  };
}

describe("SetupAdvisor — V2.9.6 4-Primary Lineup & ALL_STRATEGIES Consensus", () => {
  it("lists only ALL_STRATEGIES + 4 primary strategies, renders consensus banner & 4-row table, and switches levels on click", async () => {
    const mockRes: SetupEvaluateResponse = {
      symbol: "INFY",
      segment: "FNO",
      strategy_key: "master_mtf_custom",
      strategy_label: "MASTER MTF (Custom)",
      style_profile: "positional",
      evaluated_at_bar_close_iso: "2026-12-24T10:00:00+00:00",
      last_close_price: 1498,
      lot_size: 250,
      data_mode: "MTF_1D_EXEC",
      recommended_direction: "LONG",
      mode: "ALL_STRATEGIES",
      evaluations: [makeEval("LONG", 1500, 1440, 1620, "ENTER_CONFIRMED")],
      consensus: {
        majority_direction: "LONG",
        long_votes: 3,
        short_votes: 0,
        neutral_avoid_count: 1,
        total_strategies: 4,
        long_score: 6.5,
        short_score: 0,
        tier_s_conflict: false,
        lead_strategy_key: "master_mtf_custom",
        lead_strategy_label: "MASTER MTF (Custom)",
      },
      all_strategy_results: [
        {
          strategy_key: "master_mtf_custom",
          strategy_label: "MASTER MTF (Custom)",
          audit_tier: "TIER_S",
          preset_name: "SL4 T12 Expansion",
          style_profile: "positional",
          exec_tf: "1D",
          timeframe_stack: "1W → 1D → 1D",
          recommended_direction: "LONG",
          verdict: "ENTER_CONFIRMED",
          verdict_label: "ENTER / CONFIRMED",
          entry_price: 1500,
          stop_loss: 1440,
          lot1_target: 1620,
          rr_ratio: 2.0,
          sl_pct: 4.0,
          one_r_inr: 19230,
          position_qty: 250,
          reason_summary: "Confirmed",
          is_warning: false,
          evaluations: [makeEval("LONG", 1500, 1440, 1620, "ENTER_CONFIRMED")],
        },
        {
          strategy_key: "sahil_5param",
          strategy_label: "MASTER 5-Param MTF",
          audit_tier: "TIER_S",
          preset_name: "V2.1 ADX",
          style_profile: "positional",
          exec_tf: "1D",
          timeframe_stack: "1W → 1D → 1D",
          recommended_direction: "LONG",
          verdict: "WAIT_FOR_CONFIRMATION",
          verdict_label: "WAIT FOR CONFIRMATION",
          entry_price: 1525,
          stop_loss: 1465,
          lot1_target: 1615,
          rr_ratio: 1.5,
          sl_pct: 3.9,
          one_r_inr: 19230,
          position_qty: 250,
          reason_summary: "Wait trigger",
          is_warning: false,
          evaluations: [makeEval("LONG", 1525, 1465, 1615, "WAIT_FOR_CONFIRMATION")],
        },
        {
          strategy_key: "gfs_standard",
          strategy_label: "GFS Standard (RSI 40)",
          audit_tier: "TIER_A",
          preset_name: "GFS SL4",
          style_profile: "positional",
          exec_tf: "1D",
          timeframe_stack: "1M → 1W → 1D",
          recommended_direction: "LONG",
          verdict: "WAIT_FOR_CONFIRMATION",
          verdict_label: "WAIT FOR CONFIRMATION",
          entry_price: 1510,
          stop_loss: 1445,
          lot1_target: 1640,
          rr_ratio: 2.0,
          sl_pct: 4.3,
          one_r_inr: 19230,
          position_qty: 250,
          reason_summary: "RSI 40 zone",
          is_warning: false,
          evaluations: [makeEval("LONG", 1510, 1445, 1640, "WAIT_FOR_CONFIRMATION")],
        },
        {
          strategy_key: "gfs_advance",
          strategy_label: "GFS Advance (RSI 60)",
          audit_tier: "TIER_A",
          preset_name: "GFS SL4",
          style_profile: "positional",
          exec_tf: "1D",
          timeframe_stack: "1M → 1W → 1D",
          recommended_direction: "NONE",
          verdict: "IGNORE_AVOID",
          verdict_label: "IGNORE / AVOID",
          entry_price: null,
          stop_loss: null,
          lot1_target: null,
          rr_ratio: null,
          sl_pct: null,
          one_r_inr: 19230,
          position_qty: 0,
          reason_summary: "Avoid",
          is_warning: true,
          evaluations: [makeEval("LONG", 1500, 1440, 1620, "IGNORE_AVOID")],
        },
      ],
    };

    const evaluateSetup = vi.fn().mockResolvedValue(mockRes);
    const mockApi = {
      fetchScreenerUniverse: vi.fn().mockResolvedValue({
        exchange: "NSE",
        segment: "FNO",
        interval: "1D",
        count: 1,
        symbols: ["INFY"],
      }),
      evaluateSetup,
    } as unknown as QuantPulseApiClient;

    render(
      <SetupAdvisor
        api={mockApi}
        exchange="NSE"
        defaultSegment="FNO"
        defaultStyle="positional"
      />,
    );

    const sel = screen.getByTestId("advisor-strategy-select") as HTMLSelectElement;
    expect(Array.from(sel.options).map((o) => o.value)).toEqual([
      "ALL_STRATEGIES",
      "master_mtf_custom",
      "sahil_5param",
      "gfs_standard",
      "gfs_advance",
    ]);

    fireEvent.change(sel, { target: { value: "ALL_STRATEGIES" } });
    fireEvent.change(screen.getByTestId("advisor-symbol-input"), { target: { value: "INFY" } });
    fireEvent.click(screen.getByTestId("advisor-evaluate-btn"));

    const banner = await screen.findByTestId("advisor-consensus-banner");
    expect(banner.textContent).toContain("MAJORITY LONG (3/4)");
    expect(banner.textContent).toContain("Lead: MASTER MTF (Custom)");

    const table = screen.getByTestId("advisor-all-strategies-table");
    expect(table.textContent).toContain("MASTER MTF (Custom)");
    expect(table.textContent).toContain("MASTER 5-Param MTF");
    expect(table.textContent).toContain("GFS Standard (RSI 40)");
    expect(table.textContent).toContain("GFS Advance (RSI 60)");
    expect(table.textContent).toContain("Bull Satellite");

    // Default verdict banner uses Lead strategy (1500.00)
    expect(screen.getByTestId("advisor-verdict-banner").textContent).toContain("MASTER MTF (Custom)");

    // Clicking sahil_5param row switches inspected verdict banner & levels to 1525.00
    fireEvent.click(screen.getByTestId("advisor-consensus-row-sahil_5param"));
    await waitFor(() => {
      expect(screen.getByTestId("advisor-verdict-banner").textContent).toContain("MASTER 5-Param MTF");
      expect(screen.getByTestId("advisor-verdict-banner").textContent).toContain("WAIT FOR CONFIRMATION");
      expect(document.body.textContent).toContain("₹1525.00");
      expect(document.body.textContent).toContain(
        "Strategy Rule-by-Rule Audit (MASTER 5-Param MTF)",
      );
    });
  });
});
