"""Token edit distance for explicitly supplied local ASR references."""

import argparse
import json
from pathlib import Path

from app.services.live.agreement import WORD


def score(reference: str, hypothesis: str) -> dict[str, int | float]:
    expected = WORD.findall(reference.casefold())
    observed = WORD.findall(hypothesis.casefold())
    if not expected:
        raise ValueError("Empty reference")
    row = list(range(len(observed) + 1))
    for i, left in enumerate(expected, 1):
        following = [i]
        for j, right in enumerate(observed, 1):
            following.append(
                min(row[j] + 1, following[-1] + 1, row[j - 1] + (left != right))
            )
        row = following
    return {
        "errors": row[-1],
        "reference_tokens": len(expected),
        "wer": row[-1] / len(expected),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reference", type=Path)
    parser.add_argument("hypotheses", type=Path, nargs="+")
    parser.add_argument("--repeat", type=int, default=1)
    args = parser.parse_args()
    reference = (args.reference.read_text(encoding="utf8") + " ") * args.repeat
    for path in args.hypotheses:
        print(
            json.dumps(
                {"file": path.name, **score(reference, path.read_text(encoding="utf8"))}
            )
        )


if __name__ == "__main__":
    main()
