"""Default live decoder for new captures; preserve operator overrides."""

from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        INSERT INTO system_settings (key, value)
        VALUES ('streaming_strategy', '"fixed_window"'::jsonb)
        ON CONFLICT (key) DO NOTHING
    """)


def downgrade() -> None:
    # Settings are data: a pre-existing value cannot be distinguished from a seed.
    pass
