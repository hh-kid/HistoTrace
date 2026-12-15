"""Store hashed, one-time password reset credentials."""

import sqlalchemy as sa
from alembic import op

revision = "0007_password_reset"
down_revision = "0006_doctor_review"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "password_resets",
        sa.Column("account_id", sa.Uuid(), sa.ForeignKey("accounts.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("token_digest", sa.String(64), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True)),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("window_started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("sends_in_window", sa.Integer(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("password_resets")
