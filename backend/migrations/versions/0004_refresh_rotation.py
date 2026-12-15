"""Add rotating refresh tokens to account sessions."""

import sqlalchemy as sa
from alembic import op

revision = "0004_refresh_rotation"
down_revision = "0003_account_sessions"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "account_sessions",
        sa.Column("id", sa.Uuid(), server_default=sa.func.gen_random_uuid(), nullable=False),
    )
    op.drop_constraint("account_sessions_pkey", "account_sessions", type_="primary")
    op.create_primary_key("account_sessions_pkey", "account_sessions", ["id"])
    op.create_unique_constraint("uq_account_sessions_token_digest", "account_sessions", ["token_digest"])
    op.add_column("account_sessions", sa.Column("absolute_expires_at", sa.DateTime(timezone=True)))
    op.add_column("account_sessions", sa.Column("revoked_at", sa.DateTime(timezone=True)))
    op.add_column("account_sessions", sa.Column("revocation_reason", sa.String(20)))

    op.create_table(
        "account_refresh_tokens",
        sa.Column("token_digest", sa.String(64), primary_key=True),
        sa.Column("session_id", sa.Uuid(), sa.ForeignKey("account_sessions.id", ondelete="CASCADE"), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True)),
    )
    op.create_index("ix_account_refresh_tokens_session_id", "account_refresh_tokens", ["session_id"])
    op.create_index(
        "uq_account_refresh_tokens_active_session", "account_refresh_tokens", ["session_id"],
        unique=True, postgresql_where=sa.text("used_at IS NULL"),
    )


def downgrade() -> None:
    op.drop_table("account_refresh_tokens")
    # The previous schema cannot enforce revocations or renew upgraded sessions.
    op.execute("DELETE FROM account_sessions WHERE absolute_expires_at IS NOT NULL OR revoked_at IS NOT NULL")
    op.drop_column("account_sessions", "revocation_reason")
    op.drop_column("account_sessions", "revoked_at")
    op.drop_column("account_sessions", "absolute_expires_at")
    op.drop_constraint("account_sessions_pkey", "account_sessions", type_="primary")
    op.drop_constraint("uq_account_sessions_token_digest", "account_sessions", type_="unique")
    op.create_primary_key("account_sessions_pkey", "account_sessions", ["token_digest"])
    op.drop_column("account_sessions", "id")
