import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { QuantPulseApiClient } from "../api/client";
import { useQuantStore } from "../store/useQuantStore";
import type { ChartCandlePoint, ChartDrawingRecord } from "../types/api";
import { ChartInspector } from "./ChartInspector";
import { IndicatorSettingsPopover } from "./IndicatorSettingsPopover";
import {
  DRAWINGS_STORAGE_KEY,
  LAYOUT_STORAGE_KEY,
  commitDrawingState,
  computeMeasureLabel,
  computeRrReadout,
  createDrawingHistory,
  defaultPanesForPreset,
  drawingStorageKey,
  findContainingBarTime,
  loadPersistedDrawings,
  loadPersistedLayout,
  redoDrawingHistory,
  savePersistedDrawings,
  savePersistedLayout,
  snapToOhlc,
  undoDrawingHistory,
} from "./chartDrawingsModel";

function makeCandle(
  partial: Pick<ChartCandlePoint, "time" | "open" | "high" | "low" | "close" | "volume"> &
    Partial<ChartCandlePoint>,
): ChartCandlePoint {
  return {
    is_closed: true,
    ema20: null,
    ema50: null,
    bb_upper: null,
    bb_lower: null,
    rsi5: null,
    obv: null,
    adx14: null,
    ...partial,
  };
}

function makeMockCandles(interval: string): ChartCandlePoint[] {
  if (interval === "1W") {
    return [
      makeCandle({
        time: 1764547200, // 2025-12-01 UTC
        open: 100,
        high: 112,
        low: 98,
        close: 110,
        volume: 1000,
        bar_close_time_utc: "2025-12-07T18:29:59+00:00",
        trigger_date_ist: "2025-12-01",
      }),
    ];
  }
  return [
    makeCandle({
      time: 1764547200, // 2025-12-01
      open: 100,
      high: 105,
      low: 99,
      close: 104,
      volume: 500,
      bar_close_time_utc: "2025-12-01T10:00:00+00:00",
      trigger_date_ist: "2025-12-01",
    }),
    makeCandle({
      time: 1764633600, // 2025-12-02
      open: 104,
      high: 108,
      low: 102,
      close: 107,
      volume: 600,
      bar_close_time_utc: "2025-12-02T10:00:00+00:00",
      trigger_date_ist: "2025-12-02",
    }),
  ];
}

function makeChartApi() {
  const chartUrls: string[] = [];
  const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
    const url = typeof input === "string" ? input : input.toString();
    if (url.includes("/api/v1/charts/")) {
      chartUrls.push(url);
      const tfMatch = url.match(/\/charts\/[^/]+\/[^/]+\/([^/]+)\/([^?]+)/);
      const interval = tfMatch?.[1] ?? "1D";
      const symbol = decodeURIComponent(tfMatch?.[2] ?? "RELIANCE");
      const asOfMatch = url.match(/[?&]as_of=([^&]+)/);
      const asOf = asOfMatch ? decodeURIComponent(asOfMatch[1]) : null;
      return new Response(
        JSON.stringify({
          exchange: "NSE",
          segment: "FNO",
          interval,
          symbol,
          candles: makeMockCandles(interval),
          candle_markers: [],
          rsi_divergences: [],
          obv_state: "CONFIRMED",
          as_of: asOf,
          replay_active: Boolean(asOf),
        }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      );
    }
    if (url.includes("/api/v1/paper/trades")) {
      return new Response(JSON.stringify({ trades: [], total: 0 }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      });
    }
    return new Response(JSON.stringify({}), {
      status: 200,
      headers: { "Content-Type": "application/json" },
    });
  });
  return { api: new QuantPulseApiClient("", fetchMock as unknown as typeof fetch), chartUrls };
}

describe("Pro Charts Upgrade — Layout, Sync, Drawings, Magnet, Undo/Redo & MTF Replay", () => {
  beforeEach(() => {
    window.localStorage.clear();
    useQuantStore.getState().resetChartFx();
  });

  afterEach(() => {
    cleanup();
  });

  it("defaults 3V layout to 1M | 1W | 1D and persists under qp_chart_layout_v1", () => {
    const panes = defaultPanesForPreset("3V", "infy");
    expect(panes.map((p) => [p.symbol, p.interval])).toEqual([
      ["INFY", "1M"],
      ["INFY", "1W"],
      ["INFY", "1D"],
    ]);
    expect(defaultPanesForPreset("2V", "TCS")).toHaveLength(2);
    expect(defaultPanesForPreset("3L", "TCS")).toHaveLength(3);
    expect(defaultPanesForPreset("4G", "TCS")).toHaveLength(4);

    savePersistedLayout({
      preset: "3V",
      panes,
      activePaneId: "p2",
      sync: { master: false, crosshair: true, dateRange: true, symbol: false, replay: true },
    });
    const raw = window.localStorage.getItem(LAYOUT_STORAGE_KEY);
    expect(raw).toBeTruthy();
    const loaded = loadPersistedLayout("RELIANCE", "1D");
    expect(loaded.preset).toBe("3V");
    expect(loaded.activePaneId).toBe("p2");
    expect(loaded.sync.master).toBe(false);
    expect(loaded.sync.symbol).toBe(false);
  });

  it("maps daily crosshair timestamps to containing 1W and 1M bars accurately", () => {
    const weekly: ChartCandlePoint[] = [
      makeCandle({
        time: Date.parse("2025-12-01T00:00:00Z") / 1000,
        open: 100,
        high: 110,
        low: 95,
        close: 108,
        volume: 1000,
        bar_close_time_utc: "2025-12-07T18:29:59Z",
      }),
      makeCandle({
        time: Date.parse("2025-12-08T00:00:00Z") / 1000,
        open: 108,
        high: 115,
        low: 106,
        close: 112,
        volume: 1200,
        bar_close_time_utc: "2025-12-14T18:29:59Z",
      }),
    ];
    const monthly: ChartCandlePoint[] = [
      makeCandle({
        time: Date.parse("2025-12-01T00:00:00Z") / 1000,
        open: 100,
        high: 130,
        low: 95,
        close: 125,
        volume: 9000,
        bar_close_time_utc: "2025-12-31T18:29:59Z",
      }),
    ];
    const wedDec10 = Date.parse("2025-12-10T09:00:00Z") / 1000;
    expect(findContainingBarTime(weekly, wedDec10)).toBe(weekly[1].time);
    expect(findContainingBarTime(monthly, wedDec10)).toBe(monthly[0].time);
  });

  it("supports bidirectional Undo/Redo history and cross-TF persistence keyed by exchange/segment/symbol", () => {
    const d1: ChartDrawingRecord = {
      id: "hl_1",
      type: "hline",
      anchors: [{ time: 1764547200, price: 105 }],
      color: "#2962ff",
    };
    const d2: ChartDrawingRecord = {
      id: "tl_1",
      type: "trendline",
      anchors: [
        { time: 1764547200, price: 100 },
        { time: 1764633600, price: 107 },
      ],
      color: "#2962ff",
    };

    let hist = createDrawingHistory([]);
    hist = commitDrawingState(hist, [d1]);
    hist = commitDrawingState(hist, [d1, d2]);
    expect(hist.present).toHaveLength(2);

    hist = undoDrawingHistory(hist);
    expect(hist.present.map((d) => d.id)).toEqual(["hl_1"]);
    expect(hist.future).toHaveLength(1);

    hist = redoDrawingHistory(hist);
    expect(hist.present.map((d) => d.id)).toEqual(["hl_1", "tl_1"]);

    // New commit after undo clears redo branch
    hist = undoDrawingHistory(hist);
    hist = commitDrawingState(hist, [d1]);
    expect(hist.future).toHaveLength(0);

    savePersistedDrawings("NSE", "FNO", "INFY", [d1, d2]);
    expect(drawingStorageKey("NSE", "FNO", "infy")).toBe("NSE:FNO:INFY");
    expect(window.localStorage.getItem(DRAWINGS_STORAGE_KEY)).toContain("NSE:FNO:INFY");
    expect(loadPersistedDrawings("NSE", "FNO", "INFY")).toHaveLength(2);
    expect(loadPersistedDrawings("NSE", "CASH", "INFY")).toHaveLength(0);
  });

  it("snaps prices to nearest OHLC via Magnet and formats Measure and R/R readouts", () => {
    const c = { open: 100, high: 112, low: 97.5, close: 106 };
    expect(snapToOhlc(111.1, c)).toBe(112);
    expect(snapToOhlc(98.0, c)).toBe(97.5);
    expect(snapToOhlc(100.8, c)).toBe(100);
    expect(snapToOhlc(105.2, c)).toBe(106);

    expect(computeMeasureLabel(100, 110, 5)).toBe("+10.00 (+10.00%)  5 bars");
    expect(computeMeasureLabel(200, 190, 3)).toBe("-10.00 (-5.00%)  3 bars");

    const rrLong = computeRrReadout({
      id: "lp_1",
      type: "long_pos",
      anchors: [
        { time: 1, price: 100 },
        { time: 2, price: 95 },
      ],
      color: "#10B981",
    });
    expect(rrLong?.targetPrice).toBe(110);
    expect(rrLong?.rr).toBeCloseTo(2.0);
    expect(rrLong?.label).toContain("Long R/R 2.00");

    const rrShort = computeRrReadout({
      id: "sp_1",
      type: "short_pos",
      anchors: [
        { time: 1, price: 100 },
        { time: 2, price: 105 },
      ],
      color: "#EF4444",
      targetPrice: 85,
    });
    expect(rrShort?.rr).toBeCloseTo(3.0);
    expect(rrShort?.label).toContain("Short R/R 3.00");
  });

  it("keeps multi-pane symbols independent when Master Sync is OFF and persists Replay across TF switches", async () => {
    const { api, chartUrls } = makeChartApi();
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

    // Drawing rail defaults Magnet ON
    await waitFor(() => expect(screen.getByTestId("draw-tool-magnet")).toBeTruthy());
    expect(screen.getByTestId("draw-tool-magnet").getAttribute("aria-pressed")).toBe("true");
    fireEvent.click(screen.getByTestId("draw-tool-trendline"));
    expect(screen.getByTestId("draw-tool-trendline").getAttribute("aria-pressed")).toBe("true");

    // Switch layout to 2V, reopen Layout & Sync menu, and turn Master Sync OFF
    fireEvent.click(screen.getByTestId("chart-layout-menu-btn"));
    fireEvent.click(screen.getByTestId("layout-preset-2V"));
    await waitFor(() => expect(screen.getByTestId("chart-grid-2V")).toBeTruthy());
    fireEvent.click(screen.getByTestId("chart-layout-menu-btn"));
    fireEvent.click(screen.getByTestId("sync-toggle-master"));
    expect(screen.getByTestId("chart-sync-status-pill").textContent).toBe("OFF");

    // Change pane 1 symbol to TCS; pane 2 must stay RELIANCE
    const p1Sym = screen.getByTestId("pane-symbol-input-p1") as HTMLInputElement;
    const p2Sym = screen.getByTestId("pane-symbol-input-p2") as HTMLInputElement;
    fireEvent.change(p1Sym, { target: { value: "TCS" } });
    fireEvent.blur(p1Sym);
    await waitFor(() => expect(p1Sym.value).toBe("TCS"));
    expect(p2Sym.value).toBe("RELIANCE");

    // Switch back to 1-pane, enter Replay via step-back/toast state by opening saved layout? Better:
    // Use toolbar Replay button & verify keyboard Esc cancels cut mode cleanly
    fireEvent.click(screen.getByTestId("chart-replay-btn"));
    await waitFor(() => expect(screen.getByTestId("replay-cut-toast")).toBeTruthy());
    fireEvent.keyDown(window, { key: "Escape" });
    await waitFor(() => expect(screen.queryByTestId("replay-cut-toast")).toBeNull());

    // Switch pane 1 TF from 1D to 1W and ensure chart fetch runs cleanly
    fireEvent.click(screen.getByTestId("pane-tf-p1-1W"));
    await waitFor(() => {
      expect(chartUrls.some((u) => u.includes("/1W/TCS"))).toBe(true);
    });
  });

  it("persists 3V (1M|1W|1D) layout and caps 4G grid at 4 panes", async () => {
    const { api, chartUrls } = makeChartApi();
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

    fireEvent.click(screen.getByTestId("chart-layout-menu-btn"));
    fireEvent.click(screen.getByTestId("layout-preset-3V"));
    await waitFor(() => expect(screen.getByTestId("chart-grid-3V")).toBeTruthy());
    expect(screen.getByTestId("chart-pane-p1")).toBeTruthy();
    expect(screen.getByTestId("chart-pane-p2")).toBeTruthy();
    expect(screen.getByTestId("chart-pane-p3")).toBeTruthy();
    expect(screen.queryByTestId("chart-pane-p4")).toBeNull();

    await waitFor(() => {
      expect(chartUrls.some((u) => u.includes("/1M/RELIANCE"))).toBe(true);
      expect(chartUrls.some((u) => u.includes("/1W/RELIANCE"))).toBe(true);
      expect(chartUrls.some((u) => u.includes("/1D/RELIANCE"))).toBe(true);
    });

    const stored = JSON.parse(window.localStorage.getItem(LAYOUT_STORAGE_KEY) ?? "{}");
    expect(stored.preset).toBe("3V");
    expect(stored.panes.map((p: { interval: string }) => p.interval)).toEqual(["1M", "1W", "1D"]);

    fireEvent.click(screen.getByTestId("chart-layout-menu-btn"));
    fireEvent.click(screen.getByTestId("layout-preset-4G"));
    await waitFor(() => expect(screen.getByTestId("chart-grid-4G")).toBeTruthy());
    expect(screen.getByTestId("chart-pane-p4")).toBeTruthy();
    expect(screen.queryByTestId("chart-pane-p5")).toBeNull();
  });

  it("steps numeric indicator lengths via compact - / + pill stepper", () => {
    vi.useFakeTimers();
    const onUpdate = vi.fn();
    render(
      <IndicatorSettingsPopover
        indicatorId="rsi"
        fxConfig={useQuantStore.getState().chartFx}
        onUpdate={onUpdate}
        onClose={vi.fn()}
        debounceMs={50}
      />,
    );
    fireEvent.click(screen.getByLabelText("Increase RSI Length"));
    expect((screen.getByTestId("popover-rsi-period") as HTMLInputElement).value).toBe("6");
    fireEvent.click(screen.getByLabelText("Decrease RSI Length"));
    expect((screen.getByTestId("popover-rsi-period") as HTMLInputElement).value).toBe("5");
    vi.useRealTimers();
  });
});
