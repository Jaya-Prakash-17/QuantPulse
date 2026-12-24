"""SQLAlchemy ORM models for all 8 SQLite operational tables (§2.3).

ARCH-003: All tables require PRAGMA foreign_keys = ON.
Single Responsibility: Table schema definitions only — no business logic.
"""

from __future__ import annotations

from datetime import UTC, date, datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

_UTC_NOW_SQL = text("(strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))")


class Base(DeclarativeBase):
    """SQLAlchemy declarative base for all QuantPulse tables."""


# ---------------------------------------------------------------------------
# 1. watchlists
# ---------------------------------------------------------------------------
class Watchlist(Base):
    __tablename__ = "watchlists"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False, unique=True)
    segment: Mapped[str] = mapped_column(String(20), nullable=False)  # CASH | FNO
    symbols_json: Mapped[str] = mapped_column(
        Text, nullable=False, default="[]", server_default=text("'[]'")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
        server_default=_UTC_NOW_SQL,
    )


# ---------------------------------------------------------------------------
# 2. instruments — refreshed daily from Groww CSV (DATA-003)
# ---------------------------------------------------------------------------
class Instrument(Base):
    __tablename__ = "instruments"

    groww_symbol: Mapped[str] = mapped_column(String(50), primary_key=True)
    exchange: Mapped[str] = mapped_column(String(10), nullable=False)       # NSE | BSE
    segment: Mapped[str] = mapped_column(String(20), nullable=False)        # CASH | FNO
    trading_symbol: Mapped[str] = mapped_column(String(50), nullable=False)
    exchange_token: Mapped[str] = mapped_column(String(30), nullable=False)
    lot_size: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default=text("1")
    )
    tick_size: Mapped[float] = mapped_column(
        Float, nullable=False, default=0.05, server_default=text("0.05")
    )
    expiry_date: Mapped[str | None] = mapped_column(String(20), nullable=True)
    strike_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    option_type: Mapped[str | None] = mapped_column(String(5), nullable=True)  # CE | PE
    refreshed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
        server_default=_UTC_NOW_SQL,
    )


# ---------------------------------------------------------------------------
# 3. strategy_configs
# ---------------------------------------------------------------------------
class StrategyConfig(Base):
    __tablename__ = "strategy_configs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    strategy_key: Mapped[str] = mapped_column(String(50), nullable=False)
    style_profile: Mapped[str] = mapped_column(String(30), nullable=False)
    params_json: Mapped[str] = mapped_column(
        Text, nullable=False, default="{}", server_default=text("'{}'")
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("1")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
        server_default=_UTC_NOW_SQL,
    )

    __table_args__ = (
        UniqueConstraint("strategy_key", "style_profile", name="uq_strategy_style"),
    )


# ---------------------------------------------------------------------------
# 4. screener_signals — supports both LONG and SHORT
# ---------------------------------------------------------------------------
class ScreenerSignal(Base):
    __tablename__ = "screener_signals"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    detected_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    bar_close_time_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    symbol: Mapped[str] = mapped_column(String(50), nullable=False)
    segment: Mapped[str] = mapped_column(String(20), nullable=False)
    strategy_key: Mapped[str] = mapped_column(String(50), nullable=False)
    style_profile: Mapped[str] = mapped_column(String(30), nullable=False)
    direction: Mapped[str] = mapped_column(String(10), nullable=False)  # LONG | SHORT
    bar_state: Mapped[str] = mapped_column(String(15), nullable=False)  # CONFIRMED | PROVISIONAL
    tf_score: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    adx_14: Mapped[float | None] = mapped_column(Float, nullable=True)
    plus_di: Mapped[float | None] = mapped_column(Float, nullable=True)
    minus_di: Mapped[float | None] = mapped_column(Float, nullable=True)
    rsi_5: Mapped[float | None] = mapped_column(Float, nullable=True)
    atr_value: Mapped[float | None] = mapped_column(Float, nullable=True)
    obv_status: Mapped[str | None] = mapped_column(String(30), nullable=True)
    price_action_tag: Mapped[str | None] = mapped_column(String(50), nullable=True)
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default="PENDING", server_default=text("'PENDING'")
    )
    entry_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    stop_loss: Mapped[float | None] = mapped_column(Float, nullable=True)
    lot1_target: Mapped[float | None] = mapped_column(Float, nullable=True)
    suggested_qty: Mapped[int | None] = mapped_column(Integer, nullable=True)
    risk_rupees: Mapped[float | None] = mapped_column(Float, nullable=True)


# ---------------------------------------------------------------------------
# 5. paper_trades — full Long/Short lifecycle
# ---------------------------------------------------------------------------
class PaperTrade(Base):
    __tablename__ = "paper_trades"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    signal_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("screener_signals.id", ondelete="SET NULL"), nullable=True
    )
    symbol: Mapped[str] = mapped_column(String(50), nullable=False)
    segment: Mapped[str] = mapped_column(String(20), nullable=False)
    strategy_key: Mapped[str] = mapped_column(String(50), nullable=False)
    style_profile: Mapped[str] = mapped_column(String(30), nullable=False)
    direction: Mapped[str] = mapped_column(String(10), nullable=False)  # LONG | SHORT
    order_type: Mapped[str] = mapped_column(String(20), nullable=False)  # BUY_STOP | SELL_STOP
    entry_time_utc: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    entry_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    initial_sl: Mapped[float | None] = mapped_column(Float, nullable=True)
    current_sl: Mapped[float | None] = mapped_column(Float, nullable=True)
    planned_r_rupees: Mapped[float | None] = mapped_column(Float, nullable=True)
    total_qty: Mapped[int | None] = mapped_column(Integer, nullable=True)
    lot1_qty: Mapped[int | None] = mapped_column(Integer, nullable=True)
    lot2_qty: Mapped[int | None] = mapped_column(Integer, nullable=True)
    lot1_status: Mapped[str | None] = mapped_column(String(20), nullable=True)
    lot1_exit_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    lot1_exit_time_utc: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    lot2_status: Mapped[str | None] = mapped_column(String(20), nullable=True)
    lot2_exit_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    lot2_exit_time_utc: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    gross_pnl: Mapped[float | None] = mapped_column(Float, nullable=True)
    total_charges: Mapped[float | None] = mapped_column(Float, nullable=True)
    net_pnl: Mapped[float | None] = mapped_column(Float, nullable=True)
    realized_r: Mapped[float | None] = mapped_column(Float, nullable=True)
    behavior_penalty: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    five_param_snapshot_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    entry_chart_png: Mapped[str | None] = mapped_column(String(255), nullable=True)
    exit_chart_png: Mapped[str | None] = mapped_column(String(255), nullable=True)
    capa_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default="PENDING", server_default=text("'PENDING'")
    )


# ---------------------------------------------------------------------------
# 6. risk_state — persistent per (strategy_key, style_profile)
# ---------------------------------------------------------------------------
class RiskState(Base):
    __tablename__ = "risk_state"

    strategy_key: Mapped[str] = mapped_column(String(50), primary_key=True)
    style_profile: Mapped[str] = mapped_column(String(30), primary_key=True)
    total_capital: Mapped[float] = mapped_column(
        Float, nullable=False, default=0.0, server_default=text("0.0")
    )
    risk_mode: Mapped[str] = mapped_column(
        String(30), nullable=False, default="CONSERVATIVE", server_default=text("'CONSERVATIVE'")
    )
    logged_losses_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    system_accuracy_pct: Mapped[float] = mapped_column(
        Float, nullable=False, default=21.0, server_default=text("21.0")
    )
    current_loss_streak: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    react_consecutive_wins: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    circuit_state: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default="INDIFFERENT",
        server_default=text("'INDIFFERENT'"),
    )  # INDIFFERENT | ALERT | REACT | QUIT
    current_obs_pct: Mapped[float] = mapped_column(
        Float, nullable=False, default=0.19, server_default=text("0.19")
    )
    current_oas: Mapped[int] = mapped_column(
        Integer, nullable=False, default=520, server_default=text("520")
    )
    current_r_value: Mapped[float] = mapped_column(
        Float, nullable=False, default=0.0, server_default=text("0.0")
    )
    size_multiplier: Mapped[float] = mapped_column(
        Float, nullable=False, default=1.0, server_default=text("1.0")
    )
    updated_at_utc: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
        server_default=_UTC_NOW_SQL,
    )


# ---------------------------------------------------------------------------
# 7. risk_audit_log — immutable state transition log
# ---------------------------------------------------------------------------
class RiskAuditLog(Base):
    __tablename__ = "risk_audit_log"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    strategy_key: Mapped[str] = mapped_column(String(50), nullable=False)
    style_profile: Mapped[str] = mapped_column(String(30), nullable=False)
    event_time_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    prev_state: Mapped[str] = mapped_column(String(20), nullable=False)
    new_state: Mapped[str] = mapped_column(String(20), nullable=False)
    trigger_reason: Mapped[str] = mapped_column(Text, nullable=False)
    capa_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    operator_confirmed: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("0")
    )


# ---------------------------------------------------------------------------
# 8. backtest_runs — reproducibility metadata (BT-002)
# ---------------------------------------------------------------------------
class BacktestRun(Base):
    __tablename__ = "backtest_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    created_at_utc: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
        server_default=_UTC_NOW_SQL,
    )
    strategy_key: Mapped[str] = mapped_column(String(50), nullable=False)
    style_profile: Mapped[str] = mapped_column(String(30), nullable=False)
    universe_name: Mapped[str] = mapped_column(String(100), nullable=False)
    start_date: Mapped[str] = mapped_column(String(10), nullable=False)  # YYYY-MM-DD
    end_date: Mapped[str] = mapped_column(String(10), nullable=False)
    data_hash: Mapped[str] = mapped_column(String(64), nullable=False)  # SHA-256
    engine_version: Mapped[str] = mapped_column(String(20), nullable=False)
    cost_schedule_version: Mapped[str] = mapped_column(String(20), nullable=False)
    random_seed: Mapped[int] = mapped_column(BigInteger, nullable=False)
    properties_json: Mapped[str] = mapped_column(
        Text, nullable=False, default="{}", server_default=text("'{}'")
    )
    summary_metrics_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    monte_carlo_json: Mapped[str | None] = mapped_column(Text, nullable=True)


# ---------------------------------------------------------------------------
# 9. corporate_actions — split/bonus ledger (PK: symbol, ex_date)
# ---------------------------------------------------------------------------
class CorporateAction(Base):
    __tablename__ = "corporate_actions"

    symbol: Mapped[str] = mapped_column(String(50), primary_key=True)
    ex_date: Mapped[date] = mapped_column(Date(), primary_key=True)
    action_type: Mapped[str] = mapped_column(
        String(30), nullable=False
    )  # SPLIT | BONUS | SPLIT_BONUS | DEMERGER | SPECIAL_DIVIDEND | RIGHTS | MANUAL_OVERRIDE
    ratio_label: Mapped[str | None] = mapped_column(String(60), nullable=True)
    factor: Mapped[float] = mapped_column(Float, nullable=False)
    adj_factor: Mapped[float | None] = mapped_column(Float, nullable=True)
    source: Mapped[str] = mapped_column(String(40), nullable=False)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    detected_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
        server_default=_UTC_NOW_SQL,
    )
    applied_to_db: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("0")
    )


# ---------------------------------------------------------------------------
# 10. backfill_checkpoints — resumable worker state
# ---------------------------------------------------------------------------
class BackfillCheckpoint(Base):
    __tablename__ = "backfill_checkpoints"

    symbol: Mapped[str] = mapped_column(String(50), primary_key=True)
    segment: Mapped[str] = mapped_column(String(20), primary_key=True, default="FNO")
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default="PENDING", server_default=text("'PENDING'")
    )
    last_interval: Mapped[str | None] = mapped_column(String(10), nullable=True)
    provider_used: Mapped[str | None] = mapped_column(String(30), nullable=True)
    bars_1d: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    bars_1h: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    updated_at_utc: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
        server_default=_UTC_NOW_SQL,
    )


# ---------------------------------------------------------------------------
# 11. sync_events — self-healing & daily sync audit stream
# ---------------------------------------------------------------------------
class SyncEvent(Base):
    __tablename__ = "sync_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    event_time_utc: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
        server_default=_UTC_NOW_SQL,
    )
    symbol: Mapped[str] = mapped_column(String(50), nullable=False)
    event_type: Mapped[str] = mapped_column(
        String(40), nullable=False
    )  # AUTO_HEALED_SPLIT | SPLIT_SUSPECT | DAILY_SYNC | SYNC_ERROR
    details_json: Mapped[str] = mapped_column(
        Text, nullable=False, default="{}", server_default=text("'{}'")
    )
    acknowledged: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("0")
    )


# ---------------------------------------------------------------------------
# 12. symbol_health — per-symbol screening eligibility & sync health
# ---------------------------------------------------------------------------
class SymbolHealth(Base):
    __tablename__ = "symbol_health"

    symbol: Mapped[str] = mapped_column(String(50), primary_key=True)
    status: Mapped[str] = mapped_column(
        String(30), nullable=False, default="HEALTHY", server_default=text("'HEALTHY'")
    )  # HEALTHY | SPLIT_SUSPECT | HEALED | SYNC_ERROR
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    provider_source: Mapped[str | None] = mapped_column(String(30), nullable=True)
    last_bar_date: Mapped[str | None] = mapped_column(String(10), nullable=True)
    last_synced_at_utc: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
        server_default=_UTC_NOW_SQL,
    )
    flagged_at_utc: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


# ---------------------------------------------------------------------------
# 13. fno_lot_sizes — official NSE F&O market lots (fo_mktlots.csv)
# ---------------------------------------------------------------------------
class FnoLotSize(Base):
    __tablename__ = "fno_lot_sizes"

    symbol: Mapped[str] = mapped_column(String(50), primary_key=True)
    underlying: Mapped[str] = mapped_column(String(120), nullable=False)
    lot_size: Mapped[int] = mapped_column(Integer, nullable=False)
    next_lot_size: Mapped[int | None] = mapped_column(Integer, nullable=True)
    far_lot_size: Mapped[int | None] = mapped_column(Integer, nullable=True)
    effective_month: Mapped[str | None] = mapped_column(String(20), nullable=True)
    monthly_lots_json: Mapped[str] = mapped_column(
        Text, nullable=False, default="{}", server_default=text("'{}'")
    )
    source: Mapped[str] = mapped_column(
        String(40), nullable=False, default="NSE_FO_MKTLOTS_CSV"
    )
    updated_at_utc: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
        server_default=_UTC_NOW_SQL,
    )


# ---------------------------------------------------------------------------
# 14. nse_margin_rates — official NSE Clearing SPAN+ELM & VaR+ELM margins
# ---------------------------------------------------------------------------
class NseMarginRate(Base):
    __tablename__ = "nse_margin_rates"

    symbol: Mapped[str] = mapped_column(String(50), primary_key=True)
    segment_scope: Mapped[str] = mapped_column(
        String(20), nullable=False, default="CASH_ONLY"
    )  # FNO_AND_CASH | FNO_ONLY | CASH_ONLY
    var_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    elm_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    cash_upfront_pct: Mapped[float] = mapped_column(Float, nullable=False, default=20.0)
    span_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    fno_elm_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    fno_margin_pct: Mapped[float] = mapped_column(Float, nullable=False, default=20.0)
    daily_volatility: Mapped[float | None] = mapped_column(Float, nullable=True)
    trade_date: Mapped[str | None] = mapped_column(String(12), nullable=True)
    source: Mapped[str] = mapped_column(
        String(50), nullable=False, default="NSE_CLEARING_FOVOLT_CVAR1"
    )
    updated_at_utc: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
        server_default=_UTC_NOW_SQL,
    )
