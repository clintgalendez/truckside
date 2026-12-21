"""add worker and ai result columns

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-21 07:49:54.213667
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "closeouts", sa.Column("attempts", sa.Integer(), server_default="0", nullable=False)
    )
    op.add_column(
        "closeouts",
        sa.Column(
            "next_attempt_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
    )
    op.add_column(
        "closeouts", sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column("closeouts", sa.Column("claim_token", sa.String(length=32), nullable=True))
    op.add_column("closeouts", sa.Column("last_error", sa.Text(), nullable=True))
    op.add_column("closeouts", sa.Column("transcript", sa.Text(), nullable=True))
    op.add_column(
        "closeouts", sa.Column("draft", postgresql.JSONB(astext_type=sa.Text()), nullable=True)
    )
    op.add_column(
        "closeouts",
        sa.Column(
            "warnings", postgresql.JSONB(astext_type=sa.Text()), server_default="[]", nullable=False
        ),
    )
    op.create_index(
        "ix_closeouts_status_next_attempt_at",
        "closeouts",
        ["status", "next_attempt_at"],
        unique=False,
    )
    op.add_column(
        "photos", sa.Column("finding", postgresql.JSONB(astext_type=sa.Text()), nullable=True)
    )


def downgrade() -> None:
    op.drop_column("photos", "finding")
    op.drop_index("ix_closeouts_status_next_attempt_at", table_name="closeouts")
    op.drop_column("closeouts", "warnings")
    op.drop_column("closeouts", "draft")
    op.drop_column("closeouts", "transcript")
    op.drop_column("closeouts", "last_error")
    op.drop_column("closeouts", "claim_token")
    op.drop_column("closeouts", "lease_expires_at")
    op.drop_column("closeouts", "next_attempt_at")
    op.drop_column("closeouts", "attempts")
