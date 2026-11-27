import type {
  ChartInterval,
  ChartSeriesResponse,
  Direction,
  Exchange,
  PaperTradeUpdateResponse,
  PositionSizePreviewResponse,
  RiskStateResponse,
  ScreenerScanResponse,
  ScreenerSignalRow,
  Segment,
  SessionBootstrapResponse,
  StagePaperOrderPayload,
  StyleProfile,
  SystemHealthResponse,
  WatchlistRecord,
} from "../types/api";

export class ApiError extends Error {
  readonly status: number;
  readonly detail: string;

  constructor(status: number, detail: string) {
    super(detail);
    this.name = "ApiError";
    this.status = status;
    this.detail = detail;
  }
}

export class QuantPulseApiClient {
  private readonly baseUrl: string;
  private readonly fetchImpl: typeof fetch;
  private csrfToken: string | null = null;

  constructor(baseUrl = "", fetchImpl: typeof fetch = globalThis.fetch.bind(globalThis)) {
    this.baseUrl = baseUrl;
    this.fetchImpl = fetchImpl;
  }

  getToken(): string | null {
    return this.csrfToken;
  }

  setToken(token: string | null): void {
    this.csrfToken = token;
  }

  async ensureSession(): Promise<SessionBootstrapResponse> {
    const res = await this.requestJson<SessionBootstrapResponse>("GET", "/api/v1/system/session");
    this.csrfToken = res.csrf_token;
    return res;
  }

  async fetchHealth(): Promise<SystemHealthResponse> {
    return this.requestJson<SystemHealthResponse>("GET", "/api/v1/system/health");
  }

  async fetchWatchlists(): Promise<WatchlistRecord[]> {
    return this.requestJson<WatchlistRecord[]>("GET", "/api/v1/screener/watchlists");
  }

  async createWatchlist(payload: {
    name: string;
    segment: Segment;
    symbols: string[];
  }): Promise<{ id: number; name: string; segment: Segment }> {
    return this.requestJson("POST", "/api/v1/screener/watchlists", payload);
  }

  async fetchRecentSignals(limit = 100): Promise<ScreenerSignalRow[]> {
    return this.requestJson<ScreenerSignalRow[]>(
      "GET",
      `/api/v1/screener/signals?limit=${encodeURIComponent(limit)}`,
    );
  }

  async scanScreener(payload: {
    symbols: string[];
    exchange?: Exchange;
    segment?: Segment;
    style_profile: StyleProfile;
    directions?: Direction[];
  }): Promise<ScreenerScanResponse> {
    return this.requestJson<ScreenerScanResponse>("POST", "/api/v1/screener/scan", payload);
  }

  async fetchChartSeries(params: {
    exchange: Exchange;
    segment: Segment;
    interval: ChartInterval;
    symbol: string;
    limit?: number;
  }): Promise<ChartSeriesResponse> {
    const { exchange, segment, interval, symbol, limit = 300 } = params;
    const path =
      `/api/v1/charts/${encodeURIComponent(exchange)}/` +
      `${encodeURIComponent(segment)}/` +
      `${encodeURIComponent(interval)}/` +
      `${encodeURIComponent(symbol)}?limit=${encodeURIComponent(limit)}`;
    return this.requestJson<ChartSeriesResponse>("GET", path);
  }

  async fetchRiskState(params?: {
    strategyKey?: string;
    styleProfile?: StyleProfile | string;
    totalCapital?: number;
  }): Promise<RiskStateResponse> {
    const query = new URLSearchParams({
      strategy_key: params?.strategyKey ?? "sahil_5param",
      style_profile: params?.styleProfile ?? "swing_core",
      total_capital: String(params?.totalCapital ?? 1_000_000),
    });
    return this.requestJson<RiskStateResponse>("GET", `/api/v1/risk/state?${query.toString()}`);
  }

  async previewPositionSize(payload: {
    strategy_key: string;
    style_profile: StyleProfile | string;
    segment: Segment;
    entry_price: number;
    stop_loss: number;
    lot_size: number;
    total_capital: number;
    open_positions_count?: number;
  }): Promise<PositionSizePreviewResponse> {
    return this.requestJson<PositionSizePreviewResponse>("POST", "/api/v1/risk/size-preview", payload);
  }

  async stagePaperTrade(payload: StagePaperOrderPayload): Promise<PaperTradeUpdateResponse> {
    return this.requestJson<PaperTradeUpdateResponse>("POST", "/api/v1/paper/stage", payload);
  }

  private async requestJson<T>(
    method: "GET" | "POST" | "PUT" | "PATCH" | "DELETE",
    path: string,
    body?: unknown,
    retriedAuth = false,
  ): Promise<T> {
    const isMutation = method !== "GET";
    if (isMutation && !this.csrfToken) {
      await this.ensureSession();
    }

    const headers: Record<string, string> = {
      Accept: "application/json",
    };
    if (body !== undefined) {
      headers["Content-Type"] = "application/json";
    }
    if (isMutation && this.csrfToken) {
      headers["X-QuantPulse-Token"] = this.csrfToken;
    }

    const response = await this.fetchImpl(`${this.baseUrl}${path}`, {
      method,
      headers,
      body: body !== undefined ? JSON.stringify(body) : undefined,
    });

    if (!response.ok) {
      let detail = `HTTP ${response.status}`;
      try {
        const parsed = (await response.json()) as { detail?: string };
        if (parsed && typeof parsed.detail === "string") {
          detail = parsed.detail;
        }
      } catch {
        // Leave fallback status string if body is not JSON
      }

      // Retry once if boot session token rotated underneath an open tab
      if (
        response.status === 403 &&
        isMutation &&
        !retriedAuth &&
        detail.toLowerCase().includes("csrf")
      ) {
        await this.ensureSession();
        return this.requestJson<T>(method, path, body, true);
      }

      throw new ApiError(response.status, detail);
    }

    return (await response.json()) as T;
  }
}

export function buildWsUrl(token: string): string {
  const protocol = window.location.protocol === "https:" ? "wss:" : "ws:";
  return `${protocol}//${window.location.host}/ws/live?token=${encodeURIComponent(token)}`;
}
