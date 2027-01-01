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

  it("steps cleanly after switching 1 -> 3V layout during Replay, preserves 1H ISO timestamps, and handles '/' shortcut", async () => {
    const chartUrls: string[] = [];
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/api/v1/charts/")) {
        chartUrls.push(url);
        const tfMatch = url.match(/\/charts\/[^/]+\/[^/]+\/([^/]+)\/([^?]+)/);
        const interval = tfMatch?.[1] ?? "1D";
        const asOfMatch = url.match(/[?&]as_of=([^&]+)/);
        const asOf = asOfMatch ? decodeURIComponent(asOfMatch[1]) : null;
        const candles =
          interval === "1W"
            ? [
                {
                  time: 1763942400,
                  open: 95,
                  high: 102,
                  low: 94,
                  close: 101,
                  volume: 2000,
                  is_closed: true,
                  bar_close_time_utc: "2025-11-28T10:00:00+00:00",
                  trigger_date_ist: "2025-11-24",
                },
                {
                  time: 1764547200,
                  open: 101,
                  high: 112,
                  low: 100,
                  close: 110,
                  volume: 2400,
                  is_closed: true,
                  bar_close_time_utc: "2025-12-05T10:00:00+00:00",
                  trigger_date_ist: "2025-12-01",
                },
                {
                  time: 1765152000,
                  open: 110,
                  high: 118,
                  low: 108,
                  close: 116,
                  volume: 2600,
                  is_closed: true,
                  bar_close_time_utc: "2025-12-12T10:00:00+00:00",
                  trigger_date_ist: "2025-12-08",
                },
              ]
            : interval === "1H"
              ? [
                  {
                    time: 1764647100, // 2025-12-02 09:15 IST
                    open: 104,
                    high: 106,
                    low: 103,
                    close: 105,
                    volume: 300,
                    is_closed: true,
                    bar_close_time_utc: "2025-12-02T04:45:00+00:00", // 10:15 IST
                    trigger_date_ist: "2025-12-02",
                  },
                  {
                    time: 1764650700, // 2025-12-02 10:15 IST
                    open: 105,
                    high: 108,
                    low: 104,
                    close: 107,
                    volume: 350,
                    is_closed: true,
                    bar_close_time_utc: "2025-12-02T05:45:00+00:00", // 11:15 IST
                    trigger_date_ist: "2025-12-02",
                  },
                ]
              : [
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
                ];
        return new Response(
          JSON.stringify({
            exchange: "NSE",
            segment: "FNO",
            interval,
            symbol: "RELIANCE",
            candles,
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
        totalCapital={1250000}
        onBackToScreener={vi.fn()}
        onSymbolChange={vi.fn()}
      />,
    );

    // P2-5: '/' shortcut focuses & selects top symbol input
    const symInput = screen.getByLabelText("Chart symbol") as HTMLInputElement;
    expect(document.activeElement).not.toBe(symInput);
    fireEvent.keyDown(window, { key: "/" });
    expect(document.activeElement).toBe(symInput);
    symInput.blur();

    // Start Replay on 1D at 2025-12-01
    fireEvent.click(screen.getByTestId("chart-replay-btn"));
    fireEvent.click(await screen.findByTestId("mock-pick-candle-cut"));
    await waitFor(() =>
      expect(screen.getByTestId("chart-replay-pill").textContent).toContain("2025-12-01 (1D)"),
    );

    // Switch layout from 1 -> 3V (1M | 1W | 1D) and activate p2 (1W pane)
    fireEvent.click(screen.getByTestId("chart-layout-menu-btn"));
    fireEvent.click(screen.getByTestId("layout-preset-3V"));
    const p2Pane = await screen.findByTestId("chart-pane-p2");
    fireEvent.mouseDown(p2Pane);
    await waitFor(() => {
      expect(screen.getByTestId("chart-replay-pill").textContent).toContain("(1W)");
      expect(
        chartUrls.some((u) => u.includes("/1W/RELIANCE") && u.includes("limit=1000") && !u.includes("as_of=")),
      ).toBe(true);
    });

    // Click step forward: advances cleanly to 2025-12-08!
    fireEvent.click(screen.getByTestId("replay-step-fwd"));
    await waitFor(() =>
      expect(screen.getByTestId("chart-replay-pill").textContent).toContain("2025-12-08 (1W)"),
    );

    // Switch p2 to 1H and pick bar 0 -> preserves full IST ISO timestamp (10:15)!
    fireEvent.click(screen.getByTestId("pane-tf-p2-1H"));
    fireEvent.click(screen.getByTestId("replay-pick-cut"));
    fireEvent.click(await screen.findByTestId("mock-pick-candle-cut"));
    await waitFor(() => {
      expect(screen.getByTestId("chart-replay-pill").textContent).toContain("2025-12-02 10:15 (1H)");
      expect(
        chartUrls.some((u) => u.includes("as_of=2025-12-02T10%3A15%3A00%2B05%3A30")),
      ).toBe(true);
    });
  });
});
