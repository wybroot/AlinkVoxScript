from typing import Protocol

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, SecretStr, model_validator


class Completion(BaseModel):
    model_config = ConfigDict(frozen=True, strict=True, str_strip_whitespace=True)
    content: str = Field(min_length=1)
    model: str = Field(min_length=1)
    prompt_tokens: int | None = Field(default=None, ge=0)
    completion_tokens: int | None = Field(default=None, ge=0)


class LLMAdapter(Protocol):
    async def generate(
        self, prompt: str, *, structured: bool = False
    ) -> Completion: ...


class Config(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    model: str = Field(min_length=1)
    base_url: HttpUrl

    @model_validator(mode="after")
    def endpoint(self) -> "Config":
        url = self.base_url
        if url.username or url.password or url.query or url.fragment:
            raise ValueError("Expected a base URL")
        return self


class OpenAIConfig(Config):
    api_key: SecretStr = Field(min_length=1)
