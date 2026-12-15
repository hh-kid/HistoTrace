"""Share password-login attempt windows across API processes."""

import sqlalchemy as sa
from alembic import op

revision = "0008_login_rate_limit"
down_revision = "0007_password_reset"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "login_attempt_windows",
        sa.Column("key_digest", sa.String(64), primary_key=True),
        sa.Column("attempt_count", sa.Integer(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_login_attempt_windows_expires_at", "login_attempt_windows", ["expires_at"])


def downgrade() -> None:
    op.drop_table("login_attempt_windows")
