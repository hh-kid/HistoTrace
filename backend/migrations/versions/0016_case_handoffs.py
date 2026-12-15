"""Store versioned case handoff snapshots."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0016_case_handoffs"
down_revision = "0015_case_reviews"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "case_handoffs",
        sa.Column("case_id", sa.Uuid(), sa.ForeignKey("cases.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("version", sa.Integer(), primary_key=True),
        sa.Column("created_by", sa.Uuid(), sa.ForeignKey("accounts.id"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.clock_timestamp(), nullable=False),
        sa.Column("snapshot", JSONB(), nullable=False),
        sa.CheckConstraint("version > 0", name="ck_case_handoffs_version"),
    )


def downgrade() -> None:
    op.drop_table("case_handoffs")
