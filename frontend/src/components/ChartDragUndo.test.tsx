import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { ChartCandlePoint, ChartDrawingRecord } from "../types/api";
import { LightweightChartPanel } from "./LightweightChartPanel";
import {
  commitDrawingState,
  createDrawingHistory,
  undoDrawingHistory,
} from "./chartDrawingsModel";

const { mockHitTestDrawing, mockSetOptions, mockPriceScaleOptions } = vi.hoisted(() => ({
  mockHitTestDrawing: vi.fn(),
  mockSetOptions: vi.fn(),
  mockPriceScaleOptions: vi.fn(() => ({ autoScale: true })),
}));

vi.mock("lightweight-charts", () => {
  const makeSeries = () => ({
    attachPrimitive: vi.fn(),
    setData: vi.fn(),
    applyOptions: vi.fn(),
    createPriceLine: vi.fn(() => ({})),
    removePriceLine: vi.fn(),
    coordinateToPrice: vi.fn((y: number) => 200 - y * 0.5),
    priceToCoordinate: vi.fn((p: number) => (200 - p) * 2),
  });
  return {
    CandlestickSeries: "Candlestick",
    HistogramSeries: "Histogram",
    LineSeries: "Line",
    ColorType: { Solid: "solid" },
    LineStyle: { Solid: 0, Dashed: 2, Dotted: 1 },
    createSeriesMarkers: vi.fn(() => ({ setMarkers: vi.fn() })),
    createChart: vi.fn(() => ({
      addSeries: vi.fn(() => makeSeries()),
      subscribeCrosshairMove: vi.fn(),
      unsubscribeCrosshairMove: vi.fn(),
      clearCrosshairPosition: vi.fn(),
      setCrosshairPosition: vi.fn(),
      timeScale: () => ({
        subscribeVisibleLogicalRangeChange: vi.fn(),
        unsubscribeVisibleLogicalRangeChange: vi.fn(),
        getVisibleRange: vi.fn(() => null),
        setVisibleRange: vi.fn(),
        fitContent: vi.fn(),
        coordinateToLogical: vi.fn((x: number) => Math.round(x / 50)),
        timeToCoordinate: vi.fn((t: number) => (t - 1764547200) / 1000),
      }),
      priceScale: () => ({
        width: () => 60,
        options: mockPriceScaleOptions,
        applyOptions: vi.fn(),
      }),
      applyOptions: vi.fn(),
      takeScreenshot: vi.fn(() => document.createElement("canvas")),
      remove: vi.fn(),
    })),
  };
});

vi.mock("./chartPrimitives", () => ({
  DrawingOverlayPrimitive: class {
    setOptions = mockSetOptions;
    hitTestDrawing = mockHitTestDrawing;
  },
  PriceDivergencePrimitive: class {
    setOptions = vi.fn();
  },
  RsiBandShadePrimitive: class {
    setOptions = vi.fn();
  },
  RsiDivergencePrimitive: class {
    setOptions = vi.fn();
  },
}));

const MOCK_CANDLES: ChartCandlePoint[] = [
  {
    time: 1764547200,
    open: 100,
    high: 110,
    low: 95,
    close: 108,
    volume: 1000,
    is_closed: true,
    ema20: 102,
    ema50: 99,
    bb_upper: 112,
    bb_lower: 96,
    rsi5: 55,
    obv: 1000,
    adx14: 26,
  },
  {
    time: 1764633600,
    open: 108,
    high: 115,
    low: 104,
    close: 112,
    volume: 1200,
    is_closed: true,
    ema20: 104,
    ema50: 100,
    bb_upper: 116,
    bb_lower: 98,
    rsi5: 62,
    obv: 2200,
    adx14: 28,
  },
];

describe("LightweightChartPanel P1/P2 fixes (drag undo, wheel Y-scale, text input)", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockPriceScaleOptions.mockReturnValue({ autoScale: true });
    vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue(
      {} as unknown as CanvasRenderingContext2D,
    );
  });

  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
  });

  it("commits exactly ONE undo entry across a multi-step handle drag so single Ctrl+Z restores pre-drag", () => {
    const initial: ChartDrawingRecord = {
      id: "tl_1",
      type: "trendline",
      anchors: [
        { time: 1764547200, price: 100 },
        { time: 1764633600, price: 112 },
      ],
      color: "#2962ff",
    };
    let history = commitDrawingState(createDrawingHistory([]), [initial]);
    const onUpdateDrawing = vi.fn((updated: ChartDrawingRecord) => {
      history = commitDrawingState(
        history,
        history.present.map((d) => (d.id === updated.id ? updated : d)),
      );
    });

    mockHitTestDrawing.mockReturnValue({ id: "tl_1", handleIndex: 1 });

    render(
      <LightweightChartPanel
        candles={MOCK_CANDLES}
        multiPane={false}
        height={400}
        drawings={[initial]}
        drawingsVisible
        activeTool="cursor"
        magnetEnabled={false}
        selectedDrawingId="tl_1"
        onUpdateDrawing={onUpdateDrawing}
      />,
    );

    const overlay = screen.getByTestId("chart-interaction-overlay");
    fireEvent.pointerDown(overlay, { button: 0, clientX: 50, clientY: 176 });
    // Simulate 8 drag pixels
    for (let i = 1; i <= 8; i += 1) {
      fireEvent.pointerMove(overlay, { button: 0, clientX: 50, clientY: 176 - i * 4 });
    }
    // Zero commits during drag!
    expect(onUpdateDrawing).not.toHaveBeenCalled();

    // Exactly ONE commit on pointerup!
    fireEvent.pointerUp(overlay, { button: 0 });
    expect(onUpdateDrawing).toHaveBeenCalledTimes(1);
    expect(history.present[0].anchors[1].price).not.toBe(112);

    // Single Undo restores original pre-drag price!
    history = undoDrawingHistory(history);
    expect(history.present[0].anchors[1].price).toBe(112);
  });

  it("does NOT show Auto Y-scale pill on normal horizontal plot wheel zoom", () => {
    render(
      <LightweightChartPanel candles={MOCK_CANDLES} multiPane={false} height={400} />,
    );
    const overlay = screen.getByTestId("chart-interaction-overlay");
    fireEvent.wheel(overlay, { clientX: 120, clientY: 200, deltaY: -100 });
    expect(screen.queryByRole("button", { name: "Auto" })).toBeNull();
  });

  it("clamps inline text input inside container bounds and commits non-empty text on blur", () => {
    const onCommitDrawing = vi.fn();
    render(
      <LightweightChartPanel
        candles={MOCK_CANDLES}
        multiPane={false}
        height={400}
        activeTool="text"
        magnetEnabled={false}
        onCommitDrawing={onCommitDrawing}
      />,
    );

    const overlay = screen.getByTestId("chart-interaction-overlay");
    fireEvent.pointerDown(overlay, { button: 0, clientX: 900, clientY: 390 });

    const input = screen.getByTestId("chart-text-inline-input") as HTMLInputElement;
    // Fallback clientWidth=320 => left clamped to 320-188=132, top clamped to 400-36=364
    expect(parseFloat(input.style.left)).toBeLessThanOrEqual(132);
    expect(parseFloat(input.style.top)).toBeLessThanOrEqual(364);

    fireEvent.change(input, { target: { value: "Breakout level" } });
    fireEvent.blur(input);

    expect(onCommitDrawing).toHaveBeenCalledTimes(1);
    expect(onCommitDrawing.mock.calls[0][0].text).toBe("Breakout level");
  });
});
