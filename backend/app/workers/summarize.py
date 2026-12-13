from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Job, Summary, Transcript, User
from app.services.engines import snapshot
from app.services.jobs import FatalJobError, JobCanceled, Jobs
from app.services.llm import build_engine
from app.services.structured_summary import generate
from app.services.summary import render
from app.services.transcript_access import permitted
from app.workers.runner import JobContext


async def authorize(db: AsyncSession, row: Summary) -> None:
    user = await db.get(User, row.created_by) if row.created_by else None
    if not user or user.status != "active":
        raise FatalJobError("FORBIDDEN")
    await permitted(db, row.transcript_id, user.id)


async def summarize(ctx: JobContext) -> None:
    async with AsyncSession(ctx.engine) as db, db.begin():
        row = await db.get(Summary, ctx.ref_id)
        job = await db.get(Job, ctx.job_id)
        if not row or not job or job.type != "summarize":
            raise FatalJobError("NOT_FOUND")
        config = snapshot(ctx.settings, job.engine_snapshot_encrypted)
        t = await db.get(Transcript, row.transcript_id, with_for_update={"read": True})
        if not t or t.status != "done":
            raise FatalJobError("NOT_FOUND")
        await authorize(db, row)
        prompt = await render(db, t, row.template_snapshot)
        source_version = t.current_version
        structured = row.output_mode == "structured"
    await ctx.checkpoint(20)
    engine = build_engine(config.provider, config.config)
    data = None
    if structured:
        result, data = await generate(engine, prompt)
    else:
        result = await engine.generate(prompt)
    async with AsyncSession(ctx.engine) as db, db.begin():
        if not await Jobs(db).finish(ctx.job_id, ctx.worker, "done"):
            raise JobCanceled
        row = await db.get(Summary, ctx.ref_id)
        if not row:
            raise FatalJobError("NOT_FOUND")
        await authorize(db, row)
        row.content_md = data["summary_md"] if data else result.content
        row.structured = data
        row.source_version = source_version
        row.tokens_in = result.prompt_tokens
        row.tokens_out = result.completion_tokens
        row.model = result.model
