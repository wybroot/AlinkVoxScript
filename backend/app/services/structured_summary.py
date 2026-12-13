import json
from typing import Any

from jsonschema import Draft202012Validator

from app.services.jobs import FatalJobError
from app.services.llm.base import Completion, LLMAdapter

TEXT = {"type": "string", "pattern": r"\S", "not": {"pattern": "\\x00"}}
LIST = {"type": "array", "items": TEXT}
OPTIONAL = {"anyOf": [TEXT, {"type": "null"}]}
SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["summary_md", "todos", "decisions", "people", "keywords"],
    "properties": {
        "summary_md": TEXT,
        "todos": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["task", "assignee", "due"],
                "properties": {"task": TEXT, "assignee": OPTIONAL, "due": OPTIONAL},
            },
        },
        "decisions": LIST,
        "people": LIST,
        "keywords": LIST,
    },
}
VALIDATOR = Draft202012Validator(SCHEMA)


async def generate(
    engine: LLMAdapter, prompt: str
) -> tuple[Completion, dict[str, Any]]:
    instruction = (
        "只输出符合以下 JSON Schema 的对象；无数据的列表用 []，"
        "未知负责人或截止日期用 null。" + json.dumps(SCHEMA, ensure_ascii=False)
    )
    for attempt in range(2):
        suffix = (
            "\n上次格式不符合要求，请检查所有必填字段。\n" if attempt else "\n"
        ) + instruction
        result = await engine.generate(
            prompt[: 64000 - len(suffix)] + suffix, structured=True
        )
        try:
            data = json.loads(result.content)
            if isinstance(data, dict) and VALIDATOR.is_valid(data):
                json.dumps(data, ensure_ascii=False).encode()
                return result, data
        except (ValueError, RecursionError):
            continue
    raise FatalJobError("INVALID_SUMMARY_FORMAT")
