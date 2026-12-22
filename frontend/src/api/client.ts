import type {
  BackfillCandlesPayload,
  BackfillCandlesResponse,
  BacktestReportResponse,
  BacktestRunHistoryItem,
  BacktestRunPayload,
  BhavcopySyncResponse,
  CapaUnlockPayload,
  ChartInterval,
  ChartSeriesResponse,
  CredentialsSavePayload,
  CredentialsSaveResponse,
  CsvImportResponse,
  Direction,
  Exchange,
  FnoLotSizeResponse,
  GrowwConnectResponse,
  LotSizesSyncResponse,
  PaperTradesListResponse,
  PaperTradeUpdateResponse,
  PositionSizePreviewResponse,
  RiskSnapshot,
  RiskStateResponse,
  ScannerStrategyMeta,
  ScreenerScanResponse,
  ScreenerSignalRow,
  ScreenerUniverseResponse,
  Segment,
  SessionBootstrapResponse,
  StagePaperOrderPayload,
  StyleProfile,
  SystemHealthResponse,
  SystemSettingsResponse,
  SystemSettingsUpdatePayload,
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

  async fetchSettings(): Promise<SystemSettingsResponse> {
    return this.requestJson<SystemSettingsResponse>("GET", "/api/v1/system/settings");
  }

  async updateSettings(payload: SystemSettingsUpdatePayload): Promise<SystemSettingsResponse> {
    return this.requestJson<SystemSettingsResponse>("PUT", "/api/v1/system/settings", payload);
  }

  async saveCredentials(payload: CredentialsSavePayload): Promise<CredentialsSaveResponse> {
    return this.requestJson<CredentialsSaveResponse>("POST", "/api/v1/system/credentials", payload);
  }

  async connectGroww(payload?: {
    force_refresh?: boolean;
    sync_instruments?: boolean;
  }): Promise<GrowwConnectResponse> {
    return this.requestJson<GrowwConnectResponse>(
      "POST",
      "/api/v1/system/groww/connect",
      payload ?? { force_refresh: false, sync_instruments: true },
    );
  }

  async backfillCandles(payload: BackfillCandlesPayload): Promise<BackfillCandlesResponse> {
    return this.requestJson<BackfillCandlesResponse>("POST", "/api/v1/screener/backfill", payload);
  }

  async triggerBackup(): Promise<{ status: string; backup_file: string }> {
    return this.requestJson("POST", "/api/v1/system/backup");
  }

  async sendTestAlert(): Promise<{ status: string; sent_count: number }> {
    return this.requestJson("POST", "/api/v1/system/alerts/test");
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

  async fetchScannerStrategies(): Promise<ScannerStrategyMeta[]> {
    return this.requestJson<ScannerStrategyMeta[]>("GET", "/api/v1/screener/strategies");
  }

  async fetchScreenerUniverse(params: {
    exchange?: Exchange;
    segment?: Segment;
    interval?: "1D" | "1H" | "15m";
    limit?: number;
  }): Promise<ScreenerUniverseResponse> {
    const query = new URLSearchParams({
      exchange: params.exchange ?? "NSE",
      segment: params.segment ?? "FNO",
      interval: params.interval ?? "1D",
      limit: String(params.limit ?? 300),
    });
    return this.requestJson<ScreenerUniverseResponse>(
      "GET",
      `/api/v1/screener/universe?${query.toString()}`,
    );
  }

  async scanScreener(payload: {
    symbols: string[];
    exchange?: Exchange;
    segment?: Segment;
    strategy_key?: string;
    style_profile: StyleProfile;
    directions?: Direction[];
    persist?: boolean;
  }): Promise<ScreenerScanResponse> {
    return this.requestJson<ScreenerScanResponse>("POST", "/api/v1/screener/scan", payload);
  }

  async syncBhavcopyEod(payload?: {
    days_back?: number;
    segment?: "CM" | "FO" | "BOTH";
    symbols?: string[];
    rebuild_htf?: boolean;
  }): Promise<BhavcopySyncResponse> {
    return this.requestJson<BhavcopySyncResponse>(
      "POST",
      "/api/v1/screener/sync-bhavcopy",
      payload ?? { days_back: 5, segment: "BOTH", rebuild_htf: true },
    );
  }

  async fetchFnoLotSize(symbol: string, segment: Segment = "FNO"): Promise<FnoLotSizeResponse> {
    return this.requestJson<FnoLotSizeResponse>(
      "GET",
      `/api/v1/screener/lot-sizes/${encodeURIComponent(symbol)}?segment=${encodeURIComponent(segment)}`,
    );
  }

  async syncFnoLotSizes(): Promise<LotSizesSyncResponse> {
    return this.requestJson<LotSizesSyncResponse>("POST", "/api/v1/screener/sync-lot-sizes");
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

  async runBacktest(payload: BacktestRunPayload): Promise<BacktestReportResponse> {
    return this.requestJson<BacktestReportResponse>("POST", "/api/v1/backtest/run", payload);
  }

  async fetchBacktestRuns(limit = 50): Promise<BacktestRunHistoryItem[]> {
    return this.requestJson<BacktestRunHistoryItem[]>(
      "GET",
      `/api/v1/backtest/runs?limit=${encodeURIComponent(limit)}`,
    );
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
    symbol?: string;
    entry_price: number;
    stop_loss: number;
    lot_size: number;
    total_capital: number;
    open_positions_count?: number;
  }): Promise<PositionSizePreviewResponse> {
    return this.requestJson<PositionSizePreviewResponse>("POST", "/api/v1/risk/size-preview", payload);
  }

  async unlockCapa(payload: CapaUnlockPayload): Promise<{ status: string; state: RiskSnapshot }> {
    return this.requestJson("POST", "/api/v1/risk/unlock-capa", payload);
  }

  async fetchPaperTrades(limit = 200): Promise<PaperTradesListResponse> {
    return this.requestJson<PaperTradesListResponse>(
      "GET",
      `/api/v1/paper/trades?limit=${encodeURIComponent(limit)}`,
    );
  }

  async stagePaperTrade(payload: StagePaperOrderPayload): Promise<PaperTradeUpdateResponse> {
    return this.requestJson<PaperTradeUpdateResponse>("POST", "/api/v1/paper/stage", payload);
  }

  async closePaperTrade(
    tradeId: number,
    payload: { exit_price: number; is_gap_event?: boolean; capa_notes?: string | null },
  ): Promise<PaperTradeUpdateResponse> {
    return this.requestJson<PaperTradeUpdateResponse>(
      "POST",
      `/api/v1/paper/trades/${encodeURIComponent(tradeId)}/close`,
      payload,
    );
  }

  async exportPaperExcelBlob(): Promise<Blob> {
    const response = await this.fetchImpl(`${this.baseUrl}/api/v1/paper/export`, {
      method: "GET",
    });
    if (!response.ok) {
      throw new ApiError(response.status, `Export failed (HTTP ${response.status})`);
    }
    return response.blob();
  }

  async importGrowwCsv(file: File): Promise<CsvImportResponse> {
    if (!this.csrfToken) {
      await this.ensureSession();
    }
    const formData = new FormData();
    formData.append("file", file);

    const headers: Record<string, string> = {};
    if (this.csrfToken) {
      headers["X-QuantPulse-Token"] = this.csrfToken;
    }

    const response = await this.fetchImpl(`${this.baseUrl}/api/v1/paper/import-csv`, {
      method: "POST",
      headers,
      body: formData,
    });
    if (!response.ok) {
      let detail = `CSV import failed (HTTP ${response.status})`;
      try {
        const parsed = (await response.json()) as { detail?: string };
        if (parsed?.detail) detail = parsed.detail;
      } catch {
        // Ignore parse failure
      }
      throw new ApiError(response.status, detail);
    }
    return (await response.json()) as CsvImportResponse;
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
