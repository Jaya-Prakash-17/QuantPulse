import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import {
  DEFAULT_CHART_FX,
  DEFAULT_INDICATOR_STYLES,
  loadPersistedFx,
  mergeChartFx,
  useQuantStore,
} from "../store/useQuantStore";
import { IndicatorSettingsPopover } from "./IndicatorSettingsPopover";

describe("ChartFxConfig persistence & IndicatorSettingsPopover (V2.6)", () => {
  beforeEach(() => {
    window.localStorage.clear();
    useQuantStore.getState().resetChartFx();
  });

  afterEach(() => {
    cleanup();
    vi.useRealTimers();
  });

  it("migrates legacy localStorage payloads without V2.6 fields and clamps invalid bands", () => {
    window.localStorage.setItem(
      "quantpulse-fx-v2",
      JSON.stringify({
        ema20: false,
        rsiPeriod: 14,
        rsiUpperBand: 99,
        rsiLowerBand: 1,
        indicatorStyles: {
          rsi: { color: "#123456", lineWidth: 3 },
        },
      }),
    );

    const loaded = loadPersistedFx();
    expect(loaded.ema20).toBe(false);
    expect(loaded.rsiPeriod).toBe(14);
    expect(loaded.rsiMaPeriod).toBe(14);
    expect(loaded.divRsiSource).toBe("active");
    expect(loaded.showRsiMa).toBe(true);
    expect(loaded.showRsiBands).toBe(true);
    expect(loaded.rsiShading).toBe(true);
    expect(loaded.showHiddenDivergences).toBe(true);
    expect(loaded.showPriceDivLines).toBe(false);
    expect(loaded.rsiUpperBand).toBe(95);
    expect(loaded.rsiLowerBand).toBe(5);
    expect(loaded.indicatorStyles?.rsi).toEqual({ color: "#123456", lineWidth: 3 });
    expect(loaded.indicatorStyles?.rsiMa).toEqual(DEFAULT_INDICATOR_STYLES.rsiMa);
  });

  it("resets chartFx cleanly back to defaults and persists to localStorage", () => {
    useQuantStore.getState().updateChartFx({
      rsiPeriod: 14,
      rsiMaPeriod: 21,
      divRsiSource: "rsi14",
      showPriceDivLines: true,
      indicatorStyles: { rsi: { color: "#FF00AA", lineWidth: 3 } },
    });
    expect(useQuantStore.getState().chartFx.rsiPeriod).toBe(14);
    expect(useQuantStore.getState().chartFx.indicatorStyles?.rsi?.color).toBe("#FF00AA");

    useQuantStore.getState().resetChartFx();
    const after = useQuantStore.getState().chartFx;
    expect(after.rsiPeriod).toBe(DEFAULT_CHART_FX.rsiPeriod);
    expect(after.rsiMaPeriod).toBe(DEFAULT_CHART_FX.rsiMaPeriod);
    expect(after.divRsiSource).toBe("active");
    expect(after.showPriceDivLines).toBe(false);
    expect(after.indicatorStyles?.rsi).toEqual(DEFAULT_INDICATOR_STYLES.rsi);
    const persisted = JSON.parse(window.localStorage.getItem("quantpulse-fx-v2") ?? "{}");
    expect(persisted.rsiPeriod).toBe(DEFAULT_CHART_FX.rsiPeriod);
    expect(persisted.indicatorStyles.rsi.color).toBe(DEFAULT_INDICATOR_STYLES.rsi.color);
  });

  it("debounces numeric period edits (250ms) and applies style/select changes immediately", () => {
    vi.useFakeTimers();
    const onUpdate = vi.fn();
    const onClose = vi.fn();

    render(
      <IndicatorSettingsPopover
        indicatorId="rsi"
        fxConfig={mergeChartFx(null, DEFAULT_CHART_FX)}
        onUpdate={onUpdate}
        onClose={onClose}
        debounceMs={250}
      />,
    );

    const maInput = screen.getByTestId("popover-rsi-ma-period");
    fireEvent.change(maInput, { target: { value: "9" } });
    fireEvent.change(maInput, { target: { value: "10" } });
    expect(onUpdate).not.toHaveBeenCalled();

    act(() => {
      vi.advanceTimersByTime(249);
    });
    expect(onUpdate).not.toHaveBeenCalled();

    act(() => {
      vi.advanceTimersByTime(1);
    });
    expect(onUpdate).toHaveBeenCalledTimes(1);
    expect(onUpdate).toHaveBeenCalledWith({ rsiMaPeriod: 10 });

    // Immediate non-debounced select update
    fireEvent.change(screen.getByTestId("popover-div-rsi-source"), {
      target: { value: "rsi14" },
    });
    expect(onUpdate).toHaveBeenCalledTimes(2);
    expect(onUpdate).toHaveBeenLastCalledWith({ divRsiSource: "rsi14" });

    // Immediate Style tab update (color + lineWidth)
    fireEvent.click(screen.getByRole("button", { name: "Style" }));
    fireEvent.change(screen.getByTestId("style-color-rsi"), {
      target: { value: "#22c55e" },
    });
    expect(onUpdate).toHaveBeenLastCalledWith(
      expect.objectContaining({
        indicatorStyles: expect.objectContaining({
          rsi: { color: "#22c55e", lineWidth: 2 },
        }),
      }),
    );

    fireEvent.click(screen.getByTestId("style-width-rsi-3"));
    expect(onUpdate).toHaveBeenLastCalledWith(
      expect.objectContaining({
        indicatorStyles: expect.objectContaining({
          rsi: { color: "#A855F7", lineWidth: 3 },
        }),
      }),
    );

    // Reset button restores indicator defaults
    fireEvent.click(screen.getByTestId("popover-reset-rsi"));
    expect(onUpdate).toHaveBeenLastCalledWith(
      expect.objectContaining({
        rsiPeriod: 5,
        rsiMaPeriod: 14,
        divRsiSource: "active",
        indicatorStyles: expect.objectContaining({
          rsi: DEFAULT_INDICATOR_STYLES.rsi,
          rsiMa: DEFAULT_INDICATOR_STYLES.rsiMa,
        }),
      }),
    );
  });

  it("updates divBull.lineWidth independently of divBear.lineWidth", () => {
    useQuantStore.getState().resetChartFx();
    const onClose = vi.fn();

    render(
      <IndicatorSettingsPopover
        indicatorId="rsiDivergence"
        fxConfig={useQuantStore.getState().chartFx}
        onUpdate={(patch) => useQuantStore.getState().updateChartFx(patch)}
        onClose={onClose}
      />,
    );

    fireEvent.click(screen.getByRole("button", { name: "Style" }));
    fireEvent.click(screen.getByTestId("style-width-divBull-3"));

    const updated = useQuantStore.getState().chartFx;
    expect(updated.indicatorStyles?.divBull?.lineWidth).toBe(3);
    expect(updated.indicatorStyles?.divBear?.lineWidth).toBe(
      DEFAULT_INDICATOR_STYLES.divBear.lineWidth,
    );
  });
});
