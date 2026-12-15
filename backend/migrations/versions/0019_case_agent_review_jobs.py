"""Persist doctor-initiated Nexent review jobs."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0019_case_agent_review_jobs"
down_revision = "0018_document_extractions"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "case_agent_review_jobs",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("case_id", sa.Uuid(), sa.ForeignKey("cases.id", ondelete="CASCADE"), nullable=False),
        sa.Column("requested_by", sa.Uuid(), sa.ForeignKey("accounts.id"), nullable=False),
        sa.Column("grant_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("request_key", sa.Uuid(), nullable=False),
        sa.Column("evidence_sha256", sa.String(64), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.clock_timestamp(), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True)),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
        sa.Column("result", JSONB(none_as_null=True)),
        sa.Column("error_code", sa.String(90)),
        sa.UniqueConstraint("case_id", "requested_by", "grant_at", "request_key", name="uq_case_agent_review_request"),
        sa.CheckConstraint(
            "(status = 'queued' AND started_at IS NULL AND finished_at IS NULL AND result IS NULL AND error_code IS NULL) OR "
            "(status = 'running' AND started_at IS NOT NULL AND finished_at IS NULL AND result IS NULL AND error_code IS NULL) OR "
            "(status = 'completed' AND started_at IS NOT NULL AND finished_at IS NOT NULL AND result IS NOT NULL AND error_code IS NULL) OR "
            "(status = 'failed' AND started_at IS NOT NULL AND finished_at IS NOT NULL AND result IS NULL AND error_code IS NOT NULL)",
            name="ck_case_agent_review_state",
        ),
    )
    op.create_index("ix_case_agent_review_history", "case_agent_review_jobs",
                    ["case_id", "requested_by", "grant_at", "created_at", "id"])
    op.create_index("ix_case_agent_review_queue", "case_agent_review_jobs", ["created_at", "id"],
                    postgresql_where=sa.text("status = 'queued'"))
    op.create_index("uq_case_agent_review_active", "case_agent_review_jobs", ["case_id", "requested_by", "grant_at"],
                    unique=True, postgresql_where=sa.text("status IN ('queued', 'running')"))


def downgrade() -> None:
    op.drop_table("case_agent_review_jobs")
