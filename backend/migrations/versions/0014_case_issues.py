"""Add case document requests and the exact submitted versions."""

import sqlalchemy as sa
from alembic import op

revision = "0014_case_issues"
down_revision = "0013_case_samples"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "case_issues",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("case_id", sa.Uuid(), sa.ForeignKey("cases.id", ondelete="CASCADE"), nullable=False),
        sa.Column("description", sa.String(1000), nullable=False),
        sa.Column("opened_by", sa.Uuid(), sa.ForeignKey("accounts.id"), nullable=False),
        sa.Column("opened_at", sa.DateTime(timezone=True), server_default=sa.func.clock_timestamp(), nullable=False),
        sa.Column("submission_count", sa.Integer(), nullable=False),
        sa.Column("closed_by", sa.Uuid(), sa.ForeignKey("accounts.id")),
        sa.Column("closed_at", sa.DateTime(timezone=True)),
        sa.Column("close_note", sa.String(1000)),
        sa.CheckConstraint(
            "submission_count >= 0 AND "
            "((closed_at IS NULL AND closed_by IS NULL AND close_note IS NULL) OR "
            "(closed_at IS NOT NULL AND closed_by IS NOT NULL AND submission_count > 0))",
            name="ck_case_issues_closure",
        ),
    )
    op.create_index("ix_case_issues_case_opened", "case_issues", ["case_id", "opened_at", "id"])
    op.create_table(
        "case_issue_submissions",
        sa.Column(
            "version_id", sa.Uuid(), sa.ForeignKey("case_document_versions.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("issue_id", sa.Uuid(), sa.ForeignKey("case_issues.id", ondelete="CASCADE"), nullable=False),
        sa.Column("submitted_by", sa.Uuid(), sa.ForeignKey("accounts.id"), nullable=False),
    )
    op.create_index("ix_case_issue_submissions_issue", "case_issue_submissions", ["issue_id"])


def downgrade() -> None:
    op.drop_table("case_issue_submissions")
    op.drop_table("case_issues")
