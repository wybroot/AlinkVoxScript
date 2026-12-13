"""Non-streaming chat adapters. Only explicit mock configurations run offline."""

from typing import Any

import httpx
from pydantic import ValidationError

from app.core.errors import AppError, ErrorCode
from app.services.llm.base import Completion, Config, LLMAdapter, OpenAIConfig
from app.services.llm.mock import MockLLM


class ChatAdapter:
    def __init__(self, config: Config, transport: httpx.AsyncBaseTransport | None):
        self.config = config
        self.transport = transport

    async def generate(self, prompt: str, *, structured: bool = False) -> Completion:
        config = self.config
        body: dict[str, Any] = {
            "model": config.model,
            "stream": False,
            "messages": [{"role": "user", "content": prompt}],
        }
        headers = {}
        if isinstance(config, OpenAIConfig):
            path = "/chat/completions"
            headers["Authorization"] = "Bearer " + config.api_key.get_secret_value()
            body.update(temperature=0.3, max_tokens=4096)
            if structured:
                body["response_format"] = {"type": "json_object"}
        else:
            path = "/api/chat"
            body["options"] = {"temperature": 0.3, "num_predict": 4096}
            if structured:
                body["format"] = "json"

        try:
            async with httpx.AsyncClient(
                timeout=120, transport=self.transport, trust_env=False
            ) as client:
                response = await client.post(
                    str(config.base_url).rstrip("/") + path, json=body, headers=headers
                )
                response.raise_for_status()
                data = response.json()
            if isinstance(config, OpenAIConfig):
                choice = data["choices"][0]
                if choice.get("finish_reason") not in ("stop", None):
                    raise ValueError
                usage = data.get("usage") or {}
                message = choice["message"]
                inputs, outputs = (
                    usage.get("prompt_tokens"),
                    usage.get("completion_tokens"),
                )
            else:
                if data.get("done") is not True or data.get("done_reason") == "length":
                    raise ValueError
                message = data["message"]
                inputs, outputs = data.get("prompt_eval_count"), data.get("eval_count")
            return Completion(
                content=message["content"],
                model=data.get("model", config.model),
                prompt_tokens=inputs,
                completion_tokens=outputs,
            )
        except (
            httpx.HTTPError,
            ValueError,
            TypeError,
            AttributeError,
            KeyError,
            IndexError,
        ):
            raise AppError(ErrorCode.ENGINE_UNAVAILABLE, "摘要引擎不可用") from None


def build_engine(
    provider: str,
    config: dict[str, Any],
    *,
    transport: httpx.AsyncBaseTransport | None = None,
) -> LLMAdapter:
    try:
        if provider == "mock_llm" and not config:
            return MockLLM()
        if provider == "openai_compat":
            return ChatAdapter(OpenAIConfig.model_validate(config), transport)
        if provider == "ollama":
            return ChatAdapter(Config.model_validate(config), transport)
    except ValidationError:
        pass
    raise AppError(ErrorCode.VALIDATION_ERROR, "摘要引擎配置无效")
