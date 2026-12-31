import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { QuantPulseApiClient } from "../api/client";
import { useQuantStore } from "../store/useQuantStore";
import type { ChartCandlePoint } from "../types/api";
import { ChartInspector } from "./ChartInspector";

vi.mock("./LightweightChartPanel", () => ({
  LightweightChartPanel: (props: {
    candles: ChartCandlePoint[];
    replayActive?: boolean;
    replayCutMode?: boolean;
    onSelectReplayCut?: (c: ChartCandlePoint) => void;
  }) => (
    <div data-testid="mock-lw-panel" data-replay-active={String(Boolean(props.replayActive))}>
      {props.replayCutMode && props.candles.length > 0 && (
        <button
          type="button"
          data-testid="mock-pick-candle-cut"
          onClick={() => props.onSelectReplayCut?.(props.candles[0])}
        >
          Pick Bar 0
        </button>
      )}
    </div>
  ),
}));

describe("ChartInspector MTF Bar Replay Flow", () => {
  beforeEach(() => {
    window.localStorage.clear();
    useQuantStore.getState().resetChartFx();
  });

  afterEach(() => {
    cleanup();
  });

  it("persists replayCutoffTs and as_of query param across timeframe switches and clears on Exit", async () => {
    const chartUrls: string[] = [];
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/api/v1/charts/")) {
        chartUrls.push(url);
        const tfMatch = url.match(/\/charts\/[^/]+\/[^/]+\/([^/]+)\/([^?]+)/);
        const interval = tfMatch?.[1] ?? "1D";
        const asOfMatch = url.match(/[?&]as_of=([^&]+)/);
        const asOf = asOfMatch ? decodeURIComponent(asOfMatch[1]) : null;
        return new Response(
          JSON.stringify({
            exchange: "NSE",
            segment: "FNO",
            interval,
            symbol: "RELIANCE",
            candles: [
              {
                time: 1764547200,
                open: 100,
                high: 105,
                low: 99,
                close: 104,
                volume: 500,
                is_closed: true,
                bar_close_time_utc: "2025-12-01T10:00:00+00:00",
                trigger_date_ist: "2025-12-01",
              },
              {
                time: 1764633600,
                open: 104,
                high: 109,
                low: 102,
                close: 108,
                volume: 600,
                is_closed: true,
                bar_close_time_utc: "2025-12-02T10:00:00+00:00",
                trigger_date_ist: "2025-12-02",
              },
            ],
            candle_markers: [],
            rsi_divergences: [],
            obv_state: "CONFIRMED",
            as_of: asOf,
            replay_active: Boolean(asOf),
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      return new Response(JSON.stringify({ trades: [], total: 0 }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      });
    });

    const api = new QuantPulseApiClient("", fetchMock as unknown as typeof fetch);
    render(
      <ChartInspector
        api={api}
        symbol="RELIANCE"
        exchange="NSE"
        segment="FNO"
        styleProfile="positional"
        selectedSignal={null}
        isFeedStale={false}
        circuitState={null}
        onBackToScreener={vi.fn()}
        onSymbolChange={vi.fn()}
      />,
    );

    await waitFor(() => expect(screen.getByTestId("chart-replay-btn")).toBeTruthy());
    fireEvent.click(screen.getByTestId("chart-replay-btn"));
    const cutBtn = await screen.findByTestId("mock-pick-candle-cut");
    fireEvent.click(cutBtn);

    // Floating bottom-center pill renders with selected date and TF
    const pill = await screen.findByTestId("chart-replay-pill");
    expect(pill.textContent).toContain("REPLAY • 2025-12-01 (1D)");
    await waitFor(() =>
      expect(chartUrls.some((u) => u.includes("/1D/RELIANCE") && u.includes("as_of=2025-12-01"))).toBe(true),
    );

    // Step forward advances to next loaded trading date
    fireEvent.click(screen.getByTestId("replay-step-fwd"));
    await waitFor(() =>
      expect(screen.getByTestId("chart-replay-pill").textContent).toContain("2025-12-02"),
    );

    // Switching TF from 1D -> 1W keeps replay cutoff & passes as_of to 1W fetch
    fireEvent.click(screen.getByTestId("pane-tf-p1-1W"));
    await waitFor(() => {
      expect(screen.getByTestId("chart-replay-pill").textContent).toContain("REPLAY • 2025-12-02 (1W)");
      expect(chartUrls.some((u) => u.includes("/1W/RELIANCE") && u.includes("as_of=2025-12-02"))).toBe(true);
    });

    // Exit clears replay pill and triggers live fetch without as_of
    const beforeExitCount = chartUrls.length;
    fireEvent.click(screen.getByTestId("replay-exit"));
    await waitFor(() => {
      expect(screen.queryByTestId("chart-replay-pill")).toBeNull();
      expect(chartUrls.length).toBeGreaterThan(beforeExitCount);
    });
    expect(chartUrls[chartUrls.length - 1]).not.toContain("as_of=");
  });
});
