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
  adx_14: number | null;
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
  options_regime_alert?: OptionsRegimeAlertPayload | null;
}

export interface ScreenerScanResponse {
  count: number;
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

export interface RiskStateResponse {
  state: RiskSnapshot;
  matrix_13_tiers: Array<Record<string, unknown>>;
  audit_log: Array<{
    id: number;
    event_time_utc: string;
    prev_state: string;
    new_state: string;
    trigger_reason: string;
    capa_note: string | null;
    operator_confirmed: boolean;
  }>;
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
