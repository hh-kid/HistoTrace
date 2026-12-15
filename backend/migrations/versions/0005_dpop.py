"""Store sender binding and used request proofs."""

import sqlalchemy as sa
from alembic import op

revision = "0005_dpop"
down_revision = "0004_refresh_rotation"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("account_sessions", sa.Column("dpop_thumbprint", sa.String(43)))
    op.create_table(
        "dpop_proofs",
        sa.Column("proof_digest", sa.String(64), primary_key=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_dpop_proofs_expires_at", "dpop_proofs", ["expires_at"])


def downgrade() -> None:
    op.drop_table("dpop_proofs")
    op.execute("DELETE FROM account_sessions WHERE dpop_thumbprint IS NOT NULL")
    op.drop_column("account_sessions", "dpop_thumbprint")
