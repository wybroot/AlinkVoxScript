"""Standalone entrypoint for the optional pyannote 3.x environment."""

import json
import sys
from contextlib import redirect_stdout


def main(config: str, audio: str, device: str) -> None:
    with redirect_stdout(sys.stderr):
        import torch
        from pyannote.audio import Pipeline

        pipeline = Pipeline.from_pretrained(config)
        pipeline.to(torch.device(device))
        annotation = pipeline(audio)
        turns = [
            (round(turn.start * 1000), round(turn.end * 1000), str(label))
            for turn, _, label in annotation.itertracks(yield_label=True)
        ]
    json.dump(turns, sys.stdout)


if __name__ == "__main__":
    main(*sys.argv[1:])
