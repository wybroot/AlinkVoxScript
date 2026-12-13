"""Storage and its schema prerequisites, following detailed design §2.1."""

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import (
    CHAR,
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import INET, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class Identity:
    id: Mapped[UUID] = mapped_column(
        primary_key=True, server_default=text("gen_random_uuid()")
    )


class Timestamps:
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class Folder(Identity, Timestamps, Base):
    __tablename__ = "folders"
    __table_args__ = (Index("idx_folders_owner_parent", "owner_id", "parent_id"),)
    owner_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    parent_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("folders.id", ondelete="CASCADE")
    )
    name: Mapped[str] = mapped_column(String(64))
    sort_order: Mapped[int] = mapped_column(server_default="0")


class Transcript(Identity, Timestamps, Base):
    __tablename__ = "transcripts"
    __table_args__ = (
        CheckConstraint(
            "source_type IN ('upload','live')", name="ck_transcripts_source"
        ),
        CheckConstraint(
            "status IN ('queued','processing','done','failed')",
            name="ck_transcripts_status",
        ),
        Index("idx_transcripts_owner", "owner_id", "deleted_at"),
        Index("idx_transcripts_folder", "folder_id"),
        Index(
            "idx_transcripts_title_trgm",
            "title",
            postgresql_using="gin",
            postgresql_ops={"title": "gin_trgm_ops"},
        ),
    )
    owner_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    folder_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("folders.id", ondelete="SET NULL")
    )
    title: Mapped[str] = mapped_column(String(255))
    source_type: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(16), server_default="queued")
    language: Mapped[str] = mapped_column(String(16), server_default="zh")
    diarize: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    engine_id: Mapped[UUID | None]
    audio_path: Mapped[str | None] = mapped_column(Text)
    audio_saved: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))
    audio_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    duration_ms: Mapped[int] = mapped_column(server_default="0")
    char_count: Mapped[int] = mapped_column(server_default="0")
    current_version: Mapped[int] = mapped_column(server_default="1")
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class LiveSession(Identity, Timestamps, Base):
    __tablename__ = "live_sessions"
    __table_args__ = (
        CheckConstraint(
            "status IN ('idle','live','ending','ended','failed')", name="ck_live_status"
        ),
        CheckConstraint(
            "source_type IN ('browser','agent','stream')", name="ck_live_source"
        ),
    )
    host_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    title: Mapped[str] = mapped_column(String(255))
    status: Mapped[str] = mapped_column(String(16), server_default="idle")
    engine_id: Mapped[UUID | None]
    language: Mapped[str] = mapped_column(String(16), server_default="zh")
    diarize: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    save_audio: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))
    folder_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("folders.id", ondelete="SET NULL")
    )
    transcript_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("transcripts.id", ondelete="SET NULL")
    )
    engine_snapshot_encrypted: Mapped[str | None] = mapped_column(Text)
    capture_token_hash: Mapped[str | None] = mapped_column(String(255))
    source_type: Mapped[str | None] = mapped_column(String(16))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class File(Identity, Timestamps, Base):
    __tablename__ = "files"
    __table_args__ = (
        CheckConstraint(
            "kind IN ('upload_original','playback_audio',"
            "'live_recording','export','attachment')",
            name="ck_files_kind",
        ),
        CheckConstraint("storage IN ('local','s3')", name="ck_files_storage"),
        CheckConstraint(
            "status IN ('pending','ready','deleted')", name="ck_files_status"
        ),
        UniqueConstraint("storage", "object_key", name="uq_files_object"),
        Index("idx_files_owner_kind", "owner_id", "kind"),
        Index("idx_files_transcript", "transcript_id"),
        Index("idx_files_sha", "owner_id", "sha256"),
        Index(
            "idx_files_expiry", "expires_at", postgresql_where=text("status = 'ready'")
        ),
    )
    owner_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(String(24))
    transcript_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("transcripts.id", ondelete="SET NULL")
    )
    live_session_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("live_sessions.id", ondelete="SET NULL")
    )
    storage: Mapped[str] = mapped_column(String(8))
    object_key: Mapped[str] = mapped_column(Text)
    mime: Mapped[str | None] = mapped_column(String(128))
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    sha256: Mapped[str] = mapped_column(CHAR(64))
    ref_count: Mapped[int] = mapped_column(Integer, server_default="1")
    duration_ms: Mapped[int | None]
    status: Mapped[str] = mapped_column(String(16), server_default="pending")
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class FileReference(Identity, Base):
    __tablename__ = "file_references"
    __table_args__ = (
        Index("idx_file_refs_file", "file_id"),
        Index("idx_file_refs_owner", "owner_id"),
        Index("idx_file_refs_transcript", "transcript_id"),
        Index("idx_file_refs_live", "live_session_id"),
        Index(
            "idx_file_refs_expiry",
            "expires_at",
            postgresql_where=text("released_at IS NULL"),
        ),
    )
    file_id: Mapped[UUID] = mapped_column(ForeignKey("files.id", ondelete="RESTRICT"))
    owner_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    transcript_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("transcripts.id", ondelete="SET NULL")
    )
    live_session_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("live_sessions.id", ondelete="SET NULL")
    )
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    released_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class SystemSetting(Base):
    __tablename__ = "system_settings"
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[Any] = mapped_column(JSONB, nullable=False)
    updated_by: Mapped[UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class AuditLog(Base):
    __tablename__ = "audit_logs"
    __table_args__ = (
        Index("idx_audit_time", "created_at"),
        Index("idx_audit_actor", "actor_id", "created_at"),
    )
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    actor_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    action: Mapped[str] = mapped_column(String(64))
    target_type: Mapped[str | None] = mapped_column(String(32))
    target_id: Mapped[UUID | None]
    detail: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'"))
    ip: Mapped[str | None] = mapped_column(INET)
    user_agent: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
