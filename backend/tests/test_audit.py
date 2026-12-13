from uuid import UUID

import pytest
from sqlalchemy import select

from app.models import AuditLog
from app.services.audit import record
from tests.test_jobs import jobs_env as jobs_env  # noqa: F401
from tests.test_transcription_pipeline import create, original
from tests.test_transcription_pipeline import pipeline as pipeline  # noqa: F401

pytestmark = pytest.mark.integration


async def test_audit_login_change_and_transcript_create_are_safe_and_atomic(pipeline):
    env = pipeline
    _, tid = await create(env, title="private-transcript-content")
    fid = await original(env)
    response = await env["client"].post(
        "/api/transcripts",
        headers={
            **env["headers"],
            "user-agent": "QA-agent",
            "x-forwarded-for": "203.0.113.90",
        },
        json={"file_id": str(fid), "title": "sensitive-title-not-audit"},
    )
    assert response.status_code == 202
    async with env["factory"]() as db:
        logs = (await db.scalars(select(AuditLog).order_by(AuditLog.id))).all()
        assert {"auth.login", "auth.change_password", "transcript.create"} <= {
            entry.action for entry in logs
        }
        created = [entry for entry in logs if entry.action == "transcript.create"]
        assert len(created) == 2 and created[0].target_id == tid
        assert created[1].target_id == UUID(response.json()["transcript_id"])
        assert str(created[1].ip) == "127.0.0.1" and created[1].user_agent == "QA-agent"
        assert all(
            e.actor_id == env["owner"]
            and e.target_type == "transcript"
            and e.detail == {}
            for e in created
        )
        assert "private-transcript-content" not in str([entry.detail for entry in logs])
        assert env["headers"]["Authorization"] not in str(
            [entry.detail for entry in logs]
        )
    # Reusing a consumed upload fails and must not emit a success audit record.
    assert (
        await env["client"].post(
            "/api/transcripts", headers=env["headers"], json={"file_id": str(fid)}
        )
    ).status_code == 409
    async with env["factory"]() as db:
        assert (
            len(
                (
                    await db.scalars(
                        select(AuditLog).where(AuditLog.action == "transcript.create")
                    )
                ).all()
            )
            == 2
        )


async def test_audit_rolls_back_and_normalizes_untrusted_metadata(pipeline):
    env = pipeline
    async with env["factory"]() as db:
        item = record(
            db,
            "test.rollback",
            actor=env["owner"],
            target_type="user",
            target=env["owner"],
            ip="not-an-ip",
            agent="A\r\n\x00" + ("x" * 2000),
        )
        assert (
            item.ip is None
            and len(item.user_agent) == 1024
            and item.user_agent.startswith("Axxx")
        )
        await db.flush()
        await db.rollback()
    async with env["factory"].begin() as db:
        record(db, "test.ipv6", target_type="user", ip="2001:0db8::1")
    async with env["factory"]() as db:
        assert (
            await db.scalar(select(AuditLog).where(AuditLog.action == "test.rollback"))
        ) is None
        item = await db.scalar(select(AuditLog).where(AuditLog.action == "test.ipv6"))
        assert (
            str(item.ip) == "2001:db8::1"
            and item.actor_id is None
            and item.target_id is None
        )
