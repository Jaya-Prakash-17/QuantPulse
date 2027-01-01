import type {
  BackfillCandlesPayload,
  BackfillCandlesResponse,
  BacktestReportResponse,
  BacktestRunHistoryItem,
  BacktestRunPayload,
  BatchBacktestResponse,
  BhavcopySyncResponse,
  CapaUnlockPayload,
  CatalogIndicatorsResponse,
  CatalogStrategiesResponse,
  ChartInterval,
  ChartSeriesResponse,
  CredentialsSavePayload,
  CredentialsSaveResponse,
  CsvImportResponse,
  DeletePaperTradesResponse,
  Direction,
  Exchange,
  FnoLotSizeResponse,
  GrowwConnectResponse,
  LotSizesSyncResponse,
  ManualPaperTradePayload,
  PaperSimulationSummary,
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
  UniversePreset,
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
    preset?: UniversePreset;
    limit?: number;
  }): Promise<ScreenerUniverseResponse> {
    const query = new URLSearchParams({
      exchange: params.exchange ?? "NSE",
      segment: params.segment ?? "FNO",
      interval: params.interval ?? "1D",
      limit: String(params.limit ?? 300),
    });
    if (params.preset) {
      query.set("preset", params.preset);
    }
    return this.requestJson<ScreenerUniverseResponse>(
      "GET",
      `/api/v1/screener/universe?${query.toString()}`,
    );
  }

  async fetchCatalogStrategies(): Promise<CatalogStrategiesResponse> {
    return this.requestJson<CatalogStrategiesResponse>("GET", "/api/catalog/strategies");
  }

  async fetchCatalogIndicators(): Promise<CatalogIndicatorsResponse> {
    return this.requestJson<CatalogIndicatorsResponse>("GET", "/api/catalog/indicators");
  }

  async scanScreener(
    payload: {
      symbols: string[];
      exchange?: Exchange;
      segment?: Segment;
      strategy_key?: string;
      style_profile: StyleProfile;
      directions?: Direction[];
      persist?: boolean;
      include_secondary_scanners?: boolean;
      sl_mode?: "atr" | "swing_low" | "daily_swing_low";
      candle_tier_filter?: "OFF" | "TIER_1" | "TIER_1_2" | "ALL";
      candle_confirm_mode?: "high_break_stop" | "close_above_high";
      swing_lookback?: number;
      sl_buffer_atr?: number;
      min_sl_pct?: number;
      max_sl_pct?: number;
      lot1_rr?: number;
      runner_trail_mode?: "atr_pivot" | "daily_swing_low";
      skip_last_15m_entries?: boolean;
      skip_midday_chop?: boolean;
      regime_gate_enabled?: boolean;
      regime_gate_mode?: "off" | "ema_50_200" | "ema_20_50_200";
      block_opposing_divergence?: boolean;
    },
    signal?: AbortSignal,
  ): Promise<ScreenerScanResponse> {
    return this.requestJson<ScreenerScanResponse>(
      "POST",
      "/api/v1/screener/scan",
      payload,
      false,
      signal,
    );
  }

  async evaluateSetup(
    payload: import("../types/api").SetupEvaluatePayload,
    signal?: AbortSignal,
  ): Promise<import("../types/api").SetupEvaluateResponse> {
    return this.requestJson<import("../types/api").SetupEvaluateResponse>(
      "POST",
      "/api/v1/screener/evaluate",
      payload,
      false,
      signal,
    );
  }

  async syncOptionsSnapshot(): Promise<import("../types/api").OptionsSnapshotSyncResponse> {
    return this.requestJson<import("../types/api").OptionsSnapshotSyncResponse>(
      "POST",
      "/api/v1/screener/sync-options-snapshot",
    );
  }

  async fetchOptionsCoverage(): Promise<import("../types/api").OptionsHistoryCoverageResponse> {
    return this.requestJson<import("../types/api").OptionsHistoryCoverageResponse>(
      "GET",
      "/api/v1/screener/options-coverage",
    );
  }

  async syncOptionsHistory(payload?: {
    days_back?: number;
    start_date?: string;
    end_date?: string;
    symbols?: string[];
  }): Promise<import("../types/api").OptionsHistorySyncResponse> {
    return this.requestJson<import("../types/api").OptionsHistorySyncResponse>(
      "POST",
      "/api/v1/screener/sync-options-history",
      payload ?? { days_back: 90 },
    );
  }

  async fetchSyncStatus(): Promise<import("../types/api").SyncStatusResponse> {
    return this.requestJson<import("../types/api").SyncStatusResponse>(
      "GET",
      "/api/v1/screener/sync-status",
    );
  }

  async syncBhavcopyEod(payload?: {
    days_back?: number;
    segment?: "CM" | "FO" | "BOTH";
    source?: "NSE" | "GROWW";
    symbols?: string[];
    rebuild_htf?: boolean;
    auto_catchup?: boolean;
  }): Promise<BhavcopySyncResponse> {
    return this.requestJson<BhavcopySyncResponse>(
      "POST",
      "/api/v1/screener/sync-bhavcopy",
      payload ?? {
        days_back: 5,
        segment: "BOTH",
        source: "NSE",
        rebuild_htf: true,
        auto_catchup: true,
      },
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

  async fetchNseMarginRate(
    symbol: string,
    segment: Segment = "FNO",
  ): Promise<import("../types/api").NseMarginRateResponse> {
    return this.requestJson<import("../types/api").NseMarginRateResponse>(
      "GET",
      `/api/v1/screener/margins/${encodeURIComponent(symbol)}?segment=${encodeURIComponent(segment)}`,
    );
  }

  async syncNseMargins(): Promise<import("../types/api").NseMarginsSyncResponse> {
    return this.requestJson<import("../types/api").NseMarginsSyncResponse>(
      "POST",
      "/api/v1/screener/sync-margins",
    );
  }

  async fetchChartSeries(
    params: {
      exchange: Exchange;
      segment: Segment;
      interval: ChartInterval;
      symbol: string;
      limit?: number;
      emaFast?: number;
      emaSlow?: number;
      smaPeriod?: number;
      bbPeriod?: number;
      bbStd?: number;
      rsiPeriod?: number;
      rsiMaPeriod?: number;
      divRsiSource?: "active" | "rsi14";
      adxPeriod?: number;
      atrPeriod?: number;
      asOf?: string | null;
    },
    signal?: AbortSignal,
  ): Promise<ChartSeriesResponse> {
    const {
      exchange,
      segment,
      interval,
      symbol,
      limit = 300,
      emaFast,
      emaSlow,
      smaPeriod,
      bbPeriod,
      bbStd,
      rsiPeriod,
      rsiMaPeriod,
      divRsiSource,
      adxPeriod,
      atrPeriod,
      asOf,
    } = params;
    const query = new URLSearchParams({ limit: String(limit) });
    if (emaFast !== undefined) query.set("ema_fast", String(emaFast));
    if (emaSlow !== undefined) query.set("ema_slow", String(emaSlow));
    if (smaPeriod !== undefined) query.set("sma_period", String(smaPeriod));
    if (bbPeriod !== undefined) query.set("bb_period", String(bbPeriod));
    if (bbStd !== undefined) query.set("bb_std", String(bbStd));
    if (rsiPeriod !== undefined) query.set("rsi_period", String(rsiPeriod));
    if (rsiMaPeriod !== undefined) query.set("rsi_ma_period", String(rsiMaPeriod));
    if (divRsiSource !== undefined) query.set("div_rsi_source", divRsiSource);
    if (adxPeriod !== undefined) query.set("adx_period", String(adxPeriod));
    if (atrPeriod !== undefined) query.set("atr_period", String(atrPeriod));
    if (asOf) query.set("as_of", asOf);
    const path =
      `/api/v1/charts/${encodeURIComponent(exchange)}/` +
      `${encodeURIComponent(segment)}/` +
      `${encodeURIComponent(interval)}/` +
      `${encodeURIComponent(symbol)}?${query.toString()}`;
    return this.requestJson<ChartSeriesResponse>("GET", path, undefined, false, signal);
  }

  async runBacktest(payload: BacktestRunPayload): Promise<BacktestReportResponse> {
    return this.requestJson<BacktestReportResponse>("POST", "/api/v1/backtest/run", payload);
  }

  async runBatchBacktest(
    payload: import("../types/api").BatchBacktestPayload,
  ): Promise<import("../types/api").BatchBacktestResponse> {
    return this.requestJson<import("../types/api").BatchBacktestResponse>(
      "POST",
      "/api/v1/backtest/batch",
      payload,
    );
  }

  async startBatchBacktest(
    payload: import("../types/api").BatchBacktestPayload,
  ): Promise<import("../types/api").BatchBacktestStartResponse> {
    return this.requestJson<import("../types/api").BatchBacktestStartResponse>(
      "POST",
      "/api/v1/backtest/batch/start",
      payload,
    );
  }

  async fetchBatchBacktestStatus(
    jobId: string,
  ): Promise<import("../types/api").BatchBacktestStatusResponse> {
    return this.requestJson<import("../types/api").BatchBacktestStatusResponse>(
      "GET",
      `/api/v1/backtest/batch/status/${encodeURIComponent(jobId)}`,
    );
  }

  async cancelBatchBacktest(
    jobId: string,
  ): Promise<{ job_id: string; status: string }> {
    return this.requestJson<{ job_id: string; status: string }>(
      "POST",
      `/api/v1/backtest/batch/cancel/${encodeURIComponent(jobId)}`,
      {},
    );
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
    riskCapitalMode?: "CONSERVATIVE" | "DEDICATED_RISK";
  }): Promise<RiskStateResponse> {
    const query = new URLSearchParams({
      strategy_key: params?.strategyKey ?? "sahil_5param",
      style_profile: params?.styleProfile ?? "swing_core",
      total_capital: String(params?.totalCapital ?? 1_000_000),
    });
    if (params?.riskCapitalMode) {
      query.set("risk_capital_mode", params.riskCapitalMode);
    }
    return this.requestJson<RiskStateResponse>("GET", `/api/v1/risk/state?${query.toString()}`);
  }

  async previewPositionSize(payload: {
    strategy_key: string;
    style_profile: StyleProfile | string;
    segment: Segment;
    symbol?: string;
    direction?: "LONG" | "SHORT";
    entry_price: number;
    stop_loss: number;
    lot_size: number;
    total_capital: number;
    open_positions_count?: number;
    risk_capital_mode?: "CONSERVATIVE" | "DEDICATED_RISK";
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

  async addManualTrade(payload: ManualPaperTradePayload): Promise<PaperTradeUpdateResponse> {
    return this.requestJson<PaperTradeUpdateResponse>(
      "POST",
      "/api/v1/paper/trades/manual",
      payload,
    );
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

  async deletePaperTrade(
    tradeId: number,
    recalculateRiskState = false,
  ): Promise<DeletePaperTradesResponse> {
    return this.requestJson<DeletePaperTradesResponse>(
      "DELETE",
      `/api/v1/paper/trades/${encodeURIComponent(tradeId)}?recalculate_risk_state=${recalculateRiskState}`,
    );
  }

  async bulkDeletePaperTrades(
    tradeIds: number[],
    recalculateRiskState = false,
  ): Promise<DeletePaperTradesResponse> {
    return this.requestJson<DeletePaperTradesResponse>("POST", "/api/v1/paper/trades/bulk-delete", {
      trade_ids: tradeIds,
      recalculate_risk_state: recalculateRiskState,
    });
  }

  async simulatePaperEod(exchange: Exchange = "NSE"): Promise<PaperSimulationSummary> {
    return this.requestJson<PaperSimulationSummary>("POST", "/api/v1/paper/simulate-eod", {
      exchange,
    });
  }

  async exportBacktestBlob(
    report: BacktestReportResponse,
    format: "xlsx" | "csv",
  ): Promise<Blob> {
    return this.postBlob("/api/v1/backtest/export", { format, report });
  }

  async exportBatchBacktestBlob(
    batchReport: BatchBacktestResponse,
    format: "xlsx" | "csv",
  ): Promise<Blob> {
    return this.postBlob("/api/v1/backtest/batch/export", {
      format,
      batch_report: batchReport,
    });
  }

  private async postBlob(path: string, body: unknown): Promise<Blob> {
    if (!this.csrfToken) {
      await this.ensureSession();
    }
    const headers: Record<string, string> = { "Content-Type": "application/json" };
    if (this.csrfToken) {
      headers["X-QuantPulse-Token"] = this.csrfToken;
    }
    const response = await this.fetchImpl(`${this.baseUrl}${path}`, {
      method: "POST",
      headers,
      body: JSON.stringify(body),
    });
    if (!response.ok) {
      throw new ApiError(response.status, `Export failed (HTTP ${response.status})`);
    }
    return response.blob();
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
    signal?: AbortSignal,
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
      signal,
    });

    if (!response.ok) {
      let detail = `HTTP ${response.status}`;
      try {
        const parsed = (await response.json()) as {
          detail?: string | Array<{ loc?: Array<string | number>; msg?: string }>;
        };
        if (parsed && typeof parsed.detail === "string") {
          detail = parsed.detail;
        } else if (parsed && Array.isArray(parsed.detail) && parsed.detail.length > 0) {
          detail = `HTTP ${response.status}: ${parsed.detail
            .map((item) => {
              const loc = Array.isArray(item.loc) ? item.loc.join(".") : "field";
              return `${loc} (${item.msg ?? "invalid"})`;
            })
            .join(" • ")}`;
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
        return this.requestJson<T>(method, path, body, true, signal);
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
