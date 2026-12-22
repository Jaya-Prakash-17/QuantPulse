"""Corporate actions, backfill checkpoints, sync events & symbol health tables.

Revision ID: 0002_corporate_actions_and_sync
Revises: 0001_initial_schema
Create Date: 2026-12-22
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision: str = "0002_corporate_actions_and_sync"
down_revision: str | None = "0001_initial_schema"
branch_labels: tuple[str, ...] | None = None
depends_on: str | None = None

_UTC_NOW_SQL = sa.text("(strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))")


def upgrade() -> None:
    """Create corporate_actions, backfill_checkpoints, sync_events & symbol_health tables."""
    op.create_table(
        "corporate_actions",
        sa.Column("symbol", sa.String(length=50), nullable=False),
        sa.Column("ex_date", sa.Date(), nullable=False),
        sa.Column("action_type", sa.String(length=30), nullable=False),
        sa.Column("factor", sa.Float(), nullable=False),
        sa.Column("source", sa.String(length=40), nullable=False),
        sa.Column(
            "detected_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=_UTC_NOW_SQL,
        ),
        sa.Column(
            "applied_to_db",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("0"),
        ),
        sa.PrimaryKeyConstraint("symbol", "ex_date"),
    )

    op.create_table(
        "backfill_checkpoints",
        sa.Column("symbol", sa.String(length=50), nullable=False),
        sa.Column("segment", sa.String(length=20), nullable=False, server_default=sa.text("'FNO'")),
        sa.Column(
            "status",
            sa.String(length=20),
            nullable=False,
            server_default=sa.text("'PENDING'"),
        ),
        sa.Column("last_interval", sa.String(length=10), nullable=True),
        sa.Column("provider_used", sa.String(length=30), nullable=True),
        sa.Column("bars_1d", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("bars_1h", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column(
            "updated_at_utc",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=_UTC_NOW_SQL,
        ),
        sa.PrimaryKeyConstraint("symbol", "segment"),
    )

    op.create_table(
        "sync_events",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column(
            "event_time_utc",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=_UTC_NOW_SQL,
        ),
        sa.Column("symbol", sa.String(length=50), nullable=False),
        sa.Column("event_type", sa.String(length=40), nullable=False),
        sa.Column(
            "details_json",
            sa.Text(),
            nullable=False,
            server_default=sa.text("'{}'"),
        ),
        sa.Column(
            "acknowledged",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("0"),
        ),
        sa.PrimaryKeyConstraint("id"),
    )

    op.create_table(
        "symbol_health",
        sa.Column("symbol", sa.String(length=50), nullable=False),
        sa.Column(
            "status",
            sa.String(length=30),
            nullable=False,
            server_default=sa.text("'HEALTHY'"),
        ),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("provider_source", sa.String(length=30), nullable=True),
        sa.Column("last_bar_date", sa.String(length=10), nullable=True),
        sa.Column(
            "last_synced_at_utc",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=_UTC_NOW_SQL,
        ),
        sa.Column("flagged_at_utc", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("symbol"),
    )


def downgrade() -> None:
    """Drop tables added in 0002."""
    op.drop_table("symbol_health")
    op.drop_table("sync_events")
    op.drop_table("backfill_checkpoints")
    op.drop_table("corporate_actions")
