from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, String, Text, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base
from app.models.storage import Identity, Timestamps


class Job(Identity, Timestamps, Base):
    __tablename__ = "jobs"
    __table_args__ = (
        CheckConstraint(
            "type IN ('transcribe','live_finalize','summarize','export','cleanup')",
            name="ck_jobs_type",
        ),
        CheckConstraint(
            "status IN ('queued','running','done','failed','canceled')",
            name="ck_jobs_status",
        ),
        CheckConstraint("progress BETWEEN 0 AND 100", name="ck_jobs_progress"),
        Index("idx_jobs_status", "status", text("priority DESC"), "created_at"),
    )
    type: Mapped[str] = mapped_column(String(32))
    ref_id: Mapped[UUID]
    requested_by: Mapped[UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    export_config: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    output_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("files.id", ondelete="SET NULL")
    )
    status: Mapped[str] = mapped_column(String(16), server_default="queued")
    progress: Mapped[int] = mapped_column(server_default="0")
    error: Mapped[str | None] = mapped_column(Text)
    priority: Mapped[int] = mapped_column(server_default="0")
    worker: Mapped[str | None] = mapped_column(String(128))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    engine_snapshot_encrypted: Mapped[str | None] = mapped_column(Text)
