"""add review columns

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-21 07:53:00.488695
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "closeouts", sa.Column("final", postgresql.JSONB(astext_type=sa.Text()), nullable=True)
    )
    op.add_column("closeouts", sa.Column("approved_by", sa.String(length=100), nullable=True))
    op.add_column("closeouts", sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("closeouts", "approved_at")
    op.drop_column("closeouts", "approved_by")
    op.drop_column("closeouts", "final")
