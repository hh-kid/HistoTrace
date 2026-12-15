"""Add case documents and immutable file versions."""

import sqlalchemy as sa
from alembic import op

revision = "0012_case_documents"
down_revision = "0011_cases"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "case_documents",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("case_id", sa.Uuid(), sa.ForeignKey("cases.id", ondelete="CASCADE"), nullable=False),
        sa.Column("document_type", sa.String(32), nullable=False),
        sa.Column("source_hospital", sa.String(160), nullable=False),
        sa.Column("examination_date", sa.Date()),
        sa.Column("sample_number", sa.String(80)),
        sa.Column("latest_version", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.clock_timestamp(), nullable=False),
    )
    op.create_index("ix_case_documents_case_created", "case_documents", ["case_id", "created_at", "id"])
    op.create_table(
        "case_document_versions",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("document_id", sa.Uuid(), sa.ForeignKey("case_documents.id", ondelete="CASCADE"), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("filename", sa.String(200), nullable=False),
        sa.Column("media_type", sa.String(100), nullable=False),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.clock_timestamp(), nullable=False),
        sa.UniqueConstraint("document_id", "version", name="uq_case_document_versions_number"),
        sa.CheckConstraint("version > 0 AND size_bytes > 0", name="ck_case_document_versions_positive"),
    )


def downgrade() -> None:
    op.drop_table("case_document_versions")
    op.drop_table("case_documents")
