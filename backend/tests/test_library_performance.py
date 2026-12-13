from statistics import median
from time import perf_counter
from uuid import uuid4

import pytest
from sqlalchemy import insert, text

from app.models import Transcript
from tests.test_jobs import jobs_env as jobs_env  # noqa: F401


@pytest.mark.integration
@pytest.mark.slow
async def test_library_queries(jobs_env):
    env = jobs_env
    ids = [uuid4() for _ in range(150)]
    async with env["factory"].begin() as db:
        await db.execute(
            insert(Transcript),
            [
                {
                    "id": tid,
                    "owner_id": env["owner"],
                    "title": f"会议 {i}",
                    "source_type": "upload",
                    "status": "done",
                }
                for i, tid in enumerate(ids)
            ],
        )
        await db.execute(
            text("""
            INSERT INTO segments (id, transcript_id, seq, start_ms, end_ms, text)
            SELECT gen_random_uuid(), t.id, n, n*1000, n*1000+950,
                CASE WHEN n = 197 THEN '交付验收' ELSE '本月会议项目进展情况' END
            FROM transcripts t CROSS JOIN generate_series(1, 200) n
        """)
        )
        await db.execute(text("ANALYZE segments"))
        await db.execute(text("ANALYZE transcripts"))

    for path in (
        "",
        "?q=交付",
        "?q=交付验收",
        "?q=未命中",
        f"/{ids[0]}",
        f"/{ids[0]}/segments",
    ):
        times = []
        for _ in range(6):
            start = perf_counter()
            result = await env["client"].get(
                "/api/transcripts" + path, headers=env["headers"]
            )
            times.append((perf_counter() - start) * 1000)
            assert result.status_code == 200, result.text
        print(path or "list", round(median(times[1:]), 1), "ms")
        if path.startswith("?"):
            page = result.json()
            assert page["total"] == (0 if path == "?q=未命中" else len(ids))
            assert all(row["match_seq"] == 197 for row in page["items"])
