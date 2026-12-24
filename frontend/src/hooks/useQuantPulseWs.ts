import { useEffect, useRef, useState } from "react";

import { buildWsUrl } from "../api/client";
import type { LiveTickBatchMessage, LiveTickItem } from "../types/api";

export interface LiveFeedState {
  wsConnected: boolean;
  isFeedStale: boolean;
  lastTickBatchAtUtc: string | null;
  latestTicks: Record<string, LiveTickItem>;
  ticksPerBatch: number;
  connectionError: string | null;
}

export function useQuantPulseWs(
  csrfToken: string | null,
  onAuthRejected?: () => void | Promise<void>
): LiveFeedState {
  const [wsConnected, setWsConnected] = useState(false);
  const [isFeedStale, setIsFeedStale] = useState(true);
  const [lastTickBatchAtUtc, setLastTickBatchAtUtc] = useState<string | null>(null);
  const [latestTicks, setLatestTicks] = useState<Record<string, LiveTickItem>>({});
  const [ticksPerBatch, setTicksPerBatch] = useState(0);
  const [connectionError, setConnectionError] = useState<string | null>(null);
  const onAuthRejectedRef = useRef(onAuthRejected);

  useEffect(() => {
    onAuthRejectedRef.current = onAuthRejected;
  }, [onAuthRejected]);

  useEffect(() => {
    if (!csrfToken || typeof WebSocket === "undefined") {
      return;
    }

    let disposed = false;
    let socket: WebSocket | null = null;
    let reconnectTimer: number | null = null;
    let attempt = 0;

    const connect = () => {
      if (disposed) {
        return;
      }
      try {
        socket = new WebSocket(buildWsUrl(csrfToken));
      } catch (err) {
        setConnectionError(err instanceof Error ? err.message : "WebSocket init error");
        setWsConnected(false);
        return;
      }

      socket.onopen = () => {
        if (disposed) return;
        attempt = 0;
        setWsConnected(true);
        setConnectionError(null);
      };

      socket.onmessage = (event) => {
        if (disposed) return;
        try {
          const msg = JSON.parse(String(event.data)) as LiveTickBatchMessage;
          if (msg.type !== "tick_batch") return;
          setIsFeedStale(Boolean(msg.is_feed_stale));
          setLastTickBatchAtUtc(msg.server_time_utc);
          setTicksPerBatch(msg.ticks_count ?? 0);
          if (Array.isArray(msg.ticks) && msg.ticks.length > 0) {
            setLatestTicks((prev) => {
              const next = { ...prev };
              for (const tick of msg.ticks) {
                next[tick.symbol] = tick;
              }
              return next;
            });
          }
        } catch {
          // Ignore malformed WS frame
        }
      };

      socket.onerror = () => {
        if (disposed) return;
        setConnectionError("Feed socket error");
      };

      socket.onclose = (ev) => {
        if (disposed) return;
        setWsConnected(false);
        setIsFeedStale(true);
        const scheduleAuthRefresh = () => {
          if (disposed) return;
          const delayMs = Math.min(15_000, 1_000 * Math.pow(2, attempt));
          attempt += 1;
          reconnectTimer = window.setTimeout(() => {
            if (disposed) return;
            Promise.resolve(onAuthRejectedRef.current?.())
              .catch(() => {
                // Retry on next backoff window if session refresh failed mid-restart.
              })
              .finally(() => {
                if (!disposed) {
                  scheduleAuthRefresh();
                }
              });
          }, delayMs);
        };
        if (ev.code === 1008 && onAuthRejectedRef.current) {
          scheduleAuthRefresh();
          return;
        }
        const delayMs = Math.min(15_000, 1_000 * Math.pow(2, attempt));
        attempt += 1;
        reconnectTimer = window.setTimeout(connect, delayMs);
      };
    };

    connect();

    return () => {
      disposed = true;
      if (reconnectTimer !== null) {
        window.clearTimeout(reconnectTimer);
      }
      if (socket && socket.readyState <= WebSocket.OPEN) {
        socket.close();
      }
    };
  }, [csrfToken]);

  return {
    wsConnected,
    isFeedStale,
    lastTickBatchAtUtc,
    latestTicks,
    ticksPerBatch,
    connectionError,
  };
}
