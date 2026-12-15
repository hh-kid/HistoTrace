"""Keep the original evidence selection for graph-driven supplement requests."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0022_graph_issue_context"
down_revision = "0021_case_ontology_releases"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("case_issues", sa.Column("graph_context", JSONB(none_as_null=True), nullable=True))


def downgrade() -> None:
    op.drop_column("case_issues", "graph_context")
