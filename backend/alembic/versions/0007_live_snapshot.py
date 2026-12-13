"""Keep live engine configuration immutable across configuration changes."""

import sqlalchemy as sa

from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "live_sessions",
        sa.Column("engine_snapshot_encrypted", sa.Text(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("live_sessions", "engine_snapshot_encrypted")
