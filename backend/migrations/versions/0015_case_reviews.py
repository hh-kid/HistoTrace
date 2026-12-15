"""Add case review milestones and immutable evidence references."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0015_case_reviews"
down_revision = "0014_case_issues"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "case_reviews",
        sa.Column("case_id", sa.Uuid(), sa.ForeignKey("cases.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("submitted_by", sa.Uuid(), sa.ForeignKey("accounts.id"), nullable=False),
        sa.Column("submitted_at", sa.DateTime(timezone=True), server_default=sa.func.clock_timestamp(), nullable=False),
        sa.Column("started_by", sa.Uuid(), sa.ForeignKey("accounts.id")),
        sa.Column("started_at", sa.DateTime(timezone=True)),
        sa.Column("completed_by", sa.Uuid(), sa.ForeignKey("accounts.id")),
        sa.Column("completed_at", sa.DateTime(timezone=True)),
        sa.Column("note", sa.String(2000)),
        sa.CheckConstraint("(started_at IS NULL) = (started_by IS NULL)", name="ck_case_reviews_start"),
        sa.CheckConstraint(
            "(completed_at IS NULL AND completed_by IS NULL AND note IS NULL) OR "
            "(started_at IS NOT NULL AND completed_at IS NOT NULL AND completed_by IS NOT NULL AND note IS NOT NULL)",
            name="ck_case_reviews_completion",
        ),
    )
    op.create_table(
        "case_review_evidence",
        sa.Column("case_id", sa.Uuid(), sa.ForeignKey("case_reviews.case_id", ondelete="CASCADE"), primary_key=True),
        sa.Column("position", sa.Integer(), primary_key=True),
        sa.Column("version_id", sa.Uuid(), sa.ForeignKey("case_document_versions.id"), nullable=False),
        sa.Column("locator", JSONB(), nullable=False),
    )
    op.create_index("ix_case_review_evidence_version", "case_review_evidence", ["version_id"])


def downgrade() -> None:
    op.drop_table("case_review_evidence")
    op.drop_table("case_reviews")
