import json
import os
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, select

from app.models import AuditLog, Segment, Transcript
from app.services.storage.service import StorageService
from app.workers.maintenance import execute, inspect_orphans
from tests.test_jobs import jobs_env as jobs_env  # noqa: F401
from tests.test_storage import chunks
from tests.test_storage import storage as storage  # noqa: F401
from tests.test_transcription_pipeline import create, run
from tests.test_transcription_pipeline import pipeline as pipeline  # noqa: F401

pytestmark = pytest.mark.integration


def test_cli_preview(storage, monkeypatch, capsys):
    from app.services.storage import cli

    monkeypatch.setattr(cli, "get_settings", lambda: storage["settings"])
    folder = storage["settings"].storage_dir / "tmp" / "normalized-preview"
    folder.mkdir(parents=True)
    marker = folder / ".failed"
    marker.touch()
    os.utime(marker, (1, 1))
    cli.main(["cleanup", "--dry-run"])
    assert json.loads(capsys.readouterr().out)["would_remove_scratch"] == 1
    assert marker.exists()
    cli.main(["cleanup"])
    assert not marker.exists()


async def test_retention(pipeline):
    env = pipeline

    async def change(**values):
        response = await env["client"].patch(
            "/api/admin/settings", headers=env["headers"], json=values
        )
        assert response.status_code == 200, response.text

    async def clean(preview=False):
        return await execute(env["settings"], "cleanup", dry_run=preview)

    await change(original_retention_days=0)
    job, tid = await create(env)
    assert (await clean())["released_references"] == 0
    await run(env, job)
    assert (await clean(True))["would_release"] == 1
    assert (await clean())["released_references"] == 1
    async with env["factory"].begin() as db:
        service = StorageService(db, env["stores"], env["settings"])
        assert await service.audio_url(env["owner"], tid)
        await service.register_product(
            env["owner"],
            kind="export",
            key="exports/test/result.txt",
            stream=chunks(),
            mime="text/plain",
            transcript_id=tid,
        )
    await change(playback_retention_days=0, export_retention_days=0)
    assert (await clean(True))["would_release"] == 2
    assert (await clean())["released_references"] == 2
    assert (await clean())["released_references"] == 0
    async with env["factory"]() as db:
        t = await db.get(Transcript, tid)
        assert t.status == "done" and t.audio_expires_at < datetime.now(UTC)
        assert await db.scalar(select(Segment.text).where(Segment.transcript_id == tid))
        assert (
            await db.scalar(
                select(func.count())
                .select_from(AuditLog)
                .where(AuditLog.action == "storage.cleanup")
            )
            == 3
        )


async def test_orphan_alert_only(storage):
    cfg = storage["settings"]
    store = storage["stores"][cfg.storage_backend]
    key = "exports/orphan/result.txt"
    await store.put_stream(key, chunks(), content_type="text/plain")
    assert (await execute(cfg, "orphans"))["orphans"] == 0
    async with storage["factory"]() as db:
        svc = StorageService(db, storage["stores"], cfg)
        assert await inspect_orphans(svc, datetime.now(UTC) + timedelta(hours=25)) == 1
    assert (await store.stat(key)).size_bytes > 0


def test_scheduled_preview(storage):
    from app.workers.celery_app import create_celery

    app = create_celery(storage["settings"])
    cleanup = app.conf.beat_schedule["storage-cleanup"]
    assert (
        app.tasks[cleanup["task"]]
        .apply(args=cleanup["args"], kwargs={"dry_run": True}, throw=True)
        .result["would_release"]
        == 0
    )
