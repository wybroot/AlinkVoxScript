import json
from unittest.mock import AsyncMock

import pytest

from app.services.jobs import FatalJobError
from app.services.llm.base import Completion
from app.services.structured_summary import generate


async def test_structured_retry():
    data = {
        "summary_md": "# 发布安排",
        "todos": [{"task": "整理纪要", "assignee": "小周", "due": "周五"}],
        "decisions": ["周一上线"],
        "people": ["小周"],
        "keywords": ["发布"],
    }
    valid = Completion(content=json.dumps(data), model="example")
    bad = Completion(
        content=json.dumps({**data, "todos": [{"task": "遗漏负责人"}]}), model="example"
    )
    adapter = AsyncMock()
    adapter.generate.side_effect = [bad, valid]
    _, output = await generate(adapter, "整理")
    assert output == data
    assert adapter.generate.await_count == 2
    adapter.generate.side_effect = [
        bad,
        Completion(content="不是 JSON", model="example"),
    ]
    with pytest.raises(FatalJobError, match="INVALID_SUMMARY_FORMAT"):
        await generate(adapter, "整理")
    assert adapter.generate.await_count == 4
