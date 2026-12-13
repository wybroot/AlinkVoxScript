from datetime import UTC, datetime, timedelta
from io import BytesIO
from unittest.mock import patch
from uuid import UUID, uuid4

import jwt
import pytest
from docx import Document
from sqlalchemy import select

from app.api.exports import download_url
from app.models import File, FileReference, Job, Transcript
from app.services.export.render import Export, filename, render
from app.workers.export import export_file
from app.workers.runner import run_job
from tests.test_jobs import jobs_env as jobs_env  # noqa: F401
from tests.test_transcription_pipeline import create, run
from tests.test_transcription_pipeline import pipeline as pipeline  # noqa: F401
from tests.test_transcripts import login_other


@pytest.mark.parametrize("fmt", ["md", "txt", "docx", "pdf"])
@pytest.mark.parametrize("include", [True, False])
def test_render(fmt, include):
    config = Export.model_validate(
        {
            "format": fmt,
            "options": {"include_speakers": include, "include_timestamps": include},
        }
    )
    data = render(config, "会议", 4000, "zh", [(1000, "小林", "会议内容")])
    if fmt == "pdf":
        assert data.startswith(b"%PDF-") and len(data) > 1000
        return
    if fmt == "docx":
        doc = Document(BytesIO(data))
        assert doc.tables[0].cell(1, 1).text == "zh"
        text = doc.paragraphs[-1].text
    else:
        text = data.decode()
    assert "会议内容" in text
    assert ("[00:00:01]" in text) == include
    assert ("小林" in text) == include


def test_name():
    assert (
        filename("../评审<A> B-2_!", datetime(2026, 1, 1), "txt")
        == "评审AB-2__20260101.txt"
    )


def test_download_link_renewal():
    start = datetime.now(UTC).replace(microsecond=0)
    job = Job(id=uuid4(), finished_at=start)
    secret = uuid4().hex
    url = download_url(job, secret)
    claims = jwt.decode(
        url.rsplit("/", 1)[1], secret, algorithms=["HS256"], audience="export"
    )
    assert claims["sub"] == str(job.id)
    assert claims["exp"] == int(start.timestamp()) + 3600
    with patch("app.api.exports.datetime") as clock:
        clock.now.return_value = start + timedelta(seconds=3599)
        assert download_url(job, secret) == url
        clock.now.return_value = start + timedelta(hours=1)
        assert download_url(job, secret) != url


@pytest.mark.integration
async def test_exports(pipeline):
    env = pipeline
    c = env["client"]
    env["app"].state.publish_export = env["app"].state.publish_job
    jid, tid = await create(env)
    base = f"/api/transcripts/{tid}"
    path = base + "/export"
    owner = env["headers"]
    body = {"format": "md"}
    assert (await c.post(path, headers=owner, json=body)).status_code == 409
    await run(env, jid)
    uid, other = await login_other(env)
    assert (await c.post(path, headers=other, json=body)).status_code == 404
    await c.post(
        base + "/members",
        headers=owner,
        json={"user_id": str(uid), "permission": "view"},
    )
    for fmt in ("md", "txt", "docx", "pdf"):
        response = await c.post(path, headers=other, json={"format": fmt})
        assert response.status_code == 202
        job = UUID(response.json()["job_id"])
        assert job == env["published"][-1]
        route = f"/api/jobs/{job}"
        assert (await c.get(route, headers=owner)).status_code == 404
        await run_job(env["settings"], job, export_file, attempt=1, hostname="test")
        info = (await c.get(route, headers=other)).json()
        assert info["status"] == "done", info
        url = info["download_url"]
        assert (await c.get(route, headers=other)).json()["download_url"] == url
        redirect = await c.get(url)
        assert redirect.status_code == 302
        download = await c.get(redirect.headers["location"])
        assert download.status_code == 200 and download.content
        assert download.headers["content-disposition"].endswith("." + fmt)
        async with env["factory"]() as db:
            file = await db.get(File, (await db.get(Job, job)).output_id)
            assert file.kind == "export" and file.object_key.startswith(
                f"exports/{job}/"
            )
            assert file.expires_at > datetime.now(UTC) + timedelta(days=6)
    secret = env["settings"].secret_key.get_secret_value()
    expired = jwt.encode(
        {"aud": "export", "sub": str(job), "exp": 1}, secret, algorithm="HS256"
    )
    assert (await c.get("/api/exports/" + expired)).status_code == 401
    assert (await c.get(url + "x")).status_code == 401
    async with env["factory"].begin() as db:
        ref = await db.scalar(
            select(FileReference).where(FileReference.file_id == file.id)
        )
        ref.expires_at = datetime.now(UTC) - timedelta(hours=1)
    assert (await c.get(url)).status_code == 410
    await c.delete(base + "/members/" + str(uid), headers=owner)
    assert (await c.get(url)).status_code == 404
    canceled = (await c.post(path, headers=owner, json=body)).json()["job_id"]
    assert (await c.post(f"/api/jobs/{canceled}/cancel", headers=owner)).json()[
        "status"
    ] == "canceled"
    async with env["factory"]() as db:
        assert (await db.get(Transcript, tid)).status == "done"
