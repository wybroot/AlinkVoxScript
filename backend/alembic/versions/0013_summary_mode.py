"""Keep the output mode with the queued prompt."""

import sqlalchemy as sa

from alembic import op

revision = "0013"
down_revision = "0012"


def upgrade() -> None:
    op.add_column(
        "summaries",
        sa.Column("output_mode", sa.String(16), server_default="md", nullable=False),
    )


def downgrade() -> None:
    op.drop_column("summaries", "output_mode")
