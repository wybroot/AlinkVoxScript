"""storage_registry"""

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0002"
down_revision = "0001_users"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "audit_logs",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("actor_id", sa.UUID(), nullable=True),
        sa.Column("action", sa.String(length=64), nullable=False),
        sa.Column("target_type", sa.String(length=32), nullable=True),
        sa.Column("target_id", sa.Uuid(), nullable=True),
        sa.Column(
            "detail",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'"),
            nullable=False,
        ),
        sa.Column("ip", postgresql.INET(), nullable=True),
        sa.Column("user_agent", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["actor_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "idx_audit_actor", "audit_logs", ["actor_id", "created_at"], unique=False
    )
    op.create_index("idx_audit_time", "audit_logs", ["created_at"], unique=False)
    op.create_table(
        "folders",
        sa.Column("owner_id", sa.UUID(), nullable=False),
        sa.Column("parent_id", sa.Uuid(), nullable=True),
        sa.Column("name", sa.String(length=64), nullable=False),
        sa.Column("sort_order", sa.Integer(), server_default="0", nullable=False),
        sa.Column(
            "id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["owner_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["parent_id"], ["folders.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "idx_folders_owner_parent", "folders", ["owner_id", "parent_id"], unique=False
    )
    op.create_table(
        "system_settings",
        sa.Column("key", sa.String(length=64), nullable=False),
        sa.Column("value", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("updated_by", sa.UUID(), nullable=True),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["updated_by"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("key"),
    )
    op.create_table(
        "transcripts",
        sa.Column("owner_id", sa.UUID(), nullable=False),
        sa.Column("folder_id", sa.Uuid(), nullable=True),
        sa.Column("title", sa.String(length=255), nullable=False),
        sa.Column("source_type", sa.String(length=16), nullable=False),
        sa.Column(
            "status", sa.String(length=16), server_default="queued", nullable=False
        ),
        sa.Column(
            "language", sa.String(length=16), server_default="zh", nullable=False
        ),
        sa.Column(
            "diarize", sa.Boolean(), server_default=sa.text("false"), nullable=False
        ),
        sa.Column("engine_id", sa.Uuid(), nullable=True),
        sa.Column("audio_path", sa.Text(), nullable=True),
        sa.Column(
            "audio_saved", sa.Boolean(), server_default=sa.text("true"), nullable=False
        ),
        sa.Column("audio_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("duration_ms", sa.Integer(), server_default="0", nullable=False),
        sa.Column("char_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("current_version", sa.Integer(), server_default="1", nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "source_type IN ('upload','live')", name="ck_transcripts_source"
        ),
        sa.CheckConstraint(
            "status IN ('queued','processing','done','failed')",
            name="ck_transcripts_status",
        ),
        sa.ForeignKeyConstraint(["folder_id"], ["folders.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["owner_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "idx_transcripts_folder", "transcripts", ["folder_id"], unique=False
    )
    op.create_index(
        "idx_transcripts_owner", "transcripts", ["owner_id", "deleted_at"], unique=False
    )
    op.create_index(
        "idx_transcripts_title_trgm",
        "transcripts",
        ["title"],
        unique=False,
        postgresql_using="gin",
        postgresql_ops={"title": "gin_trgm_ops"},
    )
    op.create_table(
        "live_sessions",
        sa.Column("host_id", sa.UUID(), nullable=False),
        sa.Column("title", sa.String(length=255), nullable=False),
        sa.Column(
            "status", sa.String(length=16), server_default="idle", nullable=False
        ),
        sa.Column("engine_id", sa.Uuid(), nullable=True),
        sa.Column(
            "language", sa.String(length=16), server_default="zh", nullable=False
        ),
        sa.Column(
            "diarize", sa.Boolean(), server_default=sa.text("false"), nullable=False
        ),
        sa.Column(
            "save_audio", sa.Boolean(), server_default=sa.text("true"), nullable=False
        ),
        sa.Column("folder_id", sa.Uuid(), nullable=True),
        sa.Column("transcript_id", sa.Uuid(), nullable=True),
        sa.Column("capture_token_hash", sa.String(length=255), nullable=True),
        sa.Column("source_type", sa.String(length=16), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "source_type IN ('browser','agent','stream')", name="ck_live_source"
        ),
        sa.CheckConstraint(
            "status IN ('idle','live','ending','ended','failed')", name="ck_live_status"
        ),
        sa.ForeignKeyConstraint(["folder_id"], ["folders.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["host_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["transcript_id"], ["transcripts.id"], ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_table(
        "files",
        sa.Column("owner_id", sa.UUID(), nullable=False),
        sa.Column("kind", sa.String(length=24), nullable=False),
        sa.Column("transcript_id", sa.Uuid(), nullable=True),
        sa.Column("live_session_id", sa.Uuid(), nullable=True),
        sa.Column("storage", sa.String(length=8), nullable=False),
        sa.Column("object_key", sa.Text(), nullable=False),
        sa.Column("mime", sa.String(length=128), nullable=True),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("sha256", sa.CHAR(length=64), nullable=False),
        sa.Column("ref_count", sa.Integer(), server_default="1", nullable=False),
        sa.Column("duration_ms", sa.Integer(), nullable=True),
        sa.Column(
            "status", sa.String(length=16), server_default="pending", nullable=False
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "kind IN ('upload_original','playback_audio',"
            "'live_recording','export','attachment')",
            name="ck_files_kind",
        ),
        sa.CheckConstraint(
            "status IN ('pending','ready','deleted')", name="ck_files_status"
        ),
        sa.CheckConstraint("storage IN ('local','s3')", name="ck_files_storage"),
        sa.ForeignKeyConstraint(
            ["live_session_id"], ["live_sessions.id"], ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(["owner_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["transcript_id"], ["transcripts.id"], ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("storage", "object_key", name="uq_files_object"),
    )
    op.create_index(
        "idx_files_expiry",
        "files",
        ["expires_at"],
        unique=False,
        postgresql_where=sa.text("status = 'ready'"),
    )
    op.create_index("idx_files_owner_kind", "files", ["owner_id", "kind"], unique=False)
    op.create_index("idx_files_sha", "files", ["owner_id", "sha256"], unique=False)
    op.create_index("idx_files_transcript", "files", ["transcript_id"], unique=False)
    op.create_table(
        "file_references",
        sa.Column("file_id", sa.Uuid(), nullable=False),
        sa.Column("owner_id", sa.UUID(), nullable=False),
        sa.Column("transcript_id", sa.Uuid(), nullable=True),
        sa.Column("live_session_id", sa.Uuid(), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("released_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False
        ),
        sa.ForeignKeyConstraint(["file_id"], ["files.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["live_session_id"], ["live_sessions.id"], ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(["owner_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["transcript_id"], ["transcripts.id"], ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "idx_file_refs_expiry",
        "file_references",
        ["expires_at"],
        unique=False,
        postgresql_where=sa.text("released_at IS NULL"),
    )
    op.create_index("idx_file_refs_file", "file_references", ["file_id"], unique=False)
    op.create_index(
        "idx_file_refs_live", "file_references", ["live_session_id"], unique=False
    )
    op.create_index(
        "idx_file_refs_owner", "file_references", ["owner_id"], unique=False
    )
    op.create_index(
        "idx_file_refs_transcript", "file_references", ["transcript_id"], unique=False
    )
    settings = sa.table(
        "system_settings",
        sa.column("key", sa.String()),
        sa.column("value", postgresql.JSONB()),
    )
    op.bulk_insert(
        settings,
        [
            {"key": "storage_quota_gb", "value": 10},
            {"key": "original_retention_days", "value": 30},
            {"key": "playback_retention_days", "value": 90},
            {"key": "export_retention_days", "value": 7},
            {"key": "upload_mode", "value": "direct"},
            {"key": "max_upload_mb", "value": 2048},
        ],
    )


def downgrade() -> None:
    op.drop_index("idx_file_refs_transcript", table_name="file_references")
    op.drop_index("idx_file_refs_owner", table_name="file_references")
    op.drop_index("idx_file_refs_live", table_name="file_references")
    op.drop_index("idx_file_refs_file", table_name="file_references")
    op.drop_index(
        "idx_file_refs_expiry",
        table_name="file_references",
        postgresql_where=sa.text("released_at IS NULL"),
    )
    op.drop_table("file_references")
    op.drop_index("idx_files_transcript", table_name="files")
    op.drop_index("idx_files_sha", table_name="files")
    op.drop_index("idx_files_owner_kind", table_name="files")
    op.drop_index(
        "idx_files_expiry",
        table_name="files",
        postgresql_where=sa.text("status = 'ready'"),
    )
    op.drop_table("files")
    op.drop_table("live_sessions")
    op.drop_index(
        "idx_transcripts_title_trgm",
        table_name="transcripts",
        postgresql_using="gin",
        postgresql_ops={"title": "gin_trgm_ops"},
    )
    op.drop_index("idx_transcripts_owner", table_name="transcripts")
    op.drop_index("idx_transcripts_folder", table_name="transcripts")
    op.drop_table("transcripts")
    op.drop_table("system_settings")
    op.drop_index("idx_folders_owner_parent", table_name="folders")
    op.drop_table("folders")
    op.drop_index("idx_audit_time", table_name="audit_logs")
    op.drop_index("idx_audit_actor", table_name="audit_logs")
    op.drop_table("audit_logs")
