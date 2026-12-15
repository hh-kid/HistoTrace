"""Track doctor applications and the role issued to each login session."""

import sqlalchemy as sa
from alembic import op

revision = "0006_doctor_review"
down_revision = "0005_dpop"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("account_sessions", sa.Column("role_at_login", sa.String(16)))
    op.execute(
        "UPDATE account_sessions AS session SET role_at_login = account.role "
        "FROM accounts AS account WHERE session.account_id = account.id"
    )
    op.create_check_constraint(
        "ck_sessions_role_at_login", "account_sessions", "role_at_login IN ('patient', 'doctor', 'admin')",
    )
    op.create_table(
        "doctor_applications",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("account_id", sa.Uuid(), sa.ForeignKey("accounts.id", ondelete="CASCADE"), nullable=False),
        sa.Column("full_name", sa.String(80), nullable=False),
        sa.Column("hospital", sa.String(160), nullable=False),
        sa.Column("department", sa.String(80), nullable=False),
        sa.Column("license_number", sa.String(80), nullable=False),
        sa.Column("status", sa.String(16), server_default="pending", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("reviewed_at", sa.DateTime(timezone=True)),
        sa.Column("reviewed_by", sa.Uuid(), sa.ForeignKey("accounts.id")),
        sa.Column("review_note", sa.String(500)),
        sa.CheckConstraint(
            "(status = 'pending' AND reviewed_at IS NULL AND reviewed_by IS NULL AND review_note IS NULL) "
            "OR (status = 'approved' AND reviewed_at IS NOT NULL AND reviewed_by IS NOT NULL) "
            "OR (status = 'rejected' AND reviewed_at IS NOT NULL AND reviewed_by IS NOT NULL "
            "AND review_note IS NOT NULL AND length(trim(review_note)) > 0)",
            name="ck_doctor_applications_review",
        ),
    )
    op.create_index(
        "uq_doctor_applications_pending_account", "doctor_applications", ["account_id"],
        unique=True, postgresql_where=sa.text("status = 'pending'"),
    )
    op.create_index(
        "ix_doctor_applications_account_created", "doctor_applications", ["account_id", "created_at"],
    )
    op.create_index(
        "ix_doctor_applications_status_created", "doctor_applications", ["status", "created_at"],
    )


def downgrade() -> None:
    op.drop_table("doctor_applications")
    # The older authentication layer cannot reject sessions issued before a role change.
    op.execute(
        "DELETE FROM account_sessions AS session USING accounts AS account "
        "WHERE account.id = session.account_id AND account.role <> COALESCE(session.role_at_login, 'patient')"
    )
    op.drop_constraint("ck_sessions_role_at_login", "account_sessions", type_="check")
    op.drop_column("account_sessions", "role_at_login")
