"""Snapshot the working copy under the transcript row lock."""

from datetime import UTC, datetime
from typing import Any, Literal
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError, ErrorCode
from app.models import Segment, Speaker, Transcript, TranscriptVersion
from app.services.audit import record
from app.services.sessions import Sessions
from app.services.transcript_access import permitted


class Change(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: UUID
    text: str | None = Field(default=None, min_length=1, pattern=r"^[^\x00]+$")
    start_ms: int | None = Field(default=None, ge=0, le=2147483647, strict=True)
    end_ms: int | None = Field(default=None, gt=0, le=2147483647, strict=True)
    speaker_label: str | None = Field(
        default=None, min_length=1, max_length=32, pattern=r"^[^\x00]+$"
    )


class SpeakerPatch(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    display_name: str | None = Field(
        default=None, min_length=1, max_length=64, pattern=r"^[^\x00-\x1f]+$"
    )
    color: str | None = Field(default=None, pattern=r"^#[0-9a-fA-F]{6}$")

    @model_validator(mode="after")
    def valid_patch(self) -> "SpeakerPatch":
        if not self.model_fields_set or (
            "color" in self.model_fields_set and self.color is None
        ):
            raise ValueError("Invalid speaker changes")
        return self


class Batch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    base_version: int = Field(gt=0, strict=True)
    changes: list[Change] = Field(min_length=1)


async def is_locked(db: AsyncSession, t: Transcript) -> bool:
    return bool(
        await db.scalar(
            select(TranscriptVersion.locked).where(
                TranscriptVersion.transcript_id == t.id,
                TranscriptVersion.version_no == t.current_version,
            )
        )
    )


async def version(db: AsyncSession, tid: UUID, no: int) -> TranscriptVersion:
    item = await db.scalar(
        select(TranscriptVersion).where(
            TranscriptVersion.transcript_id == tid, TranscriptVersion.version_no == no
        )
    )
    if not item:
        raise AppError(ErrorCode.NOT_FOUND, "版本不存在")
    return item


async def access(
    db: AsyncSession, tid: UUID, uid: UUID, *, write: bool = False
) -> Transcript:
    t, role = await permitted(db, tid, uid, write=write)
    if write and role == "view":
        raise AppError(ErrorCode.FORBIDDEN, "没有编辑权限")
    if t.status != "done":
        raise AppError(ErrorCode.TRANSCRIPT_PROCESSING, "仅已完成的转写可使用版本功能")
    return t


def snapshot(
    rows: list[Segment], speakers: list[Speaker], locked: bool
) -> dict[str, Any]:
    labels = {s.id: s.label for s in speakers}
    return {
        "locked": locked,
        "segments": [
            {
                "seq": r.seq,
                "start_ms": r.start_ms,
                "end_ms": r.end_ms,
                "text": r.text,
                "speaker_label": labels.get(r.speaker_id) if r.speaker_id else None,
                "confidence": r.confidence,
                "revised": r.revised,
            }
            for r in rows
        ],
        "speakers": [
            {"label": s.label, "display_name": s.display_name, "color": s.color}
            for s in speakers
        ],
    }


async def apply_batch(
    db: AsyncSession,
    t: Transcript,
    rows: list[Segment],
    speakers: list[Speaker],
    batch: Batch,
) -> None:
    remaining = {r.id: r for r in rows}
    ids = {s.label: s.id for s in speakers}
    for change in batch.changes:
        row = remaining.pop(change.id, None)
        fields = change.model_fields_set - {"id"}
        if (
            row is None
            or not fields
            or any(getattr(change, key) is None for key in fields - {"speaker_label"})
        ):
            raise AppError(ErrorCode.VALIDATION_ERROR, "段落不存在、重复或缺少修改内容")
        if change.text is not None:
            if not change.text.strip():
                raise AppError(ErrorCode.VALIDATION_ERROR, "段落不能为空")
            row.text = change.text
        if change.start_ms is not None:
            row.start_ms = change.start_ms
        if change.end_ms is not None:
            row.end_ms = change.end_ms
        if row.end_ms <= row.start_ms or row.end_ms > t.duration_ms:
            raise AppError(
                ErrorCode.VALIDATION_ERROR, "段落时间超出音频或结束时间不晚于开始时间"
            )
        if "speaker_label" in fields:
            label = change.speaker_label
            if label is not None:
                label = label.strip()
                if not label:
                    raise AppError(ErrorCode.VALIDATION_ERROR, "说话人名称不能为空")
                if label not in ids:
                    ids[label] = uuid4()
                    speaker = Speaker(id=ids[label], transcript_id=t.id, label=label)
                    db.add(speaker)
                    await db.flush([speaker])
            row.speaker_id = ids[label] if label else None
    if any(a.start_ms > b.start_ms for a, b in zip(rows, rows[1:], strict=False)):
        raise AppError(ErrorCode.VALIDATION_ERROR, "段落起点必须按顺序排列")
    t.char_count = sum(len(r.text) for r in rows)


async def restore(db: AsyncSession, t: Transcript, source: TranscriptVersion) -> None:
    await db.execute(delete(Segment).where(Segment.transcript_id == t.id))
    await db.execute(delete(Speaker).where(Speaker.transcript_id == t.id))
    speakers = {
        s["label"]: Speaker(id=uuid4(), transcript_id=t.id, **s)
        for s in source.snapshot["speakers"]
    }
    db.add_all(speakers.values())
    await db.flush()
    t.char_count = 0
    for data in source.snapshot["segments"]:
        fields = data.copy()
        label = fields.pop("speaker_label")
        db.add(
            Segment(
                transcript_id=t.id,
                speaker_id=speakers[label].id if label else None,
                **fields,
            )
        )
        t.char_count += len(fields["text"])


Action = Literal["update", "speaker", "snapshot", "restore", "lock", "unlock"]


async def change_version(
    service: Sessions,
    tid: UUID,
    uid: UUID,
    action: Action,
    *,
    no: int | None = None,
    base_version: int | None = None,
    batch: Batch | None = None,
    speaker: tuple[UUID, SpeakerPatch] | None = None,
) -> int:
    db = service.db
    t = await access(db, tid, uid, write=True)
    locked = await is_locked(db, t)
    if locked and action != "unlock":
        raise AppError(ErrorCode.VERSION_LOCKED, "当前版本已锁定")
    expected = batch.base_version if batch else base_version
    if action in ("lock", "unlock"):
        expected = no
    if (expected is not None and expected != t.current_version) or (
        action == "unlock" and not locked
    ):
        raise AppError(
            ErrorCode.VERSION_CONFLICT,
            "当前版本已变化",
            {"current_version": t.current_version},
        )
    # Unlock keeps the locked historical snapshot intact.
    if not locked:
        rows = list(
            await db.scalars(
                select(Segment)
                .where(Segment.transcript_id == tid)
                .order_by(Segment.seq)
            )
        )
        speakers = list(
            await db.scalars(
                select(Speaker)
                .where(Speaker.transcript_id == tid)
                .order_by(Speaker.label)
            )
        )
        db.add(
            TranscriptVersion(
                transcript_id=tid,
                version_no=t.current_version,
                created_by=uid,
                locked=action == "lock",
                snapshot=snapshot(rows, speakers, action == "lock"),
            )
        )
        if batch:
            await apply_batch(db, t, rows, speakers, batch)
        elif action == "speaker":
            assert speaker is not None
            sid, patch = speaker
            target = next((s for s in speakers if s.id == sid), None)
            if target is None:
                raise AppError(ErrorCode.NOT_FOUND, "说话人不存在")
            if "display_name" in patch.model_fields_set:
                target.display_name = patch.display_name
            if patch.color:
                target.color = patch.color
        elif action == "restore":
            assert no is not None
            await restore(db, t, await version(db, tid, no))
    if action != "lock":
        t.current_version += 1
    t.updated_at = datetime.now(UTC)
    await db.flush()
    outdated = (
        select(TranscriptVersion.id)
        .where(
            TranscriptVersion.transcript_id == tid, TranscriptVersion.locked.is_(False)
        )
        .order_by(TranscriptVersion.version_no.desc())
        .offset(50)
    )
    await db.execute(
        delete(TranscriptVersion)
        .where(TranscriptVersion.id.in_(outdated))
        .execution_options(synchronize_session=False)
    )
    log = record(
        db,
        "transcript." + action,
        actor=uid,
        target_type="transcript",
        target=tid,
        ip=service.ip,
        agent=service.agent,
    )
    log.detail = {"version_no": t.current_version, "source": no}
    await db.commit()
    return t.current_version
