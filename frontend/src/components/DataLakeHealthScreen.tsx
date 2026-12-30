import { useCallback, useEffect, useState } from "react";
import type { FormEvent } from "react";
import { Bell, Cpu, Database, HardDrive, KeyRound, Lock, Wifi } from "lucide-react";

import type { QuantPulseApiClient } from "../api/client";
import { ApiError } from "../api/client";
import { formatNum } from "../constants/styles";
import type {
  OptionsHistoryCoverageResponse,
  SystemHealthResponse,
  SystemSettingsResponse,
} from "../types/api";

interface DataLakeHealthScreenProps {
  api: QuantPulseApiClient;
  wsConnected: boolean;
  isFeedStale: boolean;
  onHealthUpdate?: (health: SystemHealthResponse) => void;
}

export function DataLakeHealthScreen({
  api,
  wsConnected,
  isFeedStale,
  onHealthUpdate,
}: DataLakeHealthScreenProps) {
  const [health, setHealth] = useState<SystemHealthResponse | null>(null);
  const [settingsView, setSettingsView] = useState<SystemSettingsResponse | null>(null);
  const [capSliderGb, setCapSliderGb] = useState<number>(2.0);
  const [isLoading, setIsLoading] = useState<boolean>(true);
  const [isConnectingGroww, setIsConnectingGroww] = useState<boolean>(false);
  const [isSyncingLots, setIsSyncingLots] = useState<boolean>(false);
  const [isSyncingMargins, setIsSyncingMargins] = useState<boolean>(false);
  const [optionsCoverage, setOptionsCoverage] =
    useState<OptionsHistoryCoverageResponse | null>(null);
  const [isSyncingOptions, setIsSyncingOptions] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);
  const [statusMsg, setStatusMsg] = useState<string | null>(null);

  // Write-only credential inputs (SEC-001: never read/pre-fill stored secrets)
  const [apiKey, setApiKey] = useState("");
  const [apiSecret, setApiSecret] = useState("");
  const [totpSecret, setTotpSecret] = useState("");
  const [telegramToken, setTelegramToken] = useState("");

  const loadTelemetry = useCallback(async () => {
    setIsLoading(true);
    setError(null);
    try {
      const [h, s] = await Promise.all([api.fetchHealth(), api.fetchSettings()]);
      setHealth(h);
      setSettingsView(s);
      setCapSliderGb(s.data_storage_cap_gb);
      onHealthUpdate?.(h);
      if (typeof api.fetchOptionsCoverage === "function") {
        api
          .fetchOptionsCoverage()
          .then((cov) => setOptionsCoverage(cov))
          .catch(() => {});
      }
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Failed to load system telemetry");
    } finally {
      setIsLoading(false);
    }
  }, [api, onHealthUpdate]);

  useEffect(() => {
    void loadTelemetry();
  }, [loadTelemetry]);

  async function handleSettingPatch(patch: Parameters<QuantPulseApiClient["updateSettings"]>[0]) {
    setError(null);
    setStatusMsg(null);
    try {
      const updated = await api.updateSettings(patch);
      setSettingsView(updated);
      setCapSliderGb(updated.data_storage_cap_gb);
      const latestHealth = await api.fetchHealth();
      setHealth(latestHealth);
      onHealthUpdate?.(latestHealth);
      setStatusMsg("Runtime setting saved.");
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Failed to update settings");
    }
  }

  async function handleRefreshLatestOptions() {
    setIsSyncingOptions(true);
    setError(null);
    setStatusMsg(null);
    try {
      const res = await api.syncOptionsSnapshot();
      const cov = await api.fetchOptionsCoverage();
      setOptionsCoverage(cov);
      setStatusMsg(
        res.exists
          ? `Latest options snapshot synced (${res.snapshot_date} • ${res.symbols_count} syms • ${res.file_size_kb} KB).`
          : "No recent NSE F&O Bhavcopy option snapshot found.",
      );
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Failed refreshing options snapshot");
    } finally {
      setIsSyncingOptions(false);
    }
  }

  async function handleBackfillOptions(daysBack: number) {
    setIsSyncingOptions(true);
    setError(null);
    setStatusMsg(null);
    try {
      const res = await api.syncOptionsHistory({ days_back: daysBack });
      setOptionsCoverage(res.coverage);
      setStatusMsg(
        `Options history backfill (${daysBack}d) complete: ${res.rows_appended.toLocaleString("en-IN")} rows (${res.coverage.total_size_mb} MB).`,
      );
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Options history backfill failed");
    } finally {
      setIsSyncingOptions(false);
    }
  }

  async function handleSaveCredentials(event: FormEvent) {
    event.preventDefault();
    setError(null);
    setStatusMsg(null);
    try {
      const res = await api.saveCredentials({
        groww_api_key: apiKey.trim() || undefined,
        groww_api_secret: apiSecret.trim() || undefined,
        groww_totp_secret: totpSecret.trim() || undefined,
        telegram_bot_token: telegramToken.trim() || undefined,
      });
      setApiKey("");
      setApiSecret("");
      setTotpSecret("");
      setTelegramToken("");
      const latestHealth = await api.fetchHealth();
      setHealth(latestHealth);
      onHealthUpdate?.(latestHealth);
      if (res.broker_auth_error) {
        setError(`Saved to Credential Manager, but Groww auth reported: ${res.broker_auth_error}`);
      } else {
        setStatusMsg(
          `Saved to OS Credential Manager (${res.fields.join(", ")}). Groww status: ${res.broker_auth_status ?? "SAVED"} • Instruments: ${res.instruments_count ?? 0}.`,
        );
      }
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Credential save failed");
    }
  }

  async function handleConnectGroww() {
    setError(null);
    setStatusMsg(null);
    setIsConnectingGroww(true);
    try {
      const res = await api.connectGroww({ force_refresh: true, sync_instruments: true });
      const latestHealth = await api.fetchHealth();
      setHealth(latestHealth);
      onHealthUpdate?.(latestHealth);
      if (res.broker_connected) {
        setStatusMsg(
          `Groww connected (${res.broker_auth_status}) • ${res.instruments_count} instruments synced to SQLite.`,
        );
      } else {
        setError(res.broker_auth_error || `Groww status: ${res.broker_auth_status}`);
      }
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Groww connect failed");
    } finally {
      setIsConnectingGroww(false);
    }
  }

  async function handleBackup() {
    setError(null);
    setStatusMsg(null);
    try {
      const res = await api.triggerBackup();
      setStatusMsg(`Created SQLite hot backup: ${res.backup_file}`);
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Backup failed");
    }
  }

  async function handleTestAlert() {
    setError(null);
    setStatusMsg(null);
    try {
      const res = await api.sendTestAlert();
      setStatusMsg(`Alert service test executed (${res.sent_count} channel(s) dispatched).`);
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Alert test failed");
    }
  }

  async function handleSyncNseLots() {
    setError(null);
    setStatusMsg(null);
    setIsSyncingLots(true);
    try {
      const res = await api.syncFnoLotSizes();
      const latestHealth = await api.fetchHealth();
      setHealth(latestHealth);
      onHealthUpdate?.(latestHealth);
      setStatusMsg(
        `Synced ${res.symbols_synced} official NSE F&O lot sizes (${res.effective_month ?? "active"} • ${res.source}).`,
      );
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "NSE F&O lot sync failed");
    } finally {
      setIsSyncingLots(false);
    }
  }

  async function handleSyncNseMargins() {
    setError(null);
    setStatusMsg(null);
    setIsSyncingMargins(true);
    try {
      const res = await api.syncNseMargins();
      const latestHealth = await api.fetchHealth();
      setHealth(latestHealth);
      onHealthUpdate?.(latestHealth);
      setStatusMsg(
        `Synced ${res.symbols_synced} NSE Clearing margins (${res.fno_symbols_count} F&O SPAN+ELM / ${res.cash_symbols_count} Cash VaR • ${res.fovolt_date ?? "latest"}).`,
      );
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "NSE Clearing margin sync failed");
    } finally {
      setIsSyncingMargins(false);
    }
  }

  const rssPct = health ? Math.min(100, (health.process_rss_mb / health.ram_target_mb) * 100) : 0;
  const dataGb = health ? health.data_dir_used_mb / 1024 : 0;

  return (
    <div className="space-y-4" data-testid="screen-datalake-health">
      {error && (
        <div role="alert" className="rounded-lg border border-red-500/40 bg-red-950/40 px-4 py-2.5 text-xs text-red-200">
          {error}
        </div>
      )}
      {statusMsg && (
        <div role="status" className="rounded-lg border border-[#10B981]/40 bg-[#10B981]/12 px-4 py-2 text-xs text-emerald-100">
          {statusMsg}
        </div>
      )}

      {isLoading && !health ? (
        <div className="grid grid-cols-1 gap-4 md:grid-cols-3" aria-busy="true">
          <div className="h-44 animate-pulse rounded-xl bg-[#111827]" />
          <div className="h-44 animate-pulse rounded-xl bg-[#111827]" />
          <div className="h-44 animate-pulse rounded-xl bg-[#111827]" />
        </div>
      ) : (
        <>
          {/* Top 3 Bento Telemetry Cards */}
          <div className="grid grid-cols-1 gap-4 md:grid-cols-3">
            <div className="bento-card space-y-2.5 p-4">
              <div className="flex items-center justify-between">
                <span className="flex items-center gap-2 text-sm font-semibold text-slate-100">
                  <KeyRound className="h-4 w-4 text-[#10B981]" aria-hidden="true" />
                  Groww Trade API (BYOK)
                </span>
                <span className="rounded bg-[#F59E0B]/15 px-2 py-0.5 text-[10px] font-bold text-[#F59E0B]">
                  {health?.execution_mode ?? "PAPER_ONLY"}
                </span>
              </div>
              <p className="text-xs text-slate-400">
                Credentials stored strictly in Windows OS Credential Manager (SEC-001), never
                returned via REST API.
              </p>
              <div className="tabular-mono flex flex-wrap items-center justify-between gap-2 text-xs text-slate-300">
                <span>
                  Auth:{" "}
                  <strong
                    className={
                      health?.broker_connected ? "text-[#10B981]" : "text-[#F59E0B]"
                    }
                  >
                    {health?.broker_auth_status ?? "MOCK_MODE"}
                  </strong>
                </span>
                <span>
                  Instruments: <strong>{health?.instruments_count ?? 0}</strong> • WS Cap:{" "}
                  <strong>{settingsView?.ws_max_instruments ?? 200}</strong>
                </span>
              </div>
              {health?.credentials_status && (
                <div className="flex flex-wrap gap-1.5 text-[10px]">
                  <span
                    className={`rounded px-1.5 py-0.5 font-semibold ${
                      health.credentials_status.has_groww_api_key
                        ? "bg-[#10B981]/20 text-[#10B981]"
                        : "bg-slate-800 text-slate-400"
                    }`}
                  >
                    API Key {health.credentials_status.has_groww_api_key ? "SAVED" : "MISSING"}
                  </span>
                  <span
                    className={`rounded px-1.5 py-0.5 font-semibold ${
                      health.credentials_status.has_groww_api_secret ||
                      health.credentials_status.has_groww_totp_secret
                        ? "bg-[#10B981]/20 text-[#10B981]"
                        : "bg-slate-800 text-slate-400"
                    }`}
                  >
                    {health.credentials_status.has_groww_totp_secret
                      ? "TOTP SAVED"
                      : health.credentials_status.has_groww_api_secret
                        ? "SECRET SAVED"
                        : "SECRET / TOTP MISSING"}
                  </span>
                  <span
                    className={`rounded px-1.5 py-0.5 font-semibold ${
                      health.credentials_status.has_valid_daily_token
                        ? "bg-[#06B6D4]/20 text-[#06B6D4]"
                        : "bg-slate-800 text-slate-400"
                    }`}
                  >
                    Daily Token {health.credentials_status.has_valid_daily_token ? "CACHED" : "PENDING"}
                  </span>
                </div>
              )}
              {health?.broker_auth_error && (
                <p className="rounded border border-red-500/30 bg-red-950/30 px-2 py-1 text-[11px] text-red-200">
                  {health.broker_auth_error}
                </p>
              )}
            </div>

            <div className="bento-card space-y-2.5 p-4">
              <div className="flex items-center justify-between">
                <span className="flex items-center gap-2 text-sm font-semibold text-slate-100">
                  <Wifi className="h-4 w-4 text-[#06B6D4]" aria-hidden="true" />
                  WebSocket &amp; Quote Poller
                </span>
                <span
                  data-testid="datalake-stream-status-badge"
                  className={`rounded px-2 py-0.5 text-[10px] font-bold ${
                    Boolean(health?.broker_connected) && wsConnected && !isFeedStale
                      ? "bg-[#10B981]/20 text-[#10B981]"
                      : "bg-[#F59E0B]/20 text-[#F59E0B]"
                  }`}
                >
                  {Boolean(health?.broker_connected) && wsConnected && !isFeedStale
                    ? "STREAMING"
                    : !health?.broker_connected
                      ? "EOD / MOCK_MODE"
                      : "STALE / IDLE"}
                </span>
              </div>
              <dl className="tabular-mono grid grid-cols-2 gap-2 text-xs">
                <div>
                  <dt className="text-[11px] text-slate-400">Ticks Processed</dt>
                  <dd className="font-bold text-slate-100">{health?.ticks_processed ?? 0}</dd>
                </div>
                <div>
                  <dt className="text-[11px] text-slate-400">Queue / Dropped</dt>
                  <dd className="font-bold text-slate-100">
                    {health?.ws_queue_size ?? 0} /{" "}
                    {(health?.dropped_overflow_ticks ?? 0) + (health?.dropped_out_of_order_ticks ?? 0)}
                  </dd>
                </div>
              </dl>
              <label className="flex items-center justify-between rounded border border-[#1F2937] bg-[#0B0F17] px-2.5 py-2 text-xs">
                <span className="text-slate-200">
                  DEC-07 Active Chart Quote Poll ({settingsView?.quote_poll_interval_sec ?? 15}s)
                </span>
                <input
                  type="checkbox"
                  aria-label="Toggle DEC-07 Live Chart Quote Polling"
                  checked={Boolean(settingsView?.live_quote_polling_enabled)}
                  onChange={(e) =>
                    void handleSettingPatch({ live_quote_polling_enabled: e.target.checked })
                  }
                />
              </label>
            </div>

            <div className="bento-card space-y-2.5 p-4">
              <div className="flex items-center justify-between">
                <span className="flex items-center gap-2 text-sm font-semibold text-slate-100">
                  <Cpu className="h-4 w-4 text-[#06B6D4]" aria-hidden="true" />
                  Laptop Health (8 GB RAM Mode)
                </span>
              </div>
              <div className="tabular-mono space-y-2 text-xs">
                <div>
                  <div className="flex justify-between text-slate-300">
                    <span>App RSS RAM</span>
                    <span>
                      {health?.process_rss_mb ?? 0} / {health?.ram_target_mb ?? 350} MB
                    </span>
                  </div>
                  <div className="mt-1 h-2 overflow-hidden rounded-full bg-[#0B0F17]">
                    <div
                      className="h-full bg-[#10B981]"
                      style={{ width: `${Math.round(rssPct)}%` }}
                    />
                  </div>
                </div>
                <div className="flex justify-between text-slate-400">
                  <span>DuckDB Live / Backtest Caps</span>
                  <span className="text-slate-200">
                    {health?.duckdb_live_limit_mb ?? 256} / {health?.duckdb_backtest_limit_mb ?? 512} MB
                  </span>
                </div>
                <div className="flex justify-between text-slate-400">
                  <span>OS Free Disk</span>
                  <span className="text-slate-200">
                    {formatNum((health?.os_free_disk_mb ?? 0) / 1024, 2)} GB
                  </span>
                </div>
              </div>
            </div>
          </div>

          {/* Bottom Split: Storage Cap & Credentials (Left) + Brokers & Opt-In Alerts (Right) */}
          <div className="grid grid-cols-1 gap-4 xl:grid-cols-12">
            <section className="bento-card space-y-4 p-4 xl:col-span-6">
              <div className="flex items-center justify-between border-b border-[#1F2937] pb-2.5">
                <div className="flex items-center gap-2">
                  <Database className="h-4 w-4 text-[#06B6D4]" aria-hidden="true" />
                  <h2 className="text-sm font-semibold text-slate-100">
                    Local Parquet Candle Lake &amp; Storage Budget
                  </h2>
                </div>
                <span className="tabular-mono text-xs text-cyan-300">
                  {formatNum(dataGb, 3)} / {formatNum(capSliderGb, 1)} GB
                </span>
              </div>

              <div className="space-y-2 text-xs">
                <label htmlFor="storage-cap-slider" className="block font-medium text-slate-300">
                  data/ Directory Cap Slider ({formatNum(capSliderGb, 1)} GB)
                </label>
                <div className="flex items-center gap-3">
                  <input
                    id="storage-cap-slider"
                    data-testid="storage-cap-slider"
                    type="range"
                    min="0.5"
                    max="20"
                    step="0.5"
                    value={capSliderGb}
                    onChange={(e) => setCapSliderGb(Number.parseFloat(e.target.value))}
                    className="w-full accent-[#06B6D4]"
                  />
                  <button
                    type="button"
                    onClick={() => void handleSettingPatch({ data_storage_cap_gb: capSliderGb })}
                    className="rounded bg-[#06B6D4] px-3 py-1.5 text-xs font-bold text-slate-950"
                  >
                    Apply Cap
                  </button>
                </div>
                <div className="flex items-center justify-between rounded border border-[#1F2937] bg-[#0B0F17] p-2.5 text-slate-300">
                  <span>Auto Roll-Up 1m → 15m after 90 days (ZSTD Parquet)</span>
                  <span className="font-bold text-[#10B981]">ON</span>
                </div>
                <div className="flex items-center justify-between rounded border border-[#1F2937] bg-[#0B0F17] p-2.5 text-slate-300">
                  <span>Corporate Action Ledger &amp; Split Self-Heal</span>
                  <span className="tabular-mono font-bold text-[#06B6D4]">
                    {health?.corporate_actions_count ?? 0} actions
                  </span>
                </div>
                <div className="flex items-center justify-between rounded border border-[#1F2937] bg-[#0B0F17] p-2.5 text-slate-300">
                  <span>
                    Official NSE F&amp;O Lots{" "}
                    <strong className="tabular-mono text-[#10B981]">
                      ({health?.fno_lot_sizes_count ?? 0})
                    </strong>
                  </span>
                  <button
                    type="button"
                    data-testid="sync-nse-lots-btn"
                    onClick={handleSyncNseLots}
                    disabled={isSyncingLots}
                    className="rounded border border-cyan-500/40 bg-cyan-500/10 px-2.5 py-1 text-[11px] font-semibold text-cyan-300 hover:bg-cyan-500/20 disabled:opacity-60"
                  >
                    {isSyncingLots ? "Syncing…" : "Sync NSE Lots"}
                  </button>
                </div>
                <div className="flex items-center justify-between rounded border border-[#1F2937] bg-[#0B0F17] p-2.5 text-slate-300">
                  <span>
                    NSE Margins (SPAN+ELM &amp; VaR){" "}
                    <strong className="tabular-mono text-[#10B981]">
                      ({health?.nse_margin_rates_count ?? 0}
                      {health?.nse_margin_trade_date ? ` • ${health.nse_margin_trade_date}` : ""})
                    </strong>
                  </span>
                  <button
                    type="button"
                    data-testid="sync-nse-margins-btn"
                    onClick={handleSyncNseMargins}
                    disabled={isSyncingMargins}
                    className="rounded border border-cyan-500/40 bg-cyan-500/10 px-2.5 py-1 text-[11px] font-semibold text-cyan-300 hover:bg-cyan-500/20 disabled:opacity-60"
                  >
                    {isSyncingMargins ? "Syncing…" : "Sync NSE Margins"}
                  </button>
                </div>

                {/* V2.8 Compact NSE F&O Options Data Lake Card */}
                <div
                  data-testid="options-datalake-card"
                  className="space-y-2 rounded border border-[#1F2937] bg-[#0B0F17] p-2.5"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2 text-slate-200">
                    <span className="font-semibold">NSE F&amp;O Options Data Lake</span>
                    <span className="tabular-mono text-[10px] text-cyan-300">
                      {optionsCoverage
                        ? `${optionsCoverage.symbols_count} syms • ${optionsCoverage.total_size_mb} MB`
                        : "—"}
                    </span>
                  </div>
                  <div className="tabular-mono flex flex-wrap justify-between gap-2 text-[10px] text-slate-400">
                    <span>
                      Latest EOD:{" "}
                      <strong className="text-slate-200">
                        {optionsCoverage?.latest_snapshot.exists
                          ? `${optionsCoverage.latest_snapshot.snapshot_date ?? "—"} (${optionsCoverage.latest_snapshot.symbols_count} syms)`
                          : "Not synced"}
                      </strong>
                    </span>
                    <span>
                      History:{" "}
                      <strong className="text-slate-200">
                        {optionsCoverage?.min_date && optionsCoverage?.max_date
                          ? `${optionsCoverage.min_date} → ${optionsCoverage.max_date}`
                          : "Empty"}
                      </strong>
                    </span>
                  </div>
                  <div className="flex flex-wrap gap-1.5">
                    <button
                      type="button"
                      disabled={isSyncingOptions}
                      data-testid="options-refresh-latest-btn"
                      onClick={() => void handleRefreshLatestOptions()}
                      className="rounded border border-cyan-500/40 bg-cyan-500/10 px-2 py-1 text-[10px] font-semibold text-cyan-300 hover:bg-cyan-500/20 disabled:opacity-60"
                    >
                      {isSyncingOptions ? "Syncing…" : "Refresh Latest (2s)"}
                    </button>
                    <button
                      type="button"
                      disabled={isSyncingOptions}
                      data-testid="options-backfill-90d-btn"
                      onClick={() => void handleBackfillOptions(90)}
                      className="rounded border border-[#2A3142] bg-[#111827] px-2 py-1 text-[10px] font-semibold text-slate-200 hover:border-cyan-400 disabled:opacity-60"
                    >
                      Backfill 90D Options
                    </button>
                    <button
                      type="button"
                      disabled={isSyncingOptions}
                      data-testid="options-backfill-1y-btn"
                      onClick={() => void handleBackfillOptions(365)}
                      className="rounded border border-[#2A3142] bg-[#111827] px-2 py-1 text-[10px] font-semibold text-slate-200 hover:border-cyan-400 disabled:opacity-60"
                    >
                      Backfill 1Y Options
                    </button>
                  </div>
                </div>
              </div>

              {(health?.split_suspect_symbols?.length || health?.recent_sync_events?.length) ? (
                <div
                  className="space-y-1.5 rounded-lg border border-[#1F2937] bg-[#0B0F17] p-2.5 text-[11px]"
                  data-testid="self-healing-sync-banner"
                >
                  {health?.split_suspect_symbols && health.split_suspect_symbols.length > 0 && (
                    <div className="flex flex-wrap items-center gap-1.5 text-amber-300">
                      <span className="rounded bg-[#F59E0B]/20 px-1.5 py-0.5 text-[10px] font-bold text-[#F59E0B]">
                        SPLIT_SUSPECT QUARANTINE
                      </span>
                      <span>{health.split_suspect_symbols.join(", ")}</span>
                    </div>
                  )}
                  {health?.recent_sync_events?.slice(0, 3).map((ev) => (
                    <div key={ev.id} className="flex items-center justify-between gap-2 text-slate-300">
                      <span className="flex items-center gap-1.5">
                        <span
                          className={`rounded px-1.5 py-0.5 text-[10px] font-bold ${
                            ev.event_type === "AUTO_HEALED_SPLIT"
                              ? "bg-[#10B981]/20 text-[#10B981]"
                              : "bg-[#F59E0B]/20 text-[#F59E0B]"
                          }`}
                        >
                          {ev.event_type}
                        </span>
                        <strong className="text-slate-100">{ev.symbol}</strong>
                      </span>
                      <span className="tabular-mono text-[10px] text-slate-400">
                        {ev.event_time_utc.slice(0, 16).replace("T", " ")}
                      </span>
                    </div>
                  ))}
                </div>
              ) : null}

              <div className="flex items-center justify-between border-t border-[#1F2937] pt-3">
                <span className="flex items-center gap-2 text-xs text-slate-300">
                  <HardDrive className="h-4 w-4 text-slate-400" aria-hidden="true" />
                  SQLite WAL Hot Backup (sqlite3.backup)
                </span>
                <button
                  type="button"
                  onClick={handleBackup}
                  className="rounded border border-[#1F2937] bg-[#0B0F17] px-3 py-1.5 text-xs font-semibold text-slate-100 hover:border-cyan-500/40"
                >
                  Create Hot Backup Now
                </button>
              </div>

              <form onSubmit={handleSaveCredentials} className="space-y-2 border-t border-[#1F2937] pt-3">
                <h3 className="text-xs font-semibold text-slate-200">
                  Save API Secrets (Write-Only → Windows Credential Manager)
                </h3>
                <p className="text-[11px] text-slate-400">
                  Provide Groww API Key + either API Secret (daily approval) or TOTP Secret (auto 6-digit OTP).
                </p>
                <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                  <input
                    type="password"
                    autoComplete="off"
                    aria-label="Groww API Key"
                    placeholder="Groww API Key"
                    value={apiKey}
                    onChange={(e) => setApiKey(e.target.value)}
                    className="rounded border border-[#1F2937] bg-[#0B0F17] px-2.5 py-1.5 text-xs text-slate-100"
                  />
                  <input
                    type="password"
                    autoComplete="off"
                    aria-label="Groww API Secret"
                    placeholder="Groww API Secret (if not using TOTP)"
                    value={apiSecret}
                    onChange={(e) => setApiSecret(e.target.value)}
                    className="rounded border border-[#1F2937] bg-[#0B0F17] px-2.5 py-1.5 text-xs text-slate-100"
                  />
                  <input
                    type="password"
                    autoComplete="off"
                    aria-label="Groww TOTP Secret"
                    placeholder="Groww TOTP Secret (recommended if enabled)"
                    value={totpSecret}
                    onChange={(e) => setTotpSecret(e.target.value)}
                    className="rounded border border-[#1F2937] bg-[#0B0F17] px-2.5 py-1.5 text-xs text-slate-100"
                  />
                  <input
                    type="password"
                    autoComplete="off"
                    aria-label="Telegram Bot Token"
                    placeholder="Telegram Bot Token (optional)"
                    value={telegramToken}
                    onChange={(e) => setTelegramToken(e.target.value)}
                    className="rounded border border-[#1F2937] bg-[#0B0F17] px-2.5 py-1.5 text-xs text-slate-100"
                  />
                </div>
                <div className="flex flex-wrap gap-2">
                  <button
                    type="submit"
                    className="rounded bg-[#10B981] px-3 py-1.5 text-xs font-bold text-slate-950"
                  >
                    Save &amp; Connect Groww
                  </button>
                  <button
                    type="button"
                    data-testid="connect-groww-btn"
                    disabled={isConnectingGroww}
                    onClick={handleConnectGroww}
                    className="rounded border border-[#06B6D4]/50 bg-[#06B6D4]/10 px-3 py-1.5 text-xs font-semibold text-cyan-300 hover:bg-[#06B6D4]/20 disabled:opacity-60"
                  >
                    {isConnectingGroww ? "Connecting…" : "Connect & Sync Instruments"}
                  </button>
                </div>
              </form>
            </section>

            <section className="bento-card space-y-4 p-4 xl:col-span-6">
              <div className="border-b border-[#1F2937] pb-2.5">
                <h2 className="text-sm font-semibold text-slate-100">
                  Broker Adapters &amp; Opt-In Alerts
                </h2>
              </div>

              <div className="space-y-2 text-xs">
                <div className="flex items-center justify-between rounded-lg border border-[#10B981]/50 bg-[#10B981]/10 px-3 py-2.5">
                  <span className="font-semibold text-slate-100">
                    Groww (V1 Paper Only) • {health?.broker_connected ? "Connected" : health?.broker_auth_status ?? "Standby"}
                  </span>
                  <span className="rounded bg-[#10B981]/20 px-2 py-0.5 text-[10px] font-bold text-[#10B981]">
                    {health?.broker_connected ? "LIVE DATA" : "ACTIVE V1"}
                  </span>
                </div>

                {/* UI-006 #5: Zerodha, Dhan, Upstox explicitly labeled V2 Planned */}
                {["Zerodha Kite", "Dhan HQ", "Upstox"].map((broker) => (
                  <div
                    key={broker}
                    className="flex items-center justify-between rounded-lg border border-[#1F2937] bg-[#0B0F17] px-3 py-2 text-slate-500"
                  >
                    <span className="flex items-center gap-2">
                      <Lock className="h-3.5 w-3.5" aria-hidden="true" />
                      {broker}
                    </span>
                    <span className="rounded bg-slate-800 px-2 py-0.5 text-[10px] font-semibold text-slate-400">
                      V2 Planned
                    </span>
                  </div>
                ))}
              </div>

              <div className="space-y-2.5 border-t border-[#1F2937] pt-3 text-xs">
                <div className="flex items-center justify-between">
                  <span className="flex items-center gap-2 font-semibold text-slate-200">
                    <Bell className="h-4 w-4 text-[#06B6D4]" aria-hidden="true" />
                    Opt-In Notification Channels (SEC-008)
                  </span>
                  <button
                    type="button"
                    onClick={handleTestAlert}
                    className="rounded border border-[#1F2937] bg-[#0B0F17] px-2.5 py-1 text-xs font-semibold text-cyan-300"
                  >
                    Test Alert
                  </button>
                </div>

                <label className="flex items-center justify-between rounded border border-[#1F2937] bg-[#0B0F17] px-3 py-2">
                  <span className="text-slate-300">Windows Desktop Notifications</span>
                  <input
                    type="checkbox"
                    checked={Boolean(settingsView?.desktop_alerts_enabled)}
                    onChange={(e) =>
                      void handleSettingPatch({ desktop_alerts_enabled: e.target.checked })
                    }
                  />
                </label>

                <label className="flex items-center justify-between rounded border border-[#1F2937] bg-[#0B0F17] px-3 py-2">
                  <span className="text-slate-300">Telegram Alerts (no account balances/IDs sent)</span>
                  <input
                    type="checkbox"
                    checked={Boolean(settingsView?.telegram_alerts_enabled)}
                    onChange={(e) =>
                      void handleSettingPatch({ telegram_alerts_enabled: e.target.checked })
                    }
                  />
                </label>
              </div>
            </section>
          </div>
        </>
      )}
    </div>
  );
}
