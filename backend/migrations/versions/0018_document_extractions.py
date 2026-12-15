"""Store extraction results by immutable document version."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0018_document_extractions"
down_revision = "0017_case_audit"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "document_extractions",
        sa.Column(
            "version_id", sa.Uuid(),
            sa.ForeignKey("case_document_versions.id", ondelete="CASCADE"), primary_key=True,
        ),
        sa.Column("result", JSONB(), nullable=False),
        sa.Column("analyzed_at", sa.DateTime(timezone=True), server_default=sa.func.clock_timestamp(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("document_extractions")
