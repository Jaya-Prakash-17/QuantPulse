import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeAll, describe, expect, it, vi } from "vitest";

import { QuantPulseApiClient } from "../api/client";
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

describe("ScreenerDashboard — Sync EOD Freshness Pill & Unpublished 404 Feedback", () => {
  afterEach(() => {
    cleanup();
  });

  it("renders lagging FO/OPT freshness pill, explains NSE 404 unpublished dates, and calls onDataSynced", async () => {
    const onDataSynced = vi.fn();
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/api/v1/screener/sync-status")) {
        return new Response(
          JSON.stringify({
            latest_checkpoint_cm: "2027-01-01",
            latest_checkpoint_fo: "2026-12-31",
            latest_checkpoint_options: "2026-12-31",
            options_snapshot_date: "2026-12-31",
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      if (url.includes("/api/v1/screener/sync-bhavcopy")) {
        return new Response(
          JSON.stringify({
            status: "ok",
            source: "NSE",
            start_date: "2026-12-27",
            end_date: "2027-01-01",
            dates_attempted: 1,
            dates_skipped_checkpoint: 7,
            dates_holiday_or_404: 1,
            dates_failed: 0,
            rows_written_cm: 0,
            rows_written_fo: 0,
            rows_written_options: 0,
            unpublished_dates: ["FO:2027-01-01"],
            latest_checkpoint_cm: "2027-01-01",
            latest_checkpoint_fo: "2026-12-31",
            latest_checkpoint_options: "2026-12-31",
            options_snapshot_date: "2026-12-31",
            paper_simulation: null,
            paper_simulation_error: null,
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      if (url.includes("/api/v1/screener/watchlists")) {
        return new Response(JSON.stringify([]), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      }
      if (url.includes("/api/v1/screener/universe")) {
        return new Response(
          JSON.stringify({ symbols: ["RELIANCE"], count: 1 }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      if (url.includes("/api/v1/screener/signals")) {
        return new Response(JSON.stringify([]), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      }
      if (url.includes("/api/v1/charts/")) {
        return new Response(
          JSON.stringify({ candles: [], candle_markers: [], rsi_divergences: [] }),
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

    const api = new QuantPulseApiClient("", fetchMock as unknown as typeof fetch);
    render(
      <ScreenerDashboard
        api={api}
        exchange="NSE"
        segment="FNO"
        styleProfile="positional"
        isFeedStale={true}
        brokerConnected={false}
        circuitState={null}
        latestTicks={{}}
        onSelectStyle={vi.fn()}
        onInspectSymbol={vi.fn()}
        onDataSynced={onDataSynced}
      />,
    );

    const pill = await screen.findByTestId("data-freshness-pill");
    expect(pill.textContent).toContain("CM 2027-01-01");
    expect(pill.textContent).toContain("FO 2026-12-31");
    expect(pill.textContent).toContain("OPT 2026-12-31");
    expect(pill.className).toContain("amber");

    fireEvent.click(screen.getByTestId("sync-bhavcopy-btn"));
    await waitFor(() => {
      expect(document.body.textContent).toContain("Not yet published by NSE (404): FO:2027-01-01");
    });
    expect(onDataSynced).toHaveBeenCalledTimes(1);
  });
});
