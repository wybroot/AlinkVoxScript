import json

from app.services.llm.base import Completion


class MockLLM:
    async def generate(self, prompt: str, *, structured: bool = False) -> Completion:
        text = "## 会议纪要\n\n" + prompt.strip()[:120]
        if structured:
            text = json.dumps(
                {
                    "summary_md": text,
                    "todos": [],
                    "decisions": [],
                    "people": [],
                    "keywords": [],
                },
                ensure_ascii=False,
            )
        return Completion(
            content=text,
            model="mock_llm",
            prompt_tokens=len(prompt),
            completion_tokens=len(text),
        )
