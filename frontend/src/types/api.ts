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
export type RiskCapitalMode = "CONSERVATIVE" | "DEDICATED_RISK";

export type NavScreenId =
  | "screener"
  | "advisor"
  | "charts"
  | "backtest"
  | "risk_journal"
  | "datalake"
  | "strategies";

export type UniversePreset = "ACTIVE_FNO" | "ALL_FNO" | "NIFTY_50" | "NIFTY_100" | "CASH";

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
  nse_margin_rates_count?: number;
  nse_margin_trade_date?: string | null;
  last_synced_bar_date?: string | null;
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
  paper_simulation?: PaperSimulationSummary | null;
  paper_simulation_error?: string | null;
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
  preset?: UniversePreset | string | null;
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

export interface SyncStatusResponse {
  latest_checkpoint_cm: string | null;
  latest_checkpoint_fo: string | null;
  latest_checkpoint_options: string | null;
  options_snapshot_date: string | null;
  last_reconcile?: LastPaperReconcileSummary | null;
}

export interface BhavcopySyncResponse {
  status: string;
  source?: "NSE" | "GROWW";
  start_date: string;
  end_date: string;
  dates_attempted: number;
  dates_skipped_checkpoint: number;
  dates_holiday_or_404: number;
  dates_failed: number;
  rows_written_cm: number;
  rows_written_fo: number;
  rows_written_options?: number;
  unpublished_dates?: string[];
  latest_checkpoint_cm?: string | null;
  latest_checkpoint_fo?: string | null;
  latest_checkpoint_options?: string | null;
  options_snapshot_date?: string | null;
  paper_simulation?: PaperSimulationSummary | null;
  paper_simulation_error?: string | null;
}

export interface RankAuditItem {
  rank: string;
  label: string;
  passed: boolean;
  detail: string;
}

export interface ConfluenceMatchSummary {
  strategy_key: string;
  strategy_label: string;
  preset_name: string;
  audit_tier: "TIER_S" | "TIER_A" | "TIER_B" | "TIER_C" | "TIER_F" | string;
  style_profile: string;
  exec_tf: string;
  timeframe_stack: string;
  direction: Direction | string;
  suitability_verdict: "BUY_NOW" | "WAIT_BREAKOUT" | "WATCHLIST" | string;
  entry_price: number | null;
  stop_loss: number | null;
  tp1_price: number | null;
  rr_ratio: number | null;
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
  pattern_tier?: number | null;
  needs_confirm?: boolean;
  confirm_status?: "CONFIRMED" | "HIGH_BREAK_STOP" | "WAIT_CLOSE_CONFIRM" | "NONE" | string;
  confirm_level?: number | null;
  pattern_badge?: string;
  rsi_div_tag?: "BULL_DIV" | "BEAR_DIV" | "HID_BULL" | "HID_BEAR" | "NONE" | string;
  rsi_div_daily?: string;
  rsi_div_hourly?: string;
  rsi_div_weekly?: string;
  divergence_priority?: number;
  divergence_suggestion?: string;
  divergence_note?: string;
  regime_status?: string;
  sl_mode?: "atr" | "swing_low" | "daily_swing_low" | string;
  runner_trail_mode?: "atr_pivot" | "daily_swing_low" | string;
  entry_price: number | null;
  stop_loss: number | null;
  lot1_target: number | null;
  bar_close_time_utc: string;
  detected_at_utc?: string;
  trigger_date_ist?: string | null;
  trigger_time_ist?: string | null;
  next_session_date_ist?: string | null;
  entry_window_label?: string | null;
  data_mode?: "NATIVE_TF" | "EOD_FALLBACK" | string;
  lot_size?: number | null;
  next_lot_size?: number | null;
  lot_effective_month?: string | null;
  lot_size_source?: string | null;
  corporate_action_warning?: CorporateActionWarning | null;
  options_regime_alert?: OptionsRegimeAlertPayload | null;
  rank_audit?: RankAuditItem[];
  // V2.4 ALL-Strategies unified opportunity row fields
  strategy_label?: string;
  preset_name?: string;
  audit_tier?: "TIER_S" | "TIER_A" | "TIER_B" | "TIER_C" | "TIER_F" | string;
  suitability_verdict?: "BUY_NOW" | "WAIT_BREAKOUT" | "WATCHLIST" | string;
  sl_pct?: number | null;
  tp1_price?: number | null;
  tp2_price?: number | null;
  rr_ratio?: number | null;
  div_priority?: number;
  candle_pattern?: string;
  reason_summary?: string;
  multi_strategy_confluence_count?: number;
  confluence_matches?: ConfluenceMatchSummary[];
  opposing_strategy_matches?: ConfluenceMatchSummary[];
}

export interface NiftyRegimeStatus {
  status: "BULL" | "BEAR" | "NEUTRAL" | "UNAVAILABLE" | string;
  close: number | null;
  ema20?: number | null;
  ema50: number | null;
  ema200: number | null;
  expansion_bull?: boolean;
  expansion_bear?: boolean;
  as_of_date: string | null;
}

export interface ScreenerScanResponse {
  count: number;
  strategy_key?: string;
  mode?: string;
  active_strategies?: string[];
  persisted_count?: number;
  nifty_regime?: NiftyRegimeStatus;
  scan_duration_ms?: number;
  symbols_scanned?: number;
  workers_used?: number;
  signals: ScreenerSignalRow[];
}

export interface ChartCandlePoint {
  time: number;
  bar_close_time_utc?: string | null;
  trigger_date_ist?: string | null;
  trigger_time_ist?: string | null;
  open: number;
  high: number;
  low: number;
  close: number;
  volume: number | null;
  is_closed: boolean;
  ema20: number | null;
  ema50: number | null;
  ema200?: number | null;
  sma20?: number | null;
  bb_upper: number | null;
  bb_lower: number | null;
  rsi5: number | null;
  rsi_ma?: number | null;
  rsi14?: number | null;
  obv: number | null;
  adx14: number | null;
  plus_di?: number | null;
  minus_di?: number | null;
  atr_val?: number | null;
  stoch5?: number | null;
}

export interface ChartCandleMarker {
  time: number;
  bar_open_time_utc: string;
  direction: Direction;
  tag: string;
  tier: number;
  grade: string;
  needs_confirm: boolean;
  confirm_status: string;
  confirm_level: number | null;
  label: string;
}

export interface ChartRsiDivergenceEvent {
  div_type: "REG_BULL" | "REG_BEAR" | "HID_BULL" | "HID_BEAR" | string;
  badge_tag: "BULL_DIV" | "BEAR_DIV" | "HID_BULL" | "HID_BEAR" | string;
  tag?: string;
  rsi_period_used?: number;
  start_idx: number;
  end_idx: number;
  confirmed_idx: number;
  start_time: number;
  end_time: number;
  confirmed_time: number;
  start_rsi: number;
  end_rsi: number;
  start_price: number;
  end_price: number;
}

export interface ChartSeriesResponse {
  symbol: string;
  exchange?: Exchange;
  segment?: Segment;
  interval: ChartInterval;
  obv_state: "CLOSED" | "PENDING_CLOSE" | "EMPTY" | string;
  latest_bar_state?: "CONFIRMED" | "PROVISIONAL" | string;
  latest_trigger_date_ist?: string | null;
  latest_trigger_time_ist?: string | null;
  next_session_date_ist?: string | null;
  entry_window_label?: string | null;
  params?: Record<string, number | string>;
  as_of?: string | null;
  replay_active?: boolean;
  candles: ChartCandlePoint[];
  candle_markers?: ChartCandleMarker[];
  rsi_divergences?: ChartRsiDivergenceEvent[];
}

export type ChartLayoutPreset = "1" | "2V" | "3V" | "3L" | "4G";

export interface ChartSyncSettings {
  master: boolean;
  crosshair: boolean;
  dateRange: boolean;
  symbol: boolean;
  replay: boolean;
}

export interface ChartPaneConfig {
  id: string;
  symbol: string;
  interval: ChartInterval;
}

export interface ChartLayoutState {
  preset: ChartLayoutPreset;
  panes: ChartPaneConfig[];
  activePaneId: string;
  sync: ChartSyncSettings;
}

export type DrawingToolId =
  | "cursor"
  | "trendline"
  | "ray"
  | "hline"
  | "rect"
  | "fib"
  | "long_pos"
  | "short_pos"
  | "measure"
  | "text";

export interface ChartDrawingAnchor {
  time: number;
  price: number;
}

export interface ChartDrawingRecord {
  id: string;
  type: Exclude<DrawingToolId, "cursor">;
  anchors: ChartDrawingAnchor[];
  color: string;
  lineWidth?: 1 | 2 | 3;
  text?: string;
  targetPrice?: number;
  barCount?: number;
}

export interface IndicatorStyleOverride {
  color: string;
  lineWidth?: 1 | 2 | 3;
}

export type DivRsiSource = "active" | "rsi14";

export interface ChartFxConfig {
  ema20: boolean;
  ema50: boolean;
  ema200: boolean;
  sma20: boolean;
  bbMod: boolean;
  rsi: boolean;
  obv: boolean;
  adxDmi: boolean;
  atr?: boolean;
  stoch?: boolean;
  volume?: boolean;
  fib?: boolean;
  candlePatterns?: boolean;
  rsiDivergence?: boolean;
  emaFastPeriod: number;
  emaSlowPeriod: number;
  smaPeriod: number;
  bbPeriod: number;
  bbStd: number;
  rsiPeriod: number;
  rsiMaPeriod?: number;
  rsiUpperBand?: number;
  rsiLowerBand?: number;
  divRsiSource?: DivRsiSource;
  showRsiMa?: boolean;
  showRsiBands?: boolean;
  rsiShading?: boolean;
  showHiddenDivergences?: boolean;
  showPriceDivLines?: boolean;
  adxPeriod: number;
  atrPeriod?: number;
  indicatorStyles?: Record<string, IndicatorStyleOverride>;
}

export interface CatalogStrategyMode {
  id: string;
  label: string;
  summary: string;
  trend_tf: string;
  momentum_tf: string;
  exec_tf: string;
  v1_scope: string;
}

export interface StrategyAuditBenchmark {
  tier: "TIER_S" | "TIER_A" | "TIER_B" | "TIER_C" | "TIER_F" | string;
  tier_label: string;
  preset_name: string;
  best_style: string;
  best_params_summary: string;
  recommended_params: Record<string, unknown>;
  trades_count: number;
  record_wl: string;
  win_rate_pct: number;
  net_pf: number;
  mean_r: number;
  net_pnl_lakhs: number;
  max_dd_pct: number;
  runs_test_z: number;
  runs_verdict: string;
  profitable_years: string;
  ex_top1_pf: number;
  deployment_window: string;
  instrument_guidance: string;
  must_follow_rules: string[];
  is_warning: boolean;
  warning_banner: string | null;
}

export interface CatalogStrategyItem {
  id: string;
  key: string;
  name: string;
  description: string;
  default_style: string;
  eod_compatible: boolean;
  is_archived?: boolean;
  badge?: string | null;
  supported_modes: CatalogStrategyMode[];
  entry_rules: string[];
  stop_loss_rules: string[];
  target_rules: string[];
  required_indicators: string[];
  default_params: Record<string, number>;
  audit_benchmark_2020_2026?: StrategyAuditBenchmark | null;
}

export interface CatalogIndicatorItem {
  id: string;
  name: string;
  category: "Trend" | "Momentum" | "Volatility" | "Volume" | "Structure" | string;
  placement: "overlay" | "subpane" | string;
  default_params: Record<string, number>;
  broker_formula_note: string;
  implemented_fn: string;
  color: string;
  toggleable_on_chart: boolean;
  editable_param_keys: string[];
  python_signature: string;
}

export interface CatalogStrategiesResponse {
  count: number;
  strategies: CatalogStrategyItem[];
}

export interface CatalogIndicatorsResponse {
  count: number;
  indicators: CatalogIndicatorItem[];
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
  margin_required?: number;
  margin_pct?: number;
  cash_upfront_pct?: number;
  one_lot_margin?: number;
  one_lot_risk?: number;
  sl_risk_rupees?: number;
  margin_affordable?: boolean;
  margin_source?: string;
  lot_size?: number;
  lot_size_source?: string;
  next_lot_size?: number | null;
  risk_capital_mode?: RiskCapitalMode;
  fno_span_pct?: number;
  fno_elm_pct?: number;
  margin_trade_date?: string | null;
  circuit_state?: CircuitState;
  size_multiplier?: number;
  tier_accuracy_pct?: number;
  tier_oas?: number;
  tier_quit_at?: number;
  max_lots_cap?: number;
}

export interface NseMarginRateResponse {
  symbol: string;
  segment: Segment;
  active_margin_pct: number;
  fno_margin_pct: number;
  fno_span_pct: number;
  fno_elm_pct: number;
  cash_delivery_pct: number;
  cash_upfront_pct: number;
  daily_volatility: number | null;
  trade_date: string | null;
  source: string;
}

export interface NseMarginsSyncResponse {
  status: string;
  source: string;
  symbols_synced: number;
  fno_symbols_count: number;
  cash_symbols_count: number;
  fovolt_date: string | null;
  cvar1_date: string | null;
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
  risk_capital_mode?: RiskCapitalMode;
  runner_trail_mode?: "atr_pivot" | "daily_swing_low";
  sl_mode?: "atr" | "swing_low" | "daily_swing_low";
  rsi_div_daily?: string;
  rsi_div_hourly?: string;
  divergence_priority?: number;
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
  lot1_status?: string;
  lot1_exit_price: number | null;
  lot1_exit_time_utc?: string | null;
  lot2_exit_price: number | null;
  lot2_exit_time_utc?: string | null;
  gross_pnl: number | null;
  total_charges: number | null;
  net_pnl: number | null;
  realized_r: number | null;
  behavior_penalty: number;
  capa_notes: string | null;
  status: string;
  mtm_price?: number | null;
  mtm_bar_close_utc?: string | null;
  mtm_unrealized_pnl?: number | null;
  last_simulated_bar_utc?: string | null;
  staged_at_utc?: string | null;
  runner_trail_mode?: "atr_pivot" | "daily_swing_low" | string;
  sl_mode?: "atr" | "swing_low" | "daily_swing_low" | string;
  rsi_div_daily?: string;
  rsi_div_hourly?: string;
  divergence_priority?: number;
}

export interface PaperSimulationSummary {
  trades_checked: number;
  triggered_count: number;
  lot1_hit_count: number;
  closed_count: number;
  expired_count: number;
  updates: Array<Record<string, unknown>>;
  last_reconcile?: LastPaperReconcileSummary | null;
}

export interface LastPaperReconcileSummary {
  ran_at_utc: string;
  trigger: "startup" | "post_sync" | "manual" | string;
  checked: number;
  filled: number;
  lot1_booked: number;
  closed: number;
  expired: number;
  updated_trade_ids: number[];
  error: string | null;
}

export interface ManualPaperTradePayload {
  status_mode: "OPEN" | "CLOSED";
  symbol: string;
  segment: Segment;
  strategy_key: string;
  style_profile: StyleProfile | string;
  direction: Direction;
  entry_price: number;
  initial_sl: number;
  lot1_target?: number | null;
  total_qty?: number | null;
  lots?: number | null;
  lot_size?: number | null;
  tick_size?: number;
  entry_time_utc?: string | null;
  exit_price?: number | null;
  exit_time_utc?: string | null;
  is_gap_event?: boolean;
  update_risk_state?: boolean;
  runner_trail_mode?: "atr_pivot" | "daily_swing_low";
  sl_mode?: "atr" | "swing_low" | "daily_swing_low";
  capa_notes?: string | null;
  exchange?: Exchange;
}

export interface DeletePaperTradesResponse {
  status: string;
  deleted_ids: number[];
}

export interface PaperTradesListResponse {
  fill_badge: string;
  last_reconcile?: LastPaperReconcileSummary | null;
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
  lot1_status?: string;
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
  actual_risk_rupees?: number;
  trade_r?: number;
  lot1_exit_time_utc?: string | null;
  r2_trigger_tag?: string;
  r5_confluence_grade?: string;
  is_open_mtm?: boolean;
  rollover_count?: number;
  rollover_charges?: number;
  rollover_slippage?: number;
  candle_pattern?: string;
  rsi_div_tag?: string;
  rsi_div_daily?: string;
  rsi_div_hourly?: string;
  rsi_div_weekly?: string;
  divergence_priority?: number;
  divergence_suggestion?: string;
  divergence_note?: string;
  // V2.9 Options Buying fields (present when instrument_mode === "OPTIONS_BUY")
  contract_name?: string;
  expiry_date?: string;
  strike_price?: number;
  option_type?: "CE" | "PE" | string;
  option_lots?: number;
  lot_size?: number;
  entry_premium?: number;
  exit_premium?: number;
  entry_iv_pct?: number;
  entry_ivp?: number | null;
  entry_dte?: number;
  exit_pricing_source?: "BHAVCOPY_REAL" | "BS_DRIFT_FALLBACK" | string;
}

export type InstrumentMode = "UNDERLYING" | "OPTIONS_BUY";

export interface OptionsBacktestConfigPayload {
  strike_tier: "ITM_1" | "ATM" | "OTM_1";
  min_entry_dte: number;
  forced_exit_dte: number;
  option_slippage_pct: number;
  min_entry_oi: number;
  min_entry_volume_contracts: number;
  max_entry_ivp: number | null;
  max_capital_per_trade_pct: number;
  option_tp1_pct?: number | null;
  trail_runner_to_be_after_tp1?: boolean;
  enable_lot1_partial_exit?: boolean;
  trail_runner_option_to_be?: boolean;
  option_sl_pct?: number | null;
  max_hold_days?: number | null;
  sizing_mode?: "RISK_1R" | "CAPITAL_PCT";
}

export interface OptionsBacktestAudit {
  total_signals_replayed: number;
  trades_executed: number;
  real_bhavcopy_exit_count: number;
  real_bhavcopy_exit_pct: number;
  bs_drift_fallback_count: number;
  expiry_cutoff_count: number;
  tp1_hit_count?: number;
  option_sl_exit_count?: number;
  time_stop_exit_count?: number;
  skipped_no_data_count: number;
  skipped_illiquid_count: number;
  skipped_ivp_count: number;
  skipped_capital_count: number;
  split_adjusted_trades_count?: number;
  avg_entry_ivp: number | null;
  avg_entry_dte: number | null;
  avg_option_lots: number | null;
}

export interface SahilParamsPayload {
  adx_min: number;
  adx_max: number;
  di_dom_min: number;
  di_opp_max: number;
  momentum_oscillator: "RSI5" | "STOCH5" | "STOCH_RSI";
  rsi_period: number;
  rsi_oversold: number;
  rsi_overbought: number;
  reclaim_enabled: boolean;
  reclaim_lookback: number;
  reclaim_min_rsi: number;
  reclaim_max_rsi: number;
  atr_period: number;
  require_r5_candle: boolean;
  lot1_rr: number;
  sl_mode?: "atr" | "swing_low" | "daily_swing_low";
  swing_lookback?: number;
  sl_buffer_atr?: number;
  min_sl_pct?: number;
  max_sl_pct?: number;
  candle_tier_filter?: "OFF" | "TIER_1" | "TIER_1_2" | "ALL";
  candle_confirm_mode?: "high_break_stop" | "close_above_high";
  runner_trail_mode?: "atr_pivot" | "daily_swing_low";
  skip_last_15m_entries?: boolean;
  skip_midday_chop?: boolean;
  morning_only_entries?: boolean;
  use_ranked_patterns?: boolean;
  regime_gate_enabled?: boolean;
  regime_gate_mode?: "off" | "ema_50_200" | "ema_20_50_200";
  block_opposing_divergence?: boolean;
}

export interface BatchBacktestPayload {
  symbols?: string[] | null;
  exchange: Exchange;
  segment: Segment;
  strategy_key: string;
  style_profile: StyleProfile;
  initial_capital: number;
  start_date?: string | null;
  end_date?: string | null;
  directions: Direction[];
  cash_fallback_on_oversized?: boolean;
  sahil_params?: SahilParamsPayload | null;
  simulate_fno_rollover?: boolean;
  rollover_basis_pct?: number;
  rollover_flat_inr_per_lot?: number | null;
  skip_rollover_within_days?: number;
  immediate_breakeven_on_lot1?: boolean;
  risk_capital_mode?: RiskCapitalMode;
  instrument_mode?: InstrumentMode;
  options_config?: OptionsBacktestConfigPayload | null;
  cost_overrides?: {
    stt_sell_pct?: number | null;
    stt_buy_pct?: number | null;
    brokerage_flat?: number | null;
    slippage_mode?: "ticks" | "rupees" | "percent" | null;
    slippage_value?: number | null;
    include_dp_charges?: boolean | null;
  } | null;
}

export interface BatchBacktestRow {
  symbol: string;
  total_trades: number;
  signals_fired?: number;
  has_open_mtm?: boolean;
  win_rate_pct: number;
  profit_factor: number | null;
  net_profit: number;
  net_profit_pct: number;
  gross_pnl?: number;
  total_charges?: number;
  rollover_count?: number;
  max_drawdown_pct: number;
  expectancy_r: number;
  skewness: number | null;
  data_mode: string;
  data_start?: string;
  data_end?: string;
}

export interface BatchBacktestDiagnostics {
  signals_fired: number;
  pending_expired: number;
  blocked_by_capital_sizing: number;
  cash_fallback_used: number;
  gap_chase_rejected: number;
  open_mtm_count: number;
  regime_gate_blocked?: number;
  opposing_divergence_blocked?: number;
  sl_too_tight?: number;
  midday_chop_skipped?: number;
  afternoon_skipped?: number;
}

export interface BatchBacktestResponse {
  strategy_key: string;
  style_profile: string;
  symbols_tested: number;
  symbols_failed: number;
  total_trades: number;
  cost_schedule_applied?: string;
  instrument_mode?: InstrumentMode;
  options_audit?: OptionsBacktestAudit;
  diagnostics?: BatchBacktestDiagnostics;
  results: BatchBacktestRow[];
  all_trades?: SimulatedBacktestTrade[];
  open_mtm_trades?: SimulatedBacktestTrade[];
  errors: Array<{ symbol: string; error: string }>;
}

export interface BatchBacktestStartResponse {
  job_id: string;
  status: "running" | string;
  total: number;
  workers: number;
}

export interface BatchBacktestStatusResponse {
  job_id: string;
  status: "running" | "completed" | "cancelled" | "failed" | string;
  completed: number;
  total: number;
  elapsed_sec: number;
  eta_sec: number | null;
  signals_found: number;
  trades_found: number;
  error: string | null;
  result: BatchBacktestResponse | null;
}

export interface BacktestSavedPreset {
  id: string;
  name: string;
  strategyKey: string;
  styleProfile?: StyleProfile;
  directions: Direction[];
  riskCapitalMode: RiskCapitalMode;
  sahilParams: SahilParamsPayload;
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
  lot_size?: number | null;
  directions: Direction[];
  random_seed: number;
  mc_runs: number;
  mc_mode: "bootstrap" | "permutation";
  start_date?: string | null;
  end_date?: string | null;
  cash_fallback_on_oversized?: boolean;
  simulate_fno_rollover?: boolean;
  rollover_basis_pct?: number;
  rollover_flat_inr_per_lot?: number | null;
  skip_rollover_within_days?: number;
  immediate_breakeven_on_lot1?: boolean;
  risk_capital_mode?: RiskCapitalMode;
  instrument_mode?: InstrumentMode;
  options_config?: OptionsBacktestConfigPayload | null;
  cost_overrides?: {
    stt_sell_pct?: number | null;
    stt_buy_pct?: number | null;
    brokerage_flat?: number | null;
    slippage_mode?: "ticks" | "rupees" | "percent" | null;
    slippage_value?: number | null;
    include_dp_charges?: boolean | null;
  } | null;
  sahil_params?: SahilParamsPayload | null;
}

export interface BacktestDiagnostic {
  bars_evaluated: number;
  warmup_bars: number;
  first_available_date: string | null;
  clamped_start_date: string | null;
  requested_start_date: string | null;
  signals_fired: number;
  trades_executed: number;
  blocked_by_capital_sizing: number;
  cash_fallback_used_count: number;
  sizing_mode: string;
  eod_fallback_used?: boolean;
  regime_gate_blocked?: number;
  opposing_divergence_blocked?: number;
  sl_too_tight?: number;
  midday_chop_skipped?: number;
  afternoon_skipped?: number;
  blocked_counts: Record<string, number>;
  summary_note: string;
}

export interface BacktestReportResponse {
  overview: {
    symbol: string;
    segment: Segment;
    style_profile: string;
    exec_tf?: string;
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
    equity_curve: Array<number | { time?: string; equity: number; drawdown_pct?: number }>;
    data_mode?: string;
    sizing_mode?: string;
    instrument_mode?: InstrumentMode;
    options_audit?: OptionsBacktestAudit;
    open_position_mtm?: SimulatedBacktestTrade | null;
    diagnostic?: BacktestDiagnostic;
  };
  performance_summary: Record<string, TwelveMetricAudit>;
  list_of_trades: SimulatedBacktestTrade[];
  open_position_mtm?: SimulatedBacktestTrade | null;
  properties: Record<string, unknown>;
  monte_carlo: MonteCarloResult;
  warnings: string[];
  data_hash: string;
  engine_version: string;
  cost_schedule_version: string;
  random_seed: number;
  options_audit?: OptionsBacktestAudit;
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

export type DivergenceSuggestion =
  | "STRONG_CONFLUENCE_DUAL_TF"
  | "CONFLUENCE_SINGLE_TF"
  | "NEUTRAL"
  | "CAUTION_OPPOSING_SINGLE_TF"
  | "CAUTION_OPPOSING_DUAL_TF";

export interface UniversalDivergenceContext {
  primary_tag: string;
  htf_div: string;
  ltf_div: string;
  htf_label: string;
  ltf_label: string;
  is_opposing: boolean;
  divergence_priority: number;
  divergence_suggestion: DivergenceSuggestion;
  divergence_note: string;
}

export type AdvisorVerdict =
  | "ENTER_CONFIRMED"
  | "WAIT_FOR_CONFIRMATION"
  | "ADD_TO_WATCHLIST"
  | "IGNORE_AVOID";

export interface AdvisorRuleCheck {
  rule_id: string;
  rule_name: string;
  status: "PASS" | "WAIT" | "FAIL" | "INFO";
  observed_value: string;
  reason: string;
}

export interface AdvisorDirectionEvaluation {
  direction: Direction;
  verdict: AdvisorVerdict;
  verdict_label: string;
  verdict_summary: string;
  tf_score: number;
  action_plan: {
    entry_price: number | null;
    confirm_level: number | null;
    confirm_status: string;
    stop_loss: number | null;
    sl_pct: number | null;
    lot1_target: number | null;
    lot1_rr: number | null;
    lot2_trail_rule: string;
    risk_per_share: number | null;
    one_r_inr: number | null;
    recommended_qty: number;
    recommended_lots: number | null;
    position_notional_inr: number | null;
    sizing_note: string;
  };
  divergence: UniversalDivergenceContext;
  regime_status: string;
  rule_checks: AdvisorRuleCheck[];
  next_trigger_watch: string | null;
}

export type OptionPriceSource = "LIVE_GROWW" | "EOD_BHAVCOPY" | "ESTIMATED_HV_BS" | "NONE";
export type OptionLiquidityGrade = "LIQUID" | "MODERATE" | "ILLIQUID" | "UNKNOWN";
export type RecommendedVehicle = "OPTION_ATM" | "OPTION_1OTM" | "CASH_EQUITY" | "SKIP";
export type ExpiryPreference = "auto" | "current_month" | "next_month";

export interface CashComparisonCard {
  shares: number;
  capital_required_inr: number;
  entry_price: number;
  stop_loss: number;
  target_1: number;
  risk_per_share: number;
  net_1r_risk_inr: number;
  est_charges_inr: number;
}

export interface OptionCandidateCard {
  role: "ATM" | "1OTM";
  contract_name: string;
  expiry_date: string;
  dte_days: number;
  strike_price: number;
  option_type: "CE" | "PE";
  lot_size: number;
  option_lots: number;
  total_qty: number;
  entry_premium: number;
  total_outlay_inr: number;
  hard_zero_risk_inr: number;
  spot_mapped_sl_price: number;
  spot_mapped_sl_loss_inr: number;
  tp1_100pct_price: number;
  tp1_spot_mapped_price: number;
  est_charges_inr: number;
  iv_pct: number;
  delta: number;
  gamma: number;
  theta_per_day: number;
  oi: number | null;
  volume: number | null;
  oi_lots: number | null;
  volume_lots: number | null;
  bid_ask_spread_pct: number | null;
  liquidity_grade: OptionLiquidityGrade;
  liquidity_warning: string | null;
  sl_trigger_note: string;
}

export interface HistoricalIvContext {
  iv_percentile: number;
  iv_rank: number;
  iv_regime: "CHEAP" | "FAIR" | "EXPENSIVE";
  sample_days: number;
  iv_min_pct: number;
  iv_max_pct: number;
  iv_median_pct: number;
}

export interface TradeSuggesterPayload {
  symbol: string;
  direction: Direction | string;
  option_type: "CE" | "PE";
  price_source: OptionPriceSource;
  snapshot_date: string | null;
  expiry_date: string | null;
  dte_days: number | null;
  rollover_dte_days: number;
  expiry_preference: ExpiryPreference;
  option_lots: number;
  recommended_vehicle: RecommendedVehicle;
  recommendation_reason: string;
  cash: CashComparisonCard | null;
  atm_option: OptionCandidateCard | null;
  otm_option: OptionCandidateCard | null;
  historical_iv_context?: HistoricalIvContext | null;
  stt_sell_pct_used?: number;
}

export interface OptionsSnapshotSyncResponse {
  status: string;
  source_trade_date: string | null;
  exists: boolean;
  snapshot_date: string | null;
  row_count: number;
  symbols_count: number;
  file_size_kb: number;
}

export interface OptionsHistoryCoverageResponse {
  symbols_count: number;
  total_rows: number;
  total_size_mb: number;
  min_date: string | null;
  max_date: string | null;
  latest_snapshot: {
    exists: boolean;
    snapshot_date: string | null;
    row_count: number;
    symbols_count: number;
    file_size_kb: number;
  };
}

export interface OptionsHistorySyncResponse {
  status: string;
  start_date: string;
  end_date: string;
  dates_attempted: number;
  dates_skipped_checkpoint: number;
  dates_holiday_or_404: number;
  dates_failed: number;
  rows_appended: number;
  coverage: OptionsHistoryCoverageResponse;
}

export interface SetupEvaluatePayload {
  symbol: string;
  exchange?: Exchange;
  segment: Segment;
  strategy_key: string;
  style_profile: StyleProfile;
  direction: "BOTH" | Direction;
  capital: number;
  risk_capital_mode: RiskCapitalMode;
  option_lots?: number;
  expiry_preference?: ExpiryPreference;
  rollover_dte_days?: number;
}

export interface AdvisorStrategyRow {
  strategy_key: string;
  strategy_label: string;
  audit_tier: "TIER_S" | "TIER_A" | "TIER_B" | "TIER_C" | "TIER_F" | string;
  preset_name: string;
  style_profile: string;
  exec_tf: string;
  timeframe_stack: string;
  recommended_direction: "LONG" | "SHORT" | "NONE";
  verdict: AdvisorVerdict;
  verdict_label: string;
  entry_price: number | null;
  stop_loss: number | null;
  lot1_target: number | null;
  rr_ratio: number | null;
  sl_pct: number | null;
  one_r_inr: number | null;
  position_qty: number;
  reason_summary: string;
  is_warning: boolean;
  evaluations: AdvisorDirectionEvaluation[];
}

export interface AdvisorConsensusSummary {
  majority_direction: "LONG" | "SHORT" | "CONFLICTED" | "NEUTRAL";
  long_votes: number;
  short_votes: number;
  neutral_avoid_count: number;
  total_strategies: number;
  long_score: number;
  short_score: number;
  tier_s_conflict: boolean;
  lead_strategy_key: string;
  lead_strategy_label: string;
}

export interface SetupEvaluateResponse {
  symbol: string;
  segment: Segment;
  strategy_key: string;
  strategy_label: string;
  style_profile: string;
  evaluated_at_bar_close_iso: string;
  last_close_price: number | null;
  lot_size: number;
  data_mode: string;
  recommended_direction: "LONG" | "SHORT" | "NONE";
  evaluations: AdvisorDirectionEvaluation[];
  trade_suggester?: TradeSuggesterPayload | null;
  mode?: string;
  consensus?: AdvisorConsensusSummary;
  all_strategy_results?: AdvisorStrategyRow[];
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
