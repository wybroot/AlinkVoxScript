from uuid import UUID, uuid4

import structlog
from jinja2.sandbox import SandboxedEnvironment
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.errors import AppError, ErrorCode
from app.models import (
    EngineConfig,
    Job,
    Segment,
    Speaker,
    Summary,
    SummaryTemplate,
    SystemSetting,
    Transcript,
)
from app.services.audit import record
from app.services.engines import decrypt, encrypt
from app.services.llm import build_engine

MEETING = UUID("00000000-0000-4000-8000-000000000001")


async def enqueue(
    db: AsyncSession, settings: Settings, tid: UUID, user: UUID, template_id: UUID
) -> Job:
    template = await db.get(
        SummaryTemplate, template_id, with_for_update={"read": True}
    )
    if template is None:
        raise AppError(ErrorCode.NOT_FOUND, "模板不存在")
    engine = await db.scalar(
        select(EngineConfig).where(
            EngineConfig.kind == "llm", EngineConfig.is_default, EngineConfig.enabled
        )
    )
    if not engine:
        raise AppError(ErrorCode.ENGINE_UNAVAILABLE, "未配置摘要引擎")
    config = decrypt(settings, engine.config_encrypted)
    build_engine(engine.provider, config)
    sid = uuid4()
    summary = Summary(
        id=sid,
        transcript_id=tid,
        template_id=template_id,
        template_snapshot=template.prompt,
        output_mode=template.output_mode,
        created_by=user,
    )
    job = Job(
        id=uuid4(),
        type="summarize",
        ref_id=sid,
        requested_by=user,
        engine_snapshot_encrypted=encrypt(
            settings,
            {
                "engine_id": str(engine.id),
                "provider": engine.provider,
                "config": config,
            },
        ),
    )
    db.add_all([summary, job])
    record(db, "summary.generate", actor=user, target_type="summary", target=sid)
    return job


async def automatic(db: AsyncSession, settings: Settings, t: Transcript) -> None:
    try:
        async with db.begin_nested():
            rule = await db.get(
                SystemSetting, "user_summary_override:" + str(t.owner_id)
            )
            if rule is None or rule.value is None:
                rule = await db.get(SystemSetting, "summary_trigger")
            if not rule or rule.value != "auto":
                return
            await enqueue(db, settings, t.id, t.owner_id, MEETING)
    except Exception as exc:
        structlog.get_logger().warning(
            "auto_summary_failed", error_type=type(exc).__name__
        )
        db.add(
            Summary(
                transcript_id=t.id,
                template_snapshot="",
                status="failed",
                created_by=t.owner_id,
            )
        )


async def render(db: AsyncSession, t: Transcript, prompt: str) -> str:
    rows = await db.stream(
        select(Segment.start_ms, Speaker.display_name, Speaker.label, Segment.text)
        .outerjoin(Speaker, Speaker.id == Segment.speaker_id)
        .where(Segment.transcript_id == t.id)
        .order_by(Segment.seq)
    )
    lines = []
    length = 0
    try:
        async for ms, name, label, text in rows:
            who = name or label
            line = (
                f"[{ms // 60000:02}:{ms // 1000 % 60:02}] "
                + (f"{who}: " if who else "")
                + text
            )
            lines.append(line[:64001])
            length += len(line) + 1
            if length > 64000:
                break
    finally:
        await rows.close()
    template = SandboxedEnvironment().from_string(prompt)
    chunks = []
    size = 0
    for part in template.generate(
        title=t.title, language=t.language, transcript="\n".join(lines)
    ):
        chunks.append(part[: 64000 - size])
        size += len(part)
        if size > 64000:
            structlog.get_logger().info(
                "summary_prompt_truncated", transcript_id=str(t.id)
            )
            break
    return "".join(chunks)
