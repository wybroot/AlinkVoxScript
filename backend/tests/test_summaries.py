from uuid import UUID

import pytest

from app.models import SummaryTemplate
from tests.test_jobs import jobs_env as jobs_env  # noqa: F401
from tests.test_transcription_pipeline import pipeline as pipeline  # noqa: F401
from tests.test_transcripts import login_other

pytestmark = pytest.mark.integration


@pytest.fixture
async def meeting(pipeline):
    async with pipeline["factory"].begin() as db:
        template = SummaryTemplate(
            id=UUID("00000000-0000-4000-8000-000000000001"),
            name="会议纪要",
            prompt="{{title}}：{{transcript}}",
            is_builtin=True,
        )
        db.add(template)
    return str(template.id)


async def test_hot_switch(pipeline):
    from app.models import EngineConfig, Job
    from app.services.engines import snapshot
    from tests.test_transcription_pipeline import create

    env = pipeline
    c = env["client"]
    h = env["headers"]
    _, user = await login_other(env)
    path = "/api/admin/engines"
    assert (await c.get(path, headers=user)).status_code == 403
    old_job, _ = await create(env)
    r = await c.post(
        path,
        headers=h,
        json={"name": "新引擎", "kind": "asr", "provider": "mock_asr", "config": {}},
    )
    assert r.status_code == 201, r.text
    eid = r.json()["id"]
    target = path + "/" + eid
    assert (await c.post(target + "/test", headers=h)).json()["ok"]
    assert (
        await c.patch(target, headers=h, json={"is_default": True})
    ).status_code == 200
    assert (await c.delete(target, headers=h)).status_code == 409
    new_job, _ = await create(env)
    async with env["factory"]() as db:
        for job, engine_id in [(old_job, env["engine_id"]), (new_job, UUID(eid))]:
            j = await db.get(Job, job)
            assert (
                snapshot(env["settings"], j.engine_snapshot_encrypted).engine_id
                == engine_id
            )
    secret = "test-private-key"
    config = {
        "model": "test",
        "api_key": secret,
        "base_url": "https://example.invalid/v1",
    }
    res = await c.post(
        path,
        headers=h,
        json={
            "name": "摘要",
            "kind": "llm",
            "provider": "openai_compat",
            "config": config,
        },
    )
    assert res.status_code == 201 and secret not in res.text
    assert secret not in (await c.get(path, headers=h)).text
    async with env["factory"]() as db:
        row = await db.get(EngineConfig, UUID(res.json()["id"]))
        assert secret not in row.config_encrypted
    llm = path + "/" + res.json()["id"]
    assert (
        await c.patch(
            llm, headers=h, json={"config": {"base_url": "https://other.invalid"}}
        )
    ).status_code == 422
    assert (await c.delete(llm, headers=h)).status_code == 204


async def test_templates(pipeline, meeting):
    c = pipeline["client"]
    _, user = await login_other(pipeline)
    admin = pipeline["headers"]
    path = "/api/admin/summary-templates"
    items = (await c.get("/api/summary-templates", headers=user)).json()
    assert items[0]["id"] == meeting
    assert (await c.get(path, headers=user)).status_code == 403
    assert (
        await c.delete(path + "/" + items[0]["id"], headers=admin)
    ).status_code == 409
    body = {"name": "周报", "prompt": "{{title}} {{transcript}}"}
    r = await c.post(path, headers=admin, json=body)
    assert r.status_code == 201, r.text
    target = path + "/" + r.json()["id"]
    assert (await c.post(path, headers=admin, json=body)).status_code == 409
    for prompt in ["{{unknown}}", "{{title.lower()}}", "{{"]:
        assert (
            await c.patch(target, headers=admin, json={"prompt": prompt})
        ).status_code == 422
    assert (
        await c.patch(target, headers=admin, json={"prompt": "新 {{language}}"})
    ).status_code == 200
    assert (await c.get("/api/summary-templates", headers=user)).json()[-1][
        "prompt"
    ] == "新 {{language}}"
    assert (await c.delete(target, headers=admin)).status_code == 204


async def test_manual_and_auto(pipeline, meeting):
    from sqlalchemy import select

    from app.models import EngineConfig, Job, Summary, SystemSetting, Transcript
    from app.services.engines import encrypt
    from app.workers.runner import run_job
    from app.workers.summarize import summarize
    from tests.test_transcription_pipeline import create, run

    env = pipeline
    c = env["client"]
    h = env["headers"]
    env["app"].state.publish_summary = env["app"].state.publish_job
    override = "user_summary_override:" + str(env["owner"])
    async with env["factory"].begin() as db:
        db.add(
            EngineConfig(
                name="测试摘要",
                kind="llm",
                provider="mock_llm",
                config_encrypted=encrypt(env["settings"], {}),
                is_default=True,
            )
        )
        db.add(SystemSetting(key="summary_trigger", value="auto"))
        db.add(SystemSetting(key=override, value="manual"))
    jid, tid = await create(env)
    base = f"/api/transcripts/{tid}"
    path = base + "/summaries"
    await run(env, jid)
    assert (await c.get(path, headers=h)).json() == []
    r = await c.post(path, headers=h, json={"template_id": meeting})
    assert r.status_code == 202, r.text
    job = UUID(r.json()["job_id"])
    repeated = await c.post(path, headers=h, json={"template_id": meeting})
    assert repeated.json() == r.json()
    assert (await c.get(path, headers=h)).json()[0]["source_version"] is None
    assert (await c.post(base + "/versions", headers=h)).status_code == 200
    template = "/api/admin/summary-templates/" + meeting
    assert (
        await c.patch(
            template,
            headers=h,
            json={"prompt": "新模板{{title}}", "output_mode": "structured"},
        )
    ).status_code == 200

    async def process(j):
        await run_job(env["settings"], j, summarize, attempt=1, hostname="test")

    await process(job)
    await process(job)
    info = (await c.get(base, headers=h)).json()["latest_summary"]
    assert info["source_version"] == 2
    assert (await c.post(base + "/versions", headers=h)).status_code == 200
    history = (await c.get(path, headers=h)).json()
    assert len(history) == 1 and history[0]["source_version"] == 2
    assert info["status"] == "done" and info["tokens_in"] > 0 and info["tokens_out"] > 0
    assert "流水线验收：[00:00]" in info["content_md"]
    assert info["output_mode"] == "md" and info["structured"] is None
    _, other = await login_other(env)
    detail = "/api/summaries/" + info["id"]
    assert (await c.get(detail, headers=other)).status_code == 404
    assert (await c.get(detail, headers=h)).json() == info
    assert (await c.get("/api/jobs/" + str(job), headers=h)).json()["status"] == "done"
    async with env["factory"].begin() as db:
        await db.delete(await db.get(SystemSetting, override))
    jid, tid = await create(env)
    await run(env, jid)
    async with env["factory"]() as db:
        job = await db.scalar(
            select(Job.id)
            .join(Summary, Job.ref_id == Summary.id)
            .where(Summary.transcript_id == tid)
        )
    assert job
    await process(job)
    async with env["factory"].begin() as db:
        result = await db.scalar(select(Summary).where(Summary.transcript_id == tid))
        assert "新模板" in result.content_md
        assert result.structured["summary_md"] == result.content_md
        assert result.structured["todos"] == []
        engine = await db.scalar(select(EngineConfig).where(EngineConfig.kind == "llm"))
        engine.enabled = False
    jid, tid = await create(env)
    await run(env, jid)
    async with env["factory"]() as db:
        assert (await db.get(Transcript, tid)).status == "done"
        assert (
            await db.scalar(select(Summary.status).where(Summary.transcript_id == tid))
            == "failed"
        )
