"""Store reviewed versions of the case ontology mapping."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB


revision = "0021_case_ontology_releases"
down_revision = "0020_optional_public_visit_date"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "case_ontology_releases",
        sa.Column("revision", sa.Integer(), primary_key=True, autoincrement=False),
        sa.Column("mapping_version", sa.String(80), unique=True, nullable=False),
        sa.Column("aliases", JSONB(), nullable=False),
        sa.Column("summary", sa.String(1000), nullable=False),
        sa.Column("published_by", sa.Uuid(), sa.ForeignKey("accounts.id", ondelete="SET NULL")),
        sa.Column("published_at", sa.DateTime(timezone=True), server_default=sa.func.clock_timestamp(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("case_ontology_releases")
