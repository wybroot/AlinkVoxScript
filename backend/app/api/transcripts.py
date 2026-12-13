import re
from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Query, Request
from fastapi.responses import JSONResponse, RedirectResponse, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import exists, func, or_, select

from app.api.auth import CurrentUser, Service
from app.api.summaries import Info as SummaryInfo
from app.api.summaries import history
from app.api.tags import TagInfo
from app.api.uploads import Storage
from app.core.errors import AppError, ErrorCode
from app.models import (
    File,
    FileReference,
    Folder,
    Job,
    LiveSession,
    Segment,
    Speaker,
    Tag,
    Transcript,
    TranscriptMember,
    TranscriptTag,
)
from app.services.audit import record
from app.services.dispatch import try_publish
from app.services.transcript_access import Permission, permitted
from app.services.transcripts import create_transcript, original_available
from app.services.versions import is_locked

router = APIRouter(prefix="/api/transcripts", tags=["transcripts"])


class CreateTranscript(BaseModel):
    model_config = ConfigDict(extra="forbid")
    file_id: UUID
    title: str | None = Field(
        default=None, min_length=1, max_length=255, pattern=r"^[^\x00-\x1f\x7f]+$"
    )
    language: str = Field(default="zh", pattern=r"^[a-z]{2,3}$")
    diarize: bool = False
    folder_id: UUID | None = None


@router.post("", status_code=202)
async def create(
    body: CreateTranscript,
    request: Request,
    user: CurrentUser,
    service: Service,
    storage: Storage,
) -> dict[str, UUID]:
    transcript, job = await create_transcript(
        service.db, storage, request.app.state.settings, user.id, **body.model_dump()
    )
    record(
        service.db,
        "transcript.create",
        actor=user.id,
        target_type="transcript",
        target=transcript.id,
        ip=service.ip,
        agent=service.agent,
    )
    await service.db.commit()
    await try_publish(job.id, request.app.state.publish_job)
    return {"transcript_id": transcript.id, "job_id": job.id}


class TranscriptInfo(BaseModel):
    match_seq: int | None = None
    active_session_id: UUID | None = None
    tags: list[TagInfo] = Field(default_factory=list)
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    title: str
    owner_id: UUID
    folder_id: UUID | None
    source_type: str
    status: str
    language: str
    diarize: bool
    audio_saved: bool
    audio_expires_at: datetime | None
    duration_ms: int
    char_count: int
    current_version: int
    created_at: datetime
    updated_at: datetime


class SpeakerInfo(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    label: str
    display_name: str | None
    color: str


class SegmentInfo(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    seq: int
    start_ms: int
    end_ms: int
    text: str
    speaker_id: UUID | None
    confidence: float | None
    revised: bool


class JobInfo(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    status: str
    progress: int
    error: str | None


class TranscriptDetail(TranscriptInfo):
    can_retry: bool = False
    locked: bool
    speakers: list[SpeakerInfo]
    my_permission: Permission
    latest_summary: SummaryInfo | None = None
    latest_job: JobInfo | None = None


class TranscriptPage(BaseModel):
    items: list[TranscriptInfo]
    total: int
    page: int
    page_size: int


class SegmentPage(BaseModel):
    items: list[SegmentInfo]
    total: int
    page: int
    page_size: int
    next_start_ms: int | None


Page = Annotated[int, Query(ge=1)]
PageSize = Annotated[int, Query(ge=1, le=100)]


async def with_tags(
    service: Service, uid: UUID, records: list[Transcript]
) -> list[TranscriptInfo]:
    items = {r.id: TranscriptInfo.model_validate(r) for r in records}
    if items:
        live_ids = [
            r.id
            for r in records
            if r.source_type == "live"
            and r.status == "processing"
            and r.owner_id == uid
        ]
        if live_ids:
            for sid, tid in await service.db.execute(
                select(LiveSession.id, LiveSession.transcript_id).where(
                    LiveSession.host_id == uid,
                    LiveSession.transcript_id.in_(live_ids),
                    LiveSession.status.in_(("live", "ending")),
                )
            ):
                items[tid].active_session_id = sid
        rows = await service.db.execute(
            select(TranscriptTag.transcript_id, Tag)
            .join(Tag, TranscriptTag.tag_id == Tag.id)
            .where(Tag.owner_id == uid, TranscriptTag.transcript_id.in_(list(items)))
            .order_by(Tag.name)
        )
        for tid, label in rows:
            items[tid].tags.append(TagInfo.model_validate(label, from_attributes=True))
    return list(items.values())


def literal_pattern(q: str) -> str:
    return "%" + q.replace("/", "//").replace("%", "/%").replace("_", "/_") + "%"


@router.get("")
async def listing(
    user: CurrentUser,
    service: Service,
    page: Page = 1,
    page_size: PageSize = 20,
    folder_id: UUID | None = None,
    recursive: bool = True,
    tag: UUID | None = None,
    q: Annotated[str, Query(max_length=255)] = "",
    sort: Literal["created_at", "updated_at", "duration"] = "created_at",
) -> TranscriptPage:
    visible = or_(
        Transcript.owner_id == user.id,
        exists(
            select(TranscriptMember.id).where(
                TranscriptMember.transcript_id == Transcript.id,
                TranscriptMember.user_id == user.id,
            )
        ),
    )
    query = select(Transcript).where(Transcript.deleted_at.is_(None), visible)
    if tag:
        query = query.where(
            Transcript.id.in_(
                select(TranscriptTag.transcript_id)
                .join(Tag, TranscriptTag.tag_id == Tag.id)
                .where(Tag.owner_id == user.id, Tag.id == tag)
            )
        )
    if folder_id is not None:
        folder = await service.db.get(Folder, folder_id)
        if folder is None or folder.owner_id != user.id:
            raise AppError(ErrorCode.NOT_FOUND, "文件夹不存在")
        if recursive:
            tree = (
                select(Folder.id)
                .where(Folder.id == folder_id, Folder.owner_id == user.id)
                .cte("folder_tree", recursive=True)
            )
            tree = tree.union(
                select(Folder.id).where(
                    Folder.parent_id == tree.c.id, Folder.owner_id == user.id
                )
            )
            query = query.where(Transcript.folder_id.in_(select(tree.c.id)))
        else:
            query = query.where(Transcript.folder_id == folder_id)
    column = {
        "created_at": Transcript.created_at,
        "updated_at": Transcript.updated_at,
        "duration": Transcript.duration_ms,
    }[sort]
    if q:
        # Compute the first hit once per visible transcript, including title-only
        # results via the outer join. Keep text bare for PostgreSQL gin_trgm_ops.
        pattern = literal_pattern(q)
        hits = (
            select(Segment.transcript_id, func.min(Segment.seq).label("first_seq"))
            .where(
                Segment.transcript_id.in_(query.with_only_columns(Transcript.id)),
                Segment.text.ilike(pattern, escape="/"),
            )
            .group_by(Segment.transcript_id)
            .subquery()
        )
        query = query.outerjoin(hits, hits.c.transcript_id == Transcript.id).where(
            or_(
                Transcript.title.ilike(pattern, escape="/"),
                hits.c.first_seq.is_not(None),
            )
        )
        rows = (
            await service.db.execute(
                query.add_columns(hits.c.first_seq, func.count().over())
                .order_by(column.desc(), Transcript.id)
                .offset((page - 1) * page_size)
                .limit(page_size)
            )
        ).all()
        total = rows[0][2] if rows else 0
        if not rows and page > 1:
            # A window count isn't returned for a page past the last match.
            total = await service.db.scalar(
                select(func.count()).select_from(query.subquery())
            )
        items = await with_tags(service, user.id, [row[0] for row in rows])
        for item, row in zip(items, rows, strict=True):
            item.match_seq = row[1]
    else:
        total = await service.db.scalar(
            select(func.count()).select_from(query.subquery())
        )
        records = (
            await service.db.scalars(
                query.order_by(column.desc(), Transcript.id)
                .offset((page - 1) * page_size)
                .limit(page_size)
            )
        ).all()
        items = await with_tags(service, user.id, list(records))
    return TranscriptPage(
        items=items,
        total=total or 0,
        page=page,
        page_size=page_size,
    )


@router.get("/{transcript_id}")
async def detail(
    transcript_id: UUID, user: CurrentUser, service: Service
) -> TranscriptDetail:
    record, permission = await permitted(service.db, transcript_id, user.id)
    speakers = (
        await service.db.scalars(
            select(Speaker)
            .where(Speaker.transcript_id == transcript_id)
            .order_by(Speaker.label, Speaker.id)
        )
    ).all()
    job = await service.db.scalar(
        select(Job)
        .where(Job.ref_id == transcript_id, Job.type == "transcribe")
        .order_by(Job.created_at.desc(), Job.id)
        .limit(1)
    )
    latest = await service.db.scalar(history(transcript_id).limit(1))
    return TranscriptDetail(
        can_retry=permission == "owner"
        and record.source_type == "upload"
        and record.status == "failed"
        and job is not None
        and job.status in ("failed", "canceled")
        and await original_available(service.db, record),
        latest_summary=SummaryInfo.model_validate(latest) if latest else None,
        **(await with_tags(service, user.id, [record]))[0].model_dump(),
        my_permission=permission,
        locked=await is_locked(service.db, record),
        speakers=[SpeakerInfo.model_validate(s) for s in speakers],
        latest_job=JobInfo.model_validate(job) if job is not None else None,
    )


@router.delete("/{transcript_id}", status_code=204)
async def remove(
    transcript_id: UUID, user: CurrentUser, service: Service, storage: Storage
) -> Response:
    db = service.db
    await storage.lock_owner(user.id)
    item, role = await permitted(db, transcript_id, user.id, write=True)
    if role != "owner":
        raise AppError(ErrorCode.FORBIDDEN, "仅所有者可以删除转写")
    if item.status in ("queued", "processing"):
        raise AppError(ErrorCode.TRANSCRIPT_PROCESSING, "请先结束或取消转写")
    now = datetime.now(UTC)
    item.deleted_at = item.updated_at = now
    # Commit revocation before any irreversible object deletion. Maintenance
    # can retry expired references even if the object store is unavailable.
    refs = list(
        await db.scalars(
            select(FileReference)
            .where(
                FileReference.transcript_id == transcript_id,
                FileReference.owner_id == user.id,
                FileReference.released_at.is_(None),
            )
            .order_by(FileReference.file_id)
        )
    )
    for ref in refs:
        ref.expires_at = now
        blob = await db.get(File, ref.file_id, with_for_update=True)
        if blob:
            blob.expires_at = min(blob.expires_at or now, now)
    record(
        db,
        "transcript.delete",
        actor=user.id,
        target_type="transcript",
        target=transcript_id,
        ip=service.ip,
        agent=service.agent,
    )
    await db.commit()
    for ref in refs:
        try:
            await storage.release(user.id, ref.id, actor_id=user.id)
            await db.commit()
        except AppError:
            await db.rollback()
            break
    return Response(status_code=204)


class SearchTerm(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    q: str = Field(min_length=1, max_length=255, pattern=r"^[^\x00]+$")


class Match(BaseModel):
    seq: int
    count: int


@router.post("/{transcript_id}/matches")
async def matches(
    transcript_id: UUID, body: SearchTerm, user: CurrentUser, service: Service
) -> list[Match]:
    await permitted(service.db, transcript_id, user.id)
    rows = await service.db.stream(
        select(Segment.seq, Segment.text)
        .where(
            Segment.transcript_id == transcript_id,
            Segment.text.ilike(literal_pattern(body.q), escape="/"),
        )
        .order_by(Segment.seq)
        .execution_options(yield_per=100)
    )
    term = re.compile(re.escape(body.q), re.IGNORECASE)
    result = []
    try:
        async for seq, text in rows:
            count = sum(1 for _ in term.finditer(text))
            if count:
                result.append(Match(seq=seq, count=count))
    finally:
        await rows.close()
    return result


@router.get("/{transcript_id}/segments")
async def segments(
    transcript_id: UUID,
    user: CurrentUser,
    service: Service,
    page: Page = 1,
    page_size: PageSize = 100,
    around_seq: Annotated[int | None, Query(ge=1, le=2147483647)] = None,
    around_ms: Annotated[int | None, Query(ge=0, le=2147483647)] = None,
) -> SegmentPage:
    await permitted(service.db, transcript_id, user.id)
    query = select(Segment).where(Segment.transcript_id == transcript_id)
    total = await service.db.scalar(select(func.count()).select_from(query.subquery()))
    if around_seq is not None:
        before = await service.db.scalar(
            select(func.count())
            .select_from(Segment)
            .where(Segment.transcript_id == transcript_id, Segment.seq < around_seq)
        )
        page = 1 + min(before or 0, max(0, (total or 0) - 1)) // page_size
    elif around_ms is not None:
        # Starts are nondecreasing in seq order, including after manual edits.
        started = await service.db.scalar(
            select(func.count())
            .select_from(Segment)
            .where(
                Segment.transcript_id == transcript_id, Segment.start_ms <= around_ms
            )
        )
        page = 1 + max(0, (started or 0) - 1) // page_size
    records = (
        await service.db.scalars(
            query.order_by(Segment.seq)
            .offset((page - 1) * page_size)
            .limit(page_size + 1)
        )
    ).all()
    return SegmentPage(
        items=[SegmentInfo.model_validate(s) for s in records[:page_size]],
        next_start_ms=records[page_size].start_ms if len(records) > page_size else None,
        total=total or 0,
        page=page,
        page_size=page_size,
    )


@router.get("/{transcript_id}/audio")
async def audio(
    transcript_id: UUID,
    user: CurrentUser,
    service: Service,
    storage: Storage,
    kind: Literal["playback", "original"] = "playback",
    redirect: bool = True,
) -> Response:
    record, _ = await permitted(service.db, transcript_id, user.id)
    signed = await storage.audio_url(record.owner_id, transcript_id, kind=kind)
    # Browsers cannot inspect an authenticated fetch redirect's Location header.
    # JSON mode permits native audio/Range requests without a Bearer in the URL.
    headers = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"}
    if redirect:
        return RedirectResponse(signed, status_code=302, headers=headers)
    return JSONResponse(
        {
            "url": signed,
            "expires_at": (
                datetime.now(UTC)
                + timedelta(seconds=storage.settings.presign_get_ttl_seconds)
            ).isoformat(),
        },
        headers=headers,
    )
