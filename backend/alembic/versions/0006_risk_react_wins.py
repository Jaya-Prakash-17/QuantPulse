"""Add persistent react_consecutive_wins column to risk_state (P1-3).

Revision ID: 0006_risk_react_wins
Revises: 0005_corp_actions_upgrade
Create Date: 2026-12-24
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision: str = "0006_risk_react_wins"
down_revision: str | None = "0005_corp_actions_upgrade"
branch_labels: tuple[str, ...] | None = None
depends_on: str | None = None


def upgrade() -> None:
    """Add react_consecutive_wins to risk_state."""
    with op.batch_alter_table("risk_state") as batch_op:
        batch_op.add_column(
            sa.Column(
                "react_consecutive_wins",
                sa.Integer(),
                nullable=False,
                server_default=sa.text("0"),
            )
        )


def downgrade() -> None:
    """Remove react_consecutive_wins from risk_state."""
    with op.batch_alter_table("risk_state") as batch_op:
        batch_op.drop_column("react_consecutive_wins")
