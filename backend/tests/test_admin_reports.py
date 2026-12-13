from datetime import UTC, datetime

import pytest

from app.models import UsageRecord
from tests.test_jobs import jobs_env as jobs_env  # noqa: F401
from tests.test_transcription_pipeline import original
from tests.test_transcription_pipeline import pipeline as pipeline  # noqa: F401
from tests.test_transcripts import login_other

pytestmark = pytest.mark.integration


async def test_reports(pipeline):
    env = pipeline
    c, h = env["client"], env["headers"]
    _, other = await login_other(env)
    usage = "/api/admin/stats/usage"
    audit = "/api/admin/audit-logs"
    storage = "/api/admin/storage/stats"
    for path in [usage, audit, storage]:
        assert (await c.get(path, headers=other)).status_code == 403
    async with env["factory"].begin() as db:
        for d, kind in [(1, "live"), (2, "file")]:
            db.add(
                UsageRecord(
                    user_id=env["owner"],
                    engine_id=env["engine_id"],
                    audio_ms=d * 100,
                    char_count=d,
                    kind=kind,
                    created_at=datetime(2026, 1, d, tzinfo=UTC),
                )
            )
    for group, key in [("user", "owner"), ("engine", "engine_id")]:
        (row,) = (await c.get(usage + "?group_by=" + group, headers=h)).json()["items"]
        assert (
            row["key"] == str(env[key])
            and row["audio_ms"] == 300
            and row["live_count"] == 1
            and row["char_count"] == 3
        )
    (row,) = (await c.get(usage + "?from=2026-01-02&to=2026-01-02", headers=h)).json()[
        "items"
    ]
    assert row["name"] == "2026-01-02" and row["audio_ms"] == 200
    assert (
        await c.get(usage + "?from=2026-01-03&to=2026-01-01", headers=h)
    ).status_code == 422
    response = await c.get(
        audit, headers=h, params={"actor_id": str(env["owner"]), "page_size": 1}
    )
    assert response.headers["cache-control"] == "no-store"
    (entry,) = response.json()["items"]
    assert entry["actor_id"] == str(env["owner"])
    assert (await c.get(audit + "?action=missing", headers=h)).json()["total"] == 0
    await original(env)
    await original(env)
    stats = (await c.get(storage, headers=h)).json()
    assert stats["by_kind"][0]["objects"] == 1
    assert (
        stats["recent_additions"][0]["size_bytes"]
        == stats["top_users"][0]["size_bytes"]
        > 0
    )


async def test_policies(pipeline):
    c, h = pipeline["client"], pipeline["headers"]
    _, other = await login_other(pipeline)
    path = "/api/admin/settings"
    assert (await c.get(path, headers=other)).status_code == 403
    assert (
        await c.patch(path, headers=other, json={"summary_trigger": "auto"})
    ).status_code == 403
    assert (await c.get(path, headers=h)).json()["file_max_hours"] is None
    for bad in [
        {},
        {"max_upload_mb": True},
        {"not_allowed": True},
        {"original_retention_days": -1},
        {"login_rate_limit": "0/2min"},
    ]:
        assert (await c.patch(path, headers=h, json=bad)).status_code == 422
    changes = {
        "max_upload_mb": 1,
        "file_max_hours": 1.5,
        "live_default_save_audio": False,
        "capture_grace_seconds": 10,
        "summary_trigger": "auto",
        "login_rate_limit": "1/2min",
    }
    assert (await c.patch(path, headers=h, json=changes)).status_code == 200
    data = (await c.get(path, headers=h)).json()
    assert changes.items() <= data.items()
    assert (await c.patch(path, headers=h, json={"file_max_hours": None})).json()[
        "file_max_hours"
    ] is None
    assert (await c.get("/api/live-sessions/defaults", headers=other)).json() == {
        "save_audio": False,
        "capture_grace_seconds": 10,
    }
    assert not (
        await c.post("/api/live-sessions", headers=h, json={"title": "测试"})
    ).json()["save_audio"]
    assert (
        await c.post(
            "/api/uploads/init",
            headers=h,
            json={
                "filename": "example.wav",
                "size_bytes": 1048577,
                "content_type": "audio/wav",
                "sha256": "a" * 64,
            },
        )
    ).status_code == 413
    for expected in (401, 429):
        assert (
            await c.post(
                "/api/auth/login", json={"username": "nobody49", "password": "invalid"}
            )
        ).status_code == expected
