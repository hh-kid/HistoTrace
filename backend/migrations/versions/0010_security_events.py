"""Record account security events for administrator review."""

import sqlalchemy as sa
from alembic import op

revision = "0010_security_events"
down_revision = "0009_session_metadata"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "security_events",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("occurred_at", sa.DateTime(timezone=True), server_default=sa.func.clock_timestamp(), nullable=False),
        sa.Column("event_type", sa.String(32), nullable=False),
        sa.Column("account_id", sa.Uuid()),
        sa.Column("session_id", sa.Uuid()),
        sa.Column("source_ip", sa.String(45)),
        sa.Column("limit_scope", sa.String(8)),
        sa.Column("dedup_key", sa.String(64)),
        sa.UniqueConstraint("dedup_key", name="uq_security_events_dedup_key"),
    )
    op.create_index("ix_security_events_time", "security_events", ["occurred_at", "id"])
    op.create_index("ix_security_events_account_time", "security_events", ["account_id", "occurred_at", "id"])
    op.create_index("ix_security_events_type_time", "security_events", ["event_type", "occurred_at", "id"])


def downgrade() -> None:
    op.drop_table("security_events")
