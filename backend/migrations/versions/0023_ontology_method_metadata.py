"""Persist the algorithm and standard versions used by each ontology release."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB


revision = "0023_ontology_method_metadata"
down_revision = "0022_graph_issue_context"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "case_ontology_releases",
        sa.Column("method_metadata", JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
    )


def downgrade() -> None:
    op.drop_column("case_ontology_releases", "method_metadata")
