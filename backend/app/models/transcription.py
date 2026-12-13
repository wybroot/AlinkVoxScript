from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import (
    REAL,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy import (
    text as sql_text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base
from app.models.storage import Identity, Timestamps


class EngineConfig(Identity, Timestamps, Base):
    __tablename__ = "engine_configs"
    __table_args__ = (
        CheckConstraint("kind IN ('asr','llm')", name="ck_engine_kind"),
        Index(
            "uq_engine_default",
            "kind",
            unique=True,
            postgresql_where=sql_text("is_default"),
        ),
    )
    kind: Mapped[str] = mapped_column(String(8))
    provider: Mapped[str] = mapped_column(String(64))
    name: Mapped[str] = mapped_column(String(64), unique=True)
    config_encrypted: Mapped[str] = mapped_column(Text)
    config_preview: Mapped[dict[str, Any]] = mapped_column(
        JSONB, server_default=sql_text("'{}'")
    )
    is_default: Mapped[bool] = mapped_column(Boolean, server_default=sql_text("false"))
    enabled: Mapped[bool] = mapped_column(Boolean, server_default=sql_text("true"))


class Tag(Identity, Timestamps, Base):
    __tablename__ = "tags"
    __table_args__ = (UniqueConstraint("owner_id", "name", name="uq_tags_owner_name"),)
    owner_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(String(32))
    color: Mapped[str] = mapped_column(String(16), server_default="#64748b")


class TranscriptTag(Base):
    __tablename__ = "transcript_tags"
    __table_args__ = (Index("idx_transcript_tags_tag", "tag_id"),)
    transcript_id: Mapped[UUID] = mapped_column(
        ForeignKey("transcripts.id", ondelete="CASCADE"), primary_key=True
    )
    tag_id: Mapped[UUID] = mapped_column(
        ForeignKey("tags.id", ondelete="CASCADE"), primary_key=True
    )


class Speaker(Identity, Base):
    __tablename__ = "speakers"
    __table_args__ = (
        UniqueConstraint("transcript_id", "label", name="uq_speaker_label"),
    )
    transcript_id: Mapped[UUID] = mapped_column(
        ForeignKey("transcripts.id", ondelete="CASCADE")
    )
    label: Mapped[str] = mapped_column(String(32))
    display_name: Mapped[str | None] = mapped_column(String(64))
    color: Mapped[str] = mapped_column(String(16), server_default="#0ea5e9")


class Segment(Identity, Timestamps, Base):
    __tablename__ = "segments"
    __table_args__ = (
        UniqueConstraint("transcript_id", "seq", name="uq_segment_seq"),
        CheckConstraint("end_ms > start_ms", name="ck_segment_times"),
        Index(
            "idx_segments_trgm",
            "text",
            postgresql_using="gin",
            postgresql_ops={"text": "gin_trgm_ops"},
        ),
    )
    transcript_id: Mapped[UUID] = mapped_column(
        ForeignKey("transcripts.id", ondelete="CASCADE")
    )
    seq: Mapped[int]
    start_ms: Mapped[int]
    end_ms: Mapped[int]
    text: Mapped[str] = mapped_column(Text)
    speaker_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("speakers.id", ondelete="SET NULL")
    )
    confidence: Mapped[float | None] = mapped_column(REAL)
    revised: Mapped[bool] = mapped_column(Boolean, server_default=sql_text("false"))


class UsageRecord(Identity, Base):
    __tablename__ = "usage_records"
    __table_args__ = (
        CheckConstraint("kind IN ('file','live')", name="ck_usage_kind"),
        Index("idx_usage_user_time", "user_id", "created_at"),
        Index("idx_usage_time", "created_at"),
    )
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(String(8))
    audio_ms: Mapped[int]
    char_count: Mapped[int]
    engine_id: Mapped[UUID | None]
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class TranscriptVersion(Identity, Base):
    __tablename__ = "transcript_versions"
    __table_args__ = (
        UniqueConstraint("transcript_id", "version_no", name="uq_transcript_version"),
    )
    transcript_id: Mapped[UUID] = mapped_column(
        ForeignKey("transcripts.id", ondelete="CASCADE")
    )
    version_no: Mapped[int]
    snapshot: Mapped[dict[str, Any]] = mapped_column(JSONB)
    locked: Mapped[bool] = mapped_column(Boolean, server_default=sql_text("false"))
    created_by: Mapped[UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class TranscriptMember(Identity, Base):
    __tablename__ = "transcript_members"
    __table_args__ = (
        UniqueConstraint("transcript_id", "user_id", name="uq_transcript_member"),
        CheckConstraint("permission IN ('view','edit')", name="ck_member_permission"),
    )
    transcript_id: Mapped[UUID] = mapped_column(
        ForeignKey("transcripts.id", ondelete="CASCADE")
    )
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    permission: Mapped[str] = mapped_column(String(8))
    added_by: Mapped[UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
