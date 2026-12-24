"""Official NSE Clearing SPAN+ELM & VaR+ELM margin rates table (`nse_margin_rates`).

Revision ID: 0004_nse_margin_rates
Revises: 0003_fno_lot_sizes
Create Date: 2026-12-22
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision: str = "0004_nse_margin_rates"
down_revision: str | None = "0003_fno_lot_sizes"
branch_labels: tuple[str, ...] | None = None
depends_on: str | None = None

_UTC_NOW_SQL = sa.text("(strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))")


def upgrade() -> None:
    """Create nse_margin_rates table."""
    op.create_table(
        "nse_margin_rates",
        sa.Column("symbol", sa.String(length=50), nullable=False),
        sa.Column("segment_scope", sa.String(length=20), nullable=False),
        sa.Column("var_pct", sa.Float(), nullable=True),
        sa.Column("elm_pct", sa.Float(), nullable=True),
        sa.Column("cash_upfront_pct", sa.Float(), nullable=False),
        sa.Column("span_pct", sa.Float(), nullable=True),
        sa.Column("fno_elm_pct", sa.Float(), nullable=True),
        sa.Column("fno_margin_pct", sa.Float(), nullable=False),
        sa.Column("daily_volatility", sa.Float(), nullable=True),
        sa.Column("trade_date", sa.String(length=12), nullable=True),
        sa.Column("source", sa.String(length=50), nullable=False),
        sa.Column(
            "updated_at_utc",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=_UTC_NOW_SQL,
        ),
        sa.PrimaryKeyConstraint("symbol"),
    )


def downgrade() -> None:
    """Drop nse_margin_rates table."""
    op.drop_table("nse_margin_rates")
