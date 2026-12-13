"""Manual maintenance and read-only retention preview."""

import argparse
import asyncio
import json

from app.core.config import get_settings
from app.workers import maintenance


async def execute(operation: str, *, dry_run: bool = False) -> None:
    result = await maintenance.execute(get_settings(), operation, dry_run=dry_run)
    print(json.dumps(result, ensure_ascii=False))


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("operation", choices=["stats", "cleanup", "orphans"])
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    asyncio.run(execute(args.operation, dry_run=args.dry_run))


if __name__ == "__main__":
    main()
