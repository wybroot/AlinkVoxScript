"""Transcript history and current-version lock."""

from alembic import op

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE transcript_versions (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            transcript_id uuid NOT NULL REFERENCES transcripts(id) ON DELETE CASCADE,
            version_no integer NOT NULL,
            snapshot jsonb NOT NULL,
            locked boolean NOT NULL DEFAULT false,
            created_by uuid REFERENCES users(id) ON DELETE SET NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT uq_transcript_version UNIQUE (transcript_id, version_no)
        )
    """)


def downgrade() -> None:
    op.drop_table("transcript_versions")
