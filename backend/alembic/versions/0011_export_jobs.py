"""Export requester, rendering parameters and registered output."""

from alembic import op

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""ALTER TABLE jobs
        ADD COLUMN requested_by uuid REFERENCES users(id) ON DELETE SET NULL,
        ADD COLUMN export_config jsonb,
        ADD COLUMN output_id uuid REFERENCES files(id) ON DELETE SET NULL""")


def downgrade() -> None:
    for name in ("output_id", "export_config", "requested_by"):
        op.drop_column("jobs", name)
