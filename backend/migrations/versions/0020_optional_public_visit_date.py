"""Allow public source records without a reported visit date."""

from alembic import op
import sqlalchemy as sa

revision = "0020_optional_public_visit_date"
down_revision = "0019_case_agent_review_jobs"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.alter_column("cases", "visit_date", existing_type=sa.Date(), nullable=True)


def downgrade() -> None:
    op.alter_column("cases", "visit_date", existing_type=sa.Date(), nullable=False)
