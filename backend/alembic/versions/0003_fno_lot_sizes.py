"""Official NSE F&O market lot sizes table (`fno_lot_sizes`).

Revision ID: 0003_fno_lot_sizes
Revises: 0002_corporate_actions_and_sync
Create Date: 2026-12-22
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision: str = "0003_fno_lot_sizes"
down_revision: str | None = "0002_corporate_actions_and_sync"
branch_labels: tuple[str, ...] | None = None
depends_on: str | None = None

_UTC_NOW_SQL = sa.text("(strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))")


def upgrade() -> None:
    """Create fno_lot_sizes table."""
    op.create_table(
        "fno_lot_sizes",
        sa.Column("symbol", sa.String(length=50), nullable=False),
        sa.Column("underlying", sa.String(length=120), nullable=False),
        sa.Column("lot_size", sa.Integer(), nullable=False),
        sa.Column("next_lot_size", sa.Integer(), nullable=True),
        sa.Column("far_lot_size", sa.Integer(), nullable=True),
        sa.Column("effective_month", sa.String(length=20), nullable=True),
        sa.Column(
            "monthly_lots_json",
            sa.Text(),
            nullable=False,
            server_default=sa.text("'{}'"),
        ),
        sa.Column("source", sa.String(length=40), nullable=False),
        sa.Column(
            "updated_at_utc",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=_UTC_NOW_SQL,
        ),
        sa.PrimaryKeyConstraint("symbol"),
    )


def downgrade() -> None:
    """Drop fno_lot_sizes table."""
    op.drop_table("fno_lot_sizes")
