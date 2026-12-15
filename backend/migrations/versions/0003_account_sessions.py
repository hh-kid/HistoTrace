"""Create the account sessions table."""

import sqlalchemy as sa
from alembic import op

revision = "0003_account_sessions"
down_revision = "0002_email_verification"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "account_sessions",
        sa.Column("token_digest", sa.String(64), primary_key=True),
        sa.Column("account_id", sa.Uuid(), sa.ForeignKey("accounts.id", ondelete="CASCADE"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(
        "ix_account_sessions_account_expiry", "account_sessions", ["account_id", "expires_at"]
    )


def downgrade() -> None:
    op.drop_table("account_sessions")
