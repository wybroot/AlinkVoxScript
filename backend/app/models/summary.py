from typing import Any
from uuid import UUID

from sqlalchemy import ForeignKey, Index, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base
from app.models.storage import Identity, Timestamps


class SummaryTemplate(Identity, Timestamps, Base):
    __tablename__ = "summary_templates"
    name: Mapped[str] = mapped_column(String(64), unique=True)
    prompt: Mapped[str] = mapped_column(Text)
    output_mode: Mapped[str] = mapped_column(String(16), server_default="md")
    is_builtin: Mapped[bool] = mapped_column(server_default="false")
    updated_by: Mapped[UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )


class Summary(Identity, Timestamps, Base):
    __tablename__ = "summaries"
    __table_args__ = (Index("idx_summary_transcript", "transcript_id", "created_at"),)
    transcript_id: Mapped[UUID] = mapped_column(
        ForeignKey("transcripts.id", ondelete="CASCADE")
    )
    template_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("summary_templates.id", ondelete="SET NULL")
    )
    template_snapshot: Mapped[str] = mapped_column(Text)
    source_version: Mapped[int | None]
    output_mode: Mapped[str] = mapped_column(String(16), server_default="md")
    status: Mapped[str] = mapped_column(String(16), server_default="queued")
    content_md: Mapped[str | None] = mapped_column(Text)
    structured: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    model: Mapped[str | None] = mapped_column(String(128))
    tokens_in: Mapped[int | None]
    tokens_out: Mapped[int | None]
    created_by: Mapped[UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
