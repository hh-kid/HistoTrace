"""Add case samples and explicit evidence links to document versions."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0013_case_samples"
down_revision = "0012_case_documents"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "case_samples",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("case_id", sa.Uuid(), sa.ForeignKey("cases.id", ondelete="CASCADE"), nullable=False),
        sa.Column("source_hospital", sa.String(160), nullable=False),
        sa.Column("sample_number", sa.String(80), nullable=False),
        sa.Column("collection_date", sa.Date()),
        sa.UniqueConstraint(
            "case_id", "source_hospital", "sample_number", "collection_date", name="uq_case_samples_identity",
        ),
    )
    op.create_index(
        "uq_case_samples_without_date", "case_samples", ["case_id", "source_hospital", "sample_number"],
        unique=True, postgresql_where=sa.text("collection_date IS NULL"),
    )
    op.create_table(
        "sample_evidence_links",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("sample_id", sa.Uuid(), sa.ForeignKey("case_samples.id", ondelete="CASCADE"), nullable=False),
        sa.Column(
            "version_id", sa.Uuid(),
            sa.ForeignKey("case_document_versions.id", ondelete="CASCADE"), nullable=False,
        ),
        sa.Column("locator", JSONB(), nullable=False),
        sa.UniqueConstraint("sample_id", "version_id", "locator", name="uq_sample_evidence_location"),
    )
    op.create_index("ix_sample_evidence_links_version", "sample_evidence_links", ["version_id"])


def downgrade() -> None:
    op.drop_table("sample_evidence_links")
    op.drop_table("case_samples")
