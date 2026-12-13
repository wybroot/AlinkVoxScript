import json

import httpx
import pytest

from app.core.errors import AppError, ErrorCode
from app.services.llm import build_engine

CONFIG = {"base_url": "http://localhost:11434", "model": "model"}


async def test_mock():
    engine = build_engine("mock_llm", {})
    md = await engine.generate("项目进度")
    assert "项目进度" in md.content and md.prompt_tokens == 4
    result = await engine.generate("项目进度", structured=True)
    assert json.loads(result.content)["summary_md"] == md.content


@pytest.mark.parametrize("provider", ["openai_compat", "ollama"])
async def test_chat(provider):
    config = CONFIG.copy()
    if provider == "openai_compat":
        config.update(api_key="test-secret", base_url="https://example.invalid/v1/")

    def serve(request):
        body = json.loads(request.content)
        assert not body["stream"] and body["messages"] == [
            {"role": "user", "content": "测试"}
        ]
        msg = {"content": "结果"}
        if provider == "openai_compat":
            assert request.url.path == "/v1/chat/completions"
            assert request.headers["Authorization"] == "Bearer test-secret"
            assert (
                body["max_tokens"] == 4096
                and body["response_format"]["type"] == "json_object"
            )
            return httpx.Response(
                200,
                json={
                    "choices": [{"message": msg}],
                    "usage": {"prompt_tokens": 3, "completion_tokens": 4},
                },
            )
        assert (
            request.url.path == "/api/chat" and "Authorization" not in request.headers
        )
        assert (
            body["options"] == {"temperature": 0.3, "num_predict": 4096}
            and body["format"] == "json"
        )
        return httpx.Response(
            200,
            json={
                "done": True,
                "message": msg,
                "prompt_eval_count": 3,
                "eval_count": 4,
            },
        )

    result = await build_engine(
        provider, config, transport=httpx.MockTransport(serve)
    ).generate("测试", structured=True)
    assert (result.content, result.prompt_tokens, result.completion_tokens) == (
        "结果",
        3,
        4,
    )


@pytest.mark.parametrize("issue", ["timeout", "http", "invalid", "truncated", "empty"])
async def test_errors(issue):
    def serve(request):
        if issue == "timeout":
            raise httpx.ReadTimeout("secret")
        if issue == "http":
            return httpx.Response(401, text="secret")
        if issue == "invalid":
            return httpx.Response(200, text="secret")
        return httpx.Response(
            200, json={"done": issue != "truncated", "message": {"content": " "}}
        )

    with pytest.raises(AppError) as e:
        await build_engine(
            "ollama", CONFIG, transport=httpx.MockTransport(serve)
        ).generate("secret")
    assert e.value.code == ErrorCode.ENGINE_UNAVAILABLE
    assert "secret" not in e.value.message and not e.value.detail


@pytest.mark.parametrize("provider", ["unknown", "openai_compat", "mock_llm"])
def test_misconfiguration_never_falls_back(provider):
    with pytest.raises(AppError):
        build_engine(provider, CONFIG)
