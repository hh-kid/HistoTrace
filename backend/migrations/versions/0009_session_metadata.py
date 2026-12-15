"""Store client descriptions for session management."""

import sqlalchemy as sa
from alembic import op

revision = "0009_session_metadata"
down_revision = "0008_login_rate_limit"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("account_sessions", sa.Column("user_agent", sa.String(512)))


def downgrade() -> None:
    op.drop_column("account_sessions", "user_agent")
