"""Initial schema for all 8 QuantPulse operational SQLite tables (§2.3).

Revision ID: 0001_initial_schema
Revises:
Create Date: 2026-11-27
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision: str = "0001_initial_schema"
down_revision: str | None = None
branch_labels: tuple[str, ...] | None = None
depends_on: str | None = None

_UTC_NOW_SQL = sa.text("(strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))")


def upgrade() -> None:
    """Create the 8 core operational SQLite tables."""
    op.create_table(
        "watchlists",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("segment", sa.String(length=20), nullable=False),
        sa.Column(
            "symbols_json",
            sa.Text(),
            nullable=False,
            server_default=sa.text("'[]'"),
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=_UTC_NOW_SQL,
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("name"),
    )

    op.create_table(
        "instruments",
        sa.Column("groww_symbol", sa.String(length=50), nullable=False),
        sa.Column("exchange", sa.String(length=10), nullable=False),
        sa.Column("segment", sa.String(length=20), nullable=False),
        sa.Column("trading_symbol", sa.String(length=50), nullable=False),
        sa.Column("exchange_token", sa.String(length=30), nullable=False),
        sa.Column(
            "lot_size", sa.Integer(), nullable=False, server_default=sa.text("1")
        ),
        sa.Column(
            "tick_size", sa.Float(), nullable=False, server_default=sa.text("0.05")
        ),
        sa.Column("expiry_date", sa.String(length=20), nullable=True),
        sa.Column("strike_price", sa.Float(), nullable=True),
        sa.Column("option_type", sa.String(length=5), nullable=True),
        sa.Column(
            "refreshed_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=_UTC_NOW_SQL,
        ),
        sa.PrimaryKeyConstraint("groww_symbol"),
    )

    op.create_table(
        "strategy_configs",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("strategy_key", sa.String(length=50), nullable=False),
        sa.Column("style_profile", sa.String(length=30), nullable=False),
        sa.Column(
            "params_json", sa.Text(), nullable=False, server_default=sa.text("'{}'")
        ),
        sa.Column(
            "is_active", sa.Boolean(), nullable=False, server_default=sa.text("1")
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=_UTC_NOW_SQL,
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("strategy_key", "style_profile", name="uq_strategy_style"),
    )

    op.create_table(
        "screener_signals",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("detected_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("bar_close_time_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("symbol", sa.String(length=50), nullable=False),
        sa.Column("segment", sa.String(length=20), nullable=False),
        sa.Column("strategy_key", sa.String(length=50), nullable=False),
        sa.Column("style_profile", sa.String(length=30), nullable=False),
        sa.Column("direction", sa.String(length=10), nullable=False),
        sa.Column("bar_state", sa.String(length=15), nullable=False),
        sa.Column(
            "tf_score", sa.Integer(), nullable=False, server_default=sa.text("0")
        ),
        sa.Column("adx_14", sa.Float(), nullable=True),
        sa.Column("plus_di", sa.Float(), nullable=True),
        sa.Column("minus_di", sa.Float(), nullable=True),
        sa.Column("rsi_5", sa.Float(), nullable=True),
        sa.Column("atr_value", sa.Float(), nullable=True),
        sa.Column("obv_status", sa.String(length=30), nullable=True),
        sa.Column("price_action_tag", sa.String(length=50), nullable=True),
        sa.Column(
            "status",
            sa.String(length=20),
            nullable=False,
            server_default=sa.text("'PENDING'"),
        ),
        sa.Column("entry_price", sa.Float(), nullable=True),
        sa.Column("stop_loss", sa.Float(), nullable=True),
        sa.Column("lot1_target", sa.Float(), nullable=True),
        sa.Column("suggested_qty", sa.Integer(), nullable=True),
        sa.Column("risk_rupees", sa.Float(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )

    op.create_table(
        "paper_trades",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("signal_id", sa.Integer(), nullable=True),
        sa.Column("symbol", sa.String(length=50), nullable=False),
        sa.Column("segment", sa.String(length=20), nullable=False),
        sa.Column("strategy_key", sa.String(length=50), nullable=False),
        sa.Column("style_profile", sa.String(length=30), nullable=False),
        sa.Column("direction", sa.String(length=10), nullable=False),
        sa.Column("order_type", sa.String(length=20), nullable=False),
        sa.Column("entry_time_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("entry_price", sa.Float(), nullable=True),
        sa.Column("initial_sl", sa.Float(), nullable=True),
        sa.Column("current_sl", sa.Float(), nullable=True),
        sa.Column("planned_r_rupees", sa.Float(), nullable=True),
        sa.Column("total_qty", sa.Integer(), nullable=True),
        sa.Column("lot1_qty", sa.Integer(), nullable=True),
        sa.Column("lot2_qty", sa.Integer(), nullable=True),
        sa.Column("lot1_status", sa.String(length=20), nullable=True),
        sa.Column("lot1_exit_price", sa.Float(), nullable=True),
        sa.Column("lot1_exit_time_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("lot2_status", sa.String(length=20), nullable=True),
        sa.Column("lot2_exit_price", sa.Float(), nullable=True),
        sa.Column("lot2_exit_time_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("gross_pnl", sa.Float(), nullable=True),
        sa.Column("total_charges", sa.Float(), nullable=True),
        sa.Column("net_pnl", sa.Float(), nullable=True),
        sa.Column("realized_r", sa.Float(), nullable=True),
        sa.Column(
            "behavior_penalty",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("0"),
        ),
        sa.Column("five_param_snapshot_json", sa.Text(), nullable=True),
        sa.Column("entry_chart_png", sa.String(length=255), nullable=True),
        sa.Column("exit_chart_png", sa.String(length=255), nullable=True),
        sa.Column("capa_notes", sa.Text(), nullable=True),
        sa.Column(
            "status",
            sa.String(length=20),
            nullable=False,
            server_default=sa.text("'PENDING'"),
        ),
        sa.ForeignKeyConstraint(
            ["signal_id"], ["screener_signals.id"], ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id"),
    )

    op.create_table(
        "risk_state",
        sa.Column("strategy_key", sa.String(length=50), nullable=False),
        sa.Column("style_profile", sa.String(length=30), nullable=False),
        sa.Column(
            "total_capital",
            sa.Float(),
            nullable=False,
            server_default=sa.text("0.0"),
        ),
        sa.Column(
            "risk_mode",
            sa.String(length=30),
            nullable=False,
            server_default=sa.text("'CONSERVATIVE'"),
        ),
        sa.Column(
            "logged_losses_count",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("0"),
        ),
        sa.Column(
            "system_accuracy_pct",
            sa.Float(),
            nullable=False,
            server_default=sa.text("21.0"),
        ),
        sa.Column(
            "current_loss_streak",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("0"),
        ),
        sa.Column(
            "circuit_state",
            sa.String(length=20),
            nullable=False,
            server_default=sa.text("'INDIFFERENT'"),
        ),
        sa.Column(
            "current_obs_pct",
            sa.Float(),
            nullable=False,
            server_default=sa.text("0.19"),
        ),
        sa.Column(
            "current_oas", sa.Integer(), nullable=False, server_default=sa.text("520")
        ),
        sa.Column(
            "current_r_value",
            sa.Float(),
            nullable=False,
            server_default=sa.text("0.0"),
        ),
        sa.Column(
            "size_multiplier",
            sa.Float(),
            nullable=False,
            server_default=sa.text("1.0"),
        ),
        sa.Column(
            "updated_at_utc",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=_UTC_NOW_SQL,
        ),
        sa.PrimaryKeyConstraint("strategy_key", "style_profile"),
    )

    op.create_table(
        "risk_audit_log",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("strategy_key", sa.String(length=50), nullable=False),
        sa.Column("style_profile", sa.String(length=30), nullable=False),
        sa.Column("event_time_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("prev_state", sa.String(length=20), nullable=False),
        sa.Column("new_state", sa.String(length=20), nullable=False),
        sa.Column("trigger_reason", sa.Text(), nullable=False),
        sa.Column("capa_note", sa.Text(), nullable=True),
        sa.Column(
            "operator_confirmed",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("0"),
        ),
        sa.PrimaryKeyConstraint("id"),
    )

    op.create_table(
        "backtest_runs",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column(
            "created_at_utc",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=_UTC_NOW_SQL,
        ),
        sa.Column("strategy_key", sa.String(length=50), nullable=False),
        sa.Column("style_profile", sa.String(length=30), nullable=False),
        sa.Column("universe_name", sa.String(length=100), nullable=False),
        sa.Column("start_date", sa.String(length=10), nullable=False),
        sa.Column("end_date", sa.String(length=10), nullable=False),
        sa.Column("data_hash", sa.String(length=64), nullable=False),
        sa.Column("engine_version", sa.String(length=20), nullable=False),
        sa.Column("cost_schedule_version", sa.String(length=20), nullable=False),
        sa.Column("random_seed", sa.BigInteger(), nullable=False),
        sa.Column(
            "properties_json",
            sa.Text(),
            nullable=False,
            server_default=sa.text("'{}'"),
        ),
        sa.Column("summary_metrics_json", sa.Text(), nullable=True),
        sa.Column("monte_carlo_json", sa.Text(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )


def downgrade() -> None:
    """Drop all 8 operational tables in reverse dependency order."""
    op.drop_table("backtest_runs")
    op.drop_table("risk_audit_log")
    op.drop_table("risk_state")
    op.drop_table("paper_trades")
    op.drop_table("screener_signals")
    op.drop_table("strategy_configs")
    op.drop_table("instruments")
    op.drop_table("watchlists")
