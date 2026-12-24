"""Extend corporate_actions with ratio_label, adj_factor, and notes columns.

Revision ID: 0005_corp_actions_upgrade
Revises: 0004_nse_margin_rates
Create Date: 2026-12-24
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision: str = "0005_corp_actions_upgrade"
down_revision: str | None = "0004_nse_margin_rates"
branch_labels: tuple[str, ...] | None = None
depends_on: str | None = None


def upgrade() -> None:
    """Add ratio_label, adj_factor, and notes to corporate_actions."""
    with op.batch_alter_table("corporate_actions") as batch_op:
        batch_op.add_column(sa.Column("ratio_label", sa.String(length=60), nullable=True))
        batch_op.add_column(sa.Column("adj_factor", sa.Float(), nullable=True))
        batch_op.add_column(sa.Column("notes", sa.Text(), nullable=True))


def downgrade() -> None:
    """Remove extended columns from corporate_actions."""
    with op.batch_alter_table("corporate_actions") as batch_op:
        batch_op.drop_column("notes")
        batch_op.drop_column("adj_factor")
        batch_op.drop_column("ratio_label")
