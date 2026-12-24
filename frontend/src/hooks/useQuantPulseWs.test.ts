import { act, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { useQuantPulseWs } from "./useQuantPulseWs";

class MockWebSocket {
  static readonly CONNECTING = 0;
  static readonly OPEN = 1;
  static readonly CLOSING = 2;
  static readonly CLOSED = 3;
  static instances: MockWebSocket[] = [];

  readonly url: string;
  readyState = MockWebSocket.CONNECTING;
  onopen: ((ev: Event) => void) | null = null;
  onmessage: ((ev: MessageEvent) => void) | null = null;
  onerror: ((ev: Event) => void) | null = null;
  onclose: ((ev: CloseEvent) => void) | null = null;

  constructor(url: string) {
    this.url = url;
    MockWebSocket.instances.push(this);
  }

  close() {
    this.readyState = MockWebSocket.CLOSED;
  }
}

describe("useQuantPulseWs auth rejection recovery (AUDIT3-04)", () => {
  const originalWs = globalThis.WebSocket;

  beforeEach(() => {
    MockWebSocket.instances = [];
    vi.useFakeTimers();
    Object.defineProperty(globalThis, "WebSocket", {
      configurable: true,
      writable: true,
      value: MockWebSocket,
    });
  });

  afterEach(() => {
    vi.useRealTimers();
    Object.defineProperty(globalThis, "WebSocket", {
      configurable: true,
      writable: true,
      value: originalWs,
    });
  });

  it("calls onAuthRejected on close code 1008 instead of retrying stale token", () => {
    const onAuthRejected = vi.fn();
    renderHook(() => useQuantPulseWs("stale-token", onAuthRejected));

    expect(MockWebSocket.instances).toHaveLength(1);
    const socket = MockWebSocket.instances[0];
    expect(socket.url).toContain("stale-token");

    act(() => {
      socket.readyState = MockWebSocket.CLOSED;
      socket.onclose?.({ code: 1008 } as CloseEvent);
    });

    act(() => {
      vi.advanceTimersByTime(1_000);
    });

    expect(onAuthRejected).toHaveBeenCalledTimes(1);
    expect(MockWebSocket.instances).toHaveLength(1);
  });

  it("retries onAuthRejected with backoff if session refresh fails mid-restart", async () => {
    const onAuthRejected = vi
      .fn<() => Promise<void>>()
      .mockRejectedValueOnce(new Error("backend restarting"))
      .mockResolvedValueOnce(undefined);

    renderHook(() => useQuantPulseWs("stale-token", onAuthRejected));
    const socket = MockWebSocket.instances[0];

    act(() => {
      socket.readyState = MockWebSocket.CLOSED;
      socket.onclose?.({ code: 1008 } as CloseEvent);
    });

    await act(async () => {
      await vi.advanceTimersByTimeAsync(1_000);
    });
    expect(onAuthRejected).toHaveBeenCalledTimes(1);

    await act(async () => {
      await vi.advanceTimersByTimeAsync(2_000);
    });
    expect(onAuthRejected).toHaveBeenCalledTimes(2);
    expect(MockWebSocket.instances).toHaveLength(1);
  });
});
