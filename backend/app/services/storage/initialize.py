"""Idempotent private bucket initialization (run as a separate deploy step)."""

import asyncio

from app.core.config import get_settings
from app.services.storage.blob import S3BlobStore


async def initialize() -> None:
    store = S3BlobStore(get_settings())
    if not await asyncio.to_thread(store.client.bucket_exists, store.bucket):
        await asyncio.to_thread(store.client.make_bucket, store.bucket)
    # No anonymous access. Browser access uses scoped, expiring capabilities.
    await asyncio.to_thread(store.client.delete_bucket_policy, store.bucket)


if __name__ == "__main__":
    asyncio.run(initialize())
