"""User-scoped transcript labels."""

from alembic import op

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
    CREATE TABLE tags (
        id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        owner_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        name varchar(32) NOT NULL,
        color varchar(16) NOT NULL DEFAULT '#64748b',
        created_at timestamptz NOT NULL DEFAULT now(),
        updated_at timestamptz NOT NULL DEFAULT now(),
        CONSTRAINT uq_tags_owner_name UNIQUE (owner_id,name)
    )""")
    op.execute("""
    CREATE TABLE transcript_tags (
        transcript_id uuid NOT NULL REFERENCES transcripts(id) ON DELETE CASCADE,
        tag_id uuid NOT NULL REFERENCES tags(id) ON DELETE CASCADE,
        PRIMARY KEY (transcript_id,tag_id)
    )""")
    op.create_index("idx_transcript_tags_tag", "transcript_tags", ["tag_id"])


def downgrade() -> None:
    op.drop_table("transcript_tags")
    op.drop_table("tags")
