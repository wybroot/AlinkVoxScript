import asyncio
from io import BytesIO

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Job, Segment, Speaker, Transcript, User
from app.services.export.render import MIME, Export, filename, render
from app.services.jobs import FatalJobError, JobCanceled, Jobs
from app.services.storage.blob import create_stores
from app.services.storage.service import StorageService, file_chunks
from app.services.transcript_access import permitted
from app.workers.runner import JobContext


async def export_file(ctx: JobContext) -> None:
    async with AsyncSession(ctx.engine, expire_on_commit=False) as db, db.begin():
        job = await db.get(Job, ctx.job_id)
        if not job or ctx.kind != "export" or not job.requested_by:
            raise FatalJobError("NOT_FOUND")
        uid = job.requested_by
        config = Export.model_validate(job.export_config)
        # Keep the metadata, speakers and text on the same version.
        transcript = await db.get(
            Transcript, ctx.ref_id, with_for_update={"read": True}
        )
        if not transcript or transcript.status != "done":
            raise FatalJobError("TRANSCRIPT_PROCESSING")
        await permitted(db, ctx.ref_id, uid)
        speakers = {
            s.id: s.display_name or s.label
            for s in await db.scalars(
                select(Speaker).where(Speaker.transcript_id == ctx.ref_id)
            )
        }
        rows = [
            (s.start_ms, speakers.get(s.speaker_id, "") if s.speaker_id else "", s.text)
            for s in await db.scalars(
                select(Segment)
                .where(Segment.transcript_id == ctx.ref_id)
                .order_by(Segment.seq)
            )
        ]
        name = filename(transcript.title, job.created_at, config.format)
    await ctx.checkpoint(15)
    content = await asyncio.to_thread(
        render,
        config,
        transcript.title,
        transcript.duration_ms,
        transcript.language,
        rows,
    )
    await ctx.checkpoint(85)
    async with AsyncSession(ctx.engine) as db, db.begin():
        storage = StorageService(db, create_stores(ctx.settings), ctx.settings)
        await storage.lock_owner(transcript.owner_id)
        current = await db.get(Job, ctx.job_id, with_for_update=True)
        if not current or current.status != "running" or current.worker != ctx.worker:
            raise JobCanceled
        user = await db.get(User, uid)
        if not user or user.status != "active":
            raise FatalJobError("FORBIDDEN")
        await permitted(db, ctx.ref_id, uid)
        output = await storage.register_product(
            transcript.owner_id,
            kind="export",
            key=f"exports/{ctx.job_id}/{name}",
            stream=file_chunks(BytesIO(content)),
            mime=MIME[config.format],
            transcript_id=ctx.ref_id,
        )
        current.output_id = output.id
        await Jobs(db).finish(ctx.job_id, ctx.worker, "done")
