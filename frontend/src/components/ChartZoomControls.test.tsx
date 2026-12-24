import { fireEvent, render, screen } from "@testing-library/react";
import type { IChartApi } from "lightweight-charts";
import { describe, expect, it, vi } from "vitest";

import {
  ChartZoomControls,
  resetChartView,
  zoomChartLogicalRange,
} from "./ChartZoomControls";

describe("ChartZoomControls", () => {
  it("renders +, -, Reset buttons and invokes setVisibleLogicalRange / fitContent", () => {
    const setVisibleLogicalRange = vi.fn();
    const fitContent = vi.fn();
    const applyOptions = vi.fn();
    const mockChart = {
      timeScale: () => ({
        getVisibleLogicalRange: () => ({ from: 20, to: 100 }),
        setVisibleLogicalRange,
        fitContent,
      }),
      priceScale: () => ({
        applyOptions,
      }),
    } as unknown as IChartApi;

    render(
      <ChartZoomControls
        onZoomIn={() => zoomChartLogicalRange(mockChart, "in", 120)}
        onZoomOut={() => zoomChartLogicalRange(mockChart, "out", 120)}
        onReset={() => resetChartView(mockChart)}
      />,
    );

    fireEvent.click(screen.getByTestId("chart-zoom-in"));
    expect(setVisibleLogicalRange).toHaveBeenCalledTimes(1);
    const zoomedIn = setVisibleLogicalRange.mock.calls[0][0] as { from: number; to: number };
    expect(zoomedIn.to - zoomedIn.from).toBeLessThan(80);

    fireEvent.click(screen.getByTestId("chart-zoom-out"));
    expect(setVisibleLogicalRange).toHaveBeenCalledTimes(2);
    const zoomedOut = setVisibleLogicalRange.mock.calls[1][0] as { from: number; to: number };
    expect(zoomedOut.to - zoomedOut.from).toBeGreaterThan(80);

    fireEvent.click(screen.getByTestId("chart-zoom-reset"));
    expect(applyOptions).toHaveBeenCalledWith({ autoScale: true });
    expect(fitContent).toHaveBeenCalledTimes(1);
  });
});
