"""LocalAgreement-2 over the unconfirmed suffix of one VAD utterance."""

import re
from dataclasses import dataclass

# Match individual Han characters and Latin words, retaining original punctuation
# and spacing by slicing the source hypothesis at the token boundaries.
WORD = re.compile(r"[\u3400-\u9fff]|[^\W_\u3400-\u9fff]+(?:['’][^\W_\u3400-\u9fff]+)*")


def combine(prefix: str, suffix: str) -> str:
    space = (
        " "
        if prefix and suffix and prefix[-1].isascii() and suffix[0].isalnum()
        else ""
    )
    return prefix + space + suffix


@dataclass
class Agreement:
    seq: int = 1
    trimmed: int = 0
    committed: str = ""
    previous: str = ""
    prompt: str = ""

    def update(self, hypothesis: str, samples: int) -> tuple[str, bool]:
        text = hypothesis.strip()
        count = 0
        boundary = 0
        for old, new in zip(
            WORD.finditer(self.previous), WORD.finditer(text), strict=False
        ):
            if old.group().casefold() != new.group().casefold():
                break
            count += 1
            boundary = new.end()
        self.previous = text
        if count < 2:
            return combine(self.committed, text), False

        following = WORD.search(text, boundary)
        boundary = following.start() if following else len(text)
        self.committed = combine(self.committed, text[:boundary].strip())
        self.previous = text[boundary:]
        self.trimmed += samples * boundary // len(text)
        return self.committed, True

    def finish(self, hypothesis: str) -> str:
        return combine(self.committed, hypothesis.strip() or self.previous)
