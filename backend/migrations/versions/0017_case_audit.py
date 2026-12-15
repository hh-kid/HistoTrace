"""Add audit events for case document access and doctor grants."""

import sqlalchemy as sa
from alembic import op

revision = "0017_case_audit"
down_revision = "0016_case_handoffs"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "case_audit_events",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("occurred_at", sa.DateTime(timezone=True), server_default=sa.func.clock_timestamp(), nullable=False),
        sa.Column("event_type", sa.String(32), nullable=False),
        sa.Column("actor_id", sa.Uuid(), nullable=False),
        sa.Column("actor_role", sa.String(16), nullable=False),
        sa.Column("case_id", sa.Uuid(), nullable=False),
        sa.Column("document_id", sa.Uuid()),
        sa.Column("version", sa.Integer()),
        sa.Column("doctor_id", sa.Uuid()),
        sa.CheckConstraint("actor_role IN ('patient', 'doctor')", name="ck_case_audit_role"),
        sa.CheckConstraint(
            "(event_type IN ('document_preview_requested', 'document_download_requested', "
            "'document_text_read', 'document_rows_read') "
            "AND document_id IS NOT NULL AND version IS NOT NULL AND version > 0 AND doctor_id IS NULL) OR "
            "(event_type IN ('doctor_access_granted', 'doctor_access_revoked') "
            "AND document_id IS NULL AND version IS NULL AND doctor_id IS NOT NULL AND actor_role = 'patient')",
            name="ck_case_audit_target",
        ),
    )
    op.create_index("ix_case_audit_time", "case_audit_events", ["occurred_at", "id"])
    op.create_index("ix_case_audit_case_time", "case_audit_events", ["case_id", "occurred_at", "id"])
    op.create_index("ix_case_audit_actor_time", "case_audit_events", ["actor_id", "occurred_at", "id"])


def downgrade() -> None:
    op.drop_table("case_audit_events")
