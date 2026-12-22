/**
 * QuantPulse TypeScript contracts matching FastAPI /api/v1/* and /ws/live payloads.
 */

export type StyleProfile =
  | "trend_invest"
  | "positional"
  | "swing_core"
  | "day_trading"
  | "scalping";

export type Segment = "CASH" | "FNO";
export type Exchange = "NSE" | "BSE";
export type Direction = "LONG" | "SHORT";
export type OrderType = "BUY_STOP" | "SELL_STOP" | "BUY_LIMIT" | "SELL_LIMIT";
export type ChartInterval = "1m" | "3m" | "5m" | "15m" | "30m" | "1H" | "1D" | "1W" | "1M";
export type CircuitState = "INDIFFERENT" | "ALERT" | "REACT" | "QUIT";

export type NavScreenId = "screener" | "charts" | "backtest" | "risk_journal" | "datalake";

export interface SessionBootstrapResponse {
  csrf_token: string;
  execution_mode: "PAPER_ONLY" | string;
  version: string;
}

export interface SystemHealthResponse {
  status: string;
  execution_mode: "PAPER_ONLY" | string;
  version: string;
  process_rss_mb: number;
  ram_target_mb: number;
  duckdb_live_limit_mb: number;
  duckdb_backtest_limit_mb: number;
  data_dir_used_mb: number;
  data_storage_cap_gb: number;
  os_free_disk_mb: number;
  ws_running: boolean;
  ws_queue_size: number;
  dropped_overflow_ticks: number;
  dropped_out_of_order_ticks: number;
  ticks_processed: number;
  is_feed_stale: boolean;
  live_quote_polling_enabled: boolean;
  broker_mode?: "MOCK" | "GROWW" | string;
  broker_connected?: boolean;
  broker_auth_status?: string;
  broker_auth_error?: string | null;
  instruments_count?: number;
  credentials_status?: {
    has_groww_api_key: boolean;
    has_groww_api_secret: boolean;
    has_groww_totp_secret: boolean;
    has_valid_daily_token: boolean;
    has_telegram_bot_token: boolean;
  };
  corporate_actions_count?: number;
  fno_lot_sizes_count?: number;
  split_suspect_symbols?: string[];
  recent_sync_events?: Array<{
    id: number;
    event_time_utc: string;
    symbol: string;
    event_type: string;
    details_json: string;
  }>;
}

export interface CredentialsSaveResponse {
  status: string;
  fields: string[];
  broker_mode?: string;
  broker_connected?: boolean;
  broker_auth_status?: string;
  broker_auth_error?: string | null;
  instruments_count?: number;
}

export interface GrowwConnectResponse {
  status: string;
  broker_mode: string;
  broker_connected: boolean;
  broker_auth_status: string;
  broker_auth_error: string | null;
  instruments_count: number;
}

export interface BackfillCandlesPayload {
  symbols: string[];
  exchange: Exchange;
  segment: Segment;
  intervals?: ChartInterval[];
  lookback_days?: number;
}

export interface BackfillCandlesResponse {
  status: string;
  broker_mode: string;
  total_bars_saved: number;
  results: Array<{
    symbol: string;
    groww_symbol: string;
    interval: string;
    bars_saved: number;
    error?: string;
  }>;
}

export interface SystemSettingsResponse {
  execution_mode: "PAPER_ONLY" | string;
  data_storage_cap_gb: number;
  live_quote_polling_enabled: boolean;
  quote_poll_interval_sec: number;
  desktop_alerts_enabled: boolean;
  telegram_alerts_enabled: boolean;
  ws_max_instruments: number;
}

export interface SystemSettingsUpdatePayload {
  live_quote_polling_enabled?: boolean;
  data_storage_cap_gb?: number;
  desktop_alerts_enabled?: boolean;
  telegram_alerts_enabled?: boolean;
}

export interface CredentialsSavePayload {
  groww_api_key?: string;
  groww_api_secret?: string;
  groww_totp_secret?: string;
  telegram_bot_token?: string;
}

export interface WatchlistRecord {
  id: number;
  name: string;
  segment: Segment;
  symbols: string[];
  created_at: string;
}

export interface OptionsRegimeAlertPayload {
  adx_14: number | null;
  regime_label: string;
  banner_text: string;
}

export interface CorporateActionWarning {
  code: string;
  event_date_utc: string;
  prev_close: number;
  curr_close: number;
  ratio: number;
  bars_ago: number;
  message: string;
}

export interface ScannerStrategyMeta {
  key: string;
  label: string;
  description: string;
  default_style: string;
  eod_compatible: boolean;
}

export interface ScreenerUniverseResponse {
  exchange: Exchange;
  segment: Segment;
  interval: string;
  total_available?: number;
  count: number;
  symbols: string[];
}

export interface FnoLotSizeResponse {
  symbol: string;
  segment: Segment;
  lot_size: number;
  next_lot_size: number | null;
  far_lot_size: number | null;
  effective_month: string | null;
  monthly_lots: Record<string, number>;
  source: string;
}

export interface LotSizesSyncResponse {
  status: string;
  source: string;
  symbols_synced: number;
  effective_month: string | null;
  sample: Record<string, number>;
}

export interface BhavcopySyncResponse {
  status: string;
  start_date: string;
  end_date: string;
  dates_attempted: number;
  dates_skipped_checkpoint: number;
  dates_holiday_or_404: number;
  dates_failed: number;
  rows_written_cm: number;
  rows_written_fo: number;
}

export interface ScreenerSignalRow {
  id?: number;
  symbol: string;
  segment: Segment;
  strategy_key?: string;
  style_profile: StyleProfile | string;
  direction: Direction;
  bar_state: "CONFIRMED" | "PROVISIONAL" | string;
  is_confirmed_entry?: boolean;
  status: string; // SIGNAL_FIRED | PULLBACK_READY | WATCHING | REJECTED | PROVISIONAL_WAIT
  rejection_reason?: string | null;
  tf_score: number;
  routing_bucket?: "FNO_AND_CASH" | "CASH_ONLY" | "EXCLUDED" | string;
  adx_14: number | null;
  adx_regime?: string;
  plus_di?: number | null;
  minus_di?: number | null;
  rsi_5: number | null;
  atr_value: number | null;
  obv_status: string;
  price_action_tag: string;
  entry_price: number | null;
  stop_loss: number | null;
  lot1_target: number | null;
  bar_close_time_utc: string;
  detected_at_utc?: string;
  data_mode?: "NATIVE_TF" | "EOD_FALLBACK" | string;
  lot_size?: number | null;
  next_lot_size?: number | null;
  lot_effective_month?: string | null;
  lot_size_source?: string | null;
  corporate_action_warning?: CorporateActionWarning | null;
  options_regime_alert?: OptionsRegimeAlertPayload | null;
}

export interface ScreenerScanResponse {
  count: number;
  strategy_key?: string;
  persisted_count?: number;
  signals: ScreenerSignalRow[];
}

export interface ChartCandlePoint {
  time: number;
  open: number;
  high: number;
  low: number;
  close: number;
  volume: number | null;
  is_closed: boolean;
  ema20: number | null;
  ema50: number | null;
  bb_upper: number | null;
  bb_lower: number | null;
  rsi5: number | null;
  obv: number | null;
  adx14: number | null;
}

export interface ChartSeriesResponse {
  symbol: string;
  exchange?: Exchange;
  segment?: Segment;
  interval: ChartInterval;
  obv_state: "CLOSED" | "PENDING_CLOSE" | "EMPTY" | string;
  candles: ChartCandlePoint[];
}

export interface RiskSnapshot {
  strategy_key: string;
  style_profile: string;
  total_capital: number;
  risk_mode: string;
  logged_losses_count: number;
  system_accuracy_pct: number;
  current_loss_streak: number;
  circuit_state: CircuitState;
  current_obs_pct: number;
  current_oas: number;
  current_r_value: number;
  size_multiplier: number;
}

export interface RiskTierRow {
  accuracy_pct: number;
  indifferent_max: number;
  alert_at: number;
  react_at: number;
  quit_at: number;
  table_obs_pct: number;
  oas: number;
}

export interface RiskAuditLogEntry {
  id: number;
  event_time_utc: string;
  prev_state: string;
  new_state: string;
  trigger_reason: string;
  capa_note: string | null;
  operator_confirmed: boolean;
}

export interface RiskStateResponse {
  state: RiskSnapshot;
  matrix_13_tiers: RiskTierRow[];
  audit_log: RiskAuditLogEntry[];
}

export interface CapaUnlockPayload {
  strategy_key: string;
  style_profile: string;
  capa_note: string;
  operator_confirmed: boolean;
  empirical_accuracy_pct: number;
}

export interface PositionSizePreviewResponse {
  approved: boolean;
  rejection_reason: string | null;
  total_qty: number;
  lot1_qty: number;
  lot2_qty: number;
  lots_count: number;
  split_mode: "TWO_LOT_SPLIT" | "SINGLE_LOT_FALLBACK" | "REJECTED" | string;
  warning: string | null;
  planned_r_rupees: number;
  effective_r_rupees: number;
  notional_value: number;
}

export interface StagePaperOrderPayload {
  symbol: string;
  segment: Segment;
  strategy_key: string;
  style_profile: StyleProfile;
  direction: Direction;
  order_type: OrderType;
  trigger_price: number;
  initial_sl: number;
  lot1_target?: number | null;
  lot_size: number;
  tick_size: number;
  total_capital: number;
  capa_notes?: string | null;
}

export interface PaperTradeUpdateResponse {
  trade_id: number;
  symbol: string;
  status: string;
  fill_badge: string;
  entry_price: number | null;
  net_pnl: number | null;
  realized_r: number | null;
  behavior_penalty: number;
  warning: string | null;
}

export interface PaperTradeRow {
  id: number;
  symbol: string;
  segment: Segment;
  strategy_key: string;
  style_profile: string;
  direction: Direction;
  order_type: OrderType;
  entry_time_utc: string | null;
  entry_price: number | null;
  initial_sl: number;
  current_sl: number | null;
  planned_r_rupees: number;
  total_qty: number;
  lot1_qty: number;
  lot2_qty: number;
  lot1_exit_price: number | null;
  lot2_exit_price: number | null;
  gross_pnl: number | null;
  total_charges: number | null;
  net_pnl: number | null;
  realized_r: number | null;
  behavior_penalty: number;
  capa_notes: string | null;
  status: string;
}

export interface PaperTradesListResponse {
  fill_badge: string;
  trades: PaperTradeRow[];
}

export interface CsvImportRow {
  symbol: string;
  side: string;
  quantity: number;
  price: number;
  trade_date: string;
  charges: number;
  pnl: number | null;
}

export interface CsvImportResponse {
  imported_count: number;
  rows: CsvImportRow[];
}

export interface TwelveMetricAudit {
  total_trades: number;
  win_rate_pct: number;
  avg_gain: number;
  avg_loss: number;
  gain_to_loss_ratio: number | null;
  max_gain: number;
  max_loss: number;
  profit_factor: number | null;
  mean_trade_pnl: number;
  median_trade_pnl: number;
  mean_trade_r: number;
  median_trade_r: number;
  sample_std_dev: number | null;
  skewness: number | null;
  coeff_of_variation: number | null;
  cv_status: string;
  expense_ratio_gross_pct: number | null;
  expense_ratio_net_pct: number | null;
  gross_profit_total: number;
  total_charges: number;
  net_profit: number;
}

export interface SimulatedBacktestTrade {
  trade_id: number;
  symbol: string;
  segment: Segment;
  direction: Direction;
  signal_time_utc: string;
  entry_time_utc: string;
  exit_time_utc: string;
  entry_price: number;
  initial_sl: number;
  lot1_target: number;
  total_qty: number;
  lot1_qty: number;
  lot2_qty: number;
  lot1_exit_price: number | null;
  lot2_exit_price: number;
  exit_reason: string;
  breakeven_trailed: boolean;
  gross_pnl: number;
  total_charges: number;
  slippage_rupees: number;
  net_pnl: number;
  planned_r_rupees: number;
  realized_r: number;
}

export interface MonteCarloResult {
  n_runs: number;
  mode: "bootstrap" | "permutation" | string;
  sizing_mode: string;
  random_seed: number;
  initial_capital: number;
  horizon_trades: number;
  terminal_p5: number;
  terminal_p25: number;
  terminal_p50: number;
  terminal_p75: number;
  terminal_p95: number;
  equity_band_p5: number[];
  equity_band_p50: number[];
  equity_band_p95: number[];
  max_drawdown_p95_pct: number;
  max_drawdown_p99_pct: number;
  sim_p_alert_streak: number;
  sim_p_react_streak: number;
  sim_p_quit_streak: number;
  methodology_note: string;
}

export interface BacktestRunPayload {
  symbol: string;
  exchange: Exchange;
  segment: Segment;
  strategy_key: string;
  style_profile: StyleProfile;
  initial_capital: number;
  tick_size: number;
  lot_size: number;
  directions: Direction[];
  random_seed: number;
  mc_runs: number;
  mc_mode: "bootstrap" | "permutation";
  cost_overrides?: {
    stt_sell_pct?: number | null;
    stt_buy_pct?: number | null;
    brokerage_flat?: number | null;
    slippage_mode?: "ticks" | "rupees" | "percent" | null;
    slippage_value?: number | null;
    include_dp_charges?: boolean | null;
  } | null;
}

export interface BacktestReportResponse {
  overview: {
    symbol: string;
    segment: Segment;
    style_profile: string;
    initial_capital: number;
    final_equity: number;
    net_profit: number;
    net_profit_pct: number;
    max_drawdown_pct: number;
    total_trades: number;
    win_rate_pct: number;
    profit_factor: number | null;
    skewness: number | null;
    coeff_of_variation: number | null;
    cv_status: string;
    expense_ratio_gross_pct: number | null;
    equity_curve: number[];
  };
  performance_summary: Record<string, TwelveMetricAudit>;
  list_of_trades: SimulatedBacktestTrade[];
  properties: Record<string, unknown>;
  monte_carlo: MonteCarloResult;
  warnings: string[];
  data_hash: string;
  engine_version: string;
  cost_schedule_version: string;
  random_seed: number;
}

export interface BacktestRunHistoryItem {
  id: number;
  created_at_utc: string;
  strategy_key: string;
  style_profile: string;
  universe_name: string;
  start_date: string;
  end_date: string;
  data_hash: string;
  engine_version: string;
  cost_schedule_version: string;
  random_seed: number;
  summary_metrics: Record<string, TwelveMetricAudit> | null;
  monte_carlo: MonteCarloResult | null;
}

export interface LiveTickItem {
  symbol: string;
  exchange: Exchange;
  segment: Segment;
  ts_in_millis: number;
  ltp: number;
}

export interface LiveTickBatchMessage {
  type: "tick_batch";
  server_time_utc: string;
  is_feed_stale: boolean;
  ticks_count: number;
  ticks: LiveTickItem[];
  closed_boundaries_count: number;
}
