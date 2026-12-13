"""Business task handlers register through register_job_task in their milestone."""

import asyncio
from typing import Any
from uuid import UUID

from celery import Celery
from kombu import Queue

from app.core.config import Settings, get_settings
from app.services.jobs import RetryJob
from app.workers.runner import Handler, run_job


def create_celery(settings: Settings) -> Any:
    app = Celery("alinkvoxscript", broker=settings.redis_url.get_secret_value())
    app.conf.update(
        task_serializer="json",
        accept_content=["json"],
        result_serializer="json",
        task_ignore_result=True,
        task_default_queue="default",
        task_queues=tuple(Queue(name) for name in ("default", "gpu", "live")),
        task_routes={
            "app.workers.transcribe.*": {"queue": "gpu"},
            "app.workers.finalizer.*": {"queue": "live"},
        },
        broker_transport_options={
            "global_keyprefix": "celery:queue:",
            "priority_steps": list(range(10)),
            "queue_order_strategy": "priority",
        },
        worker_prefetch_multiplier=1,
        task_acks_late=True,
        task_reject_on_worker_lost=True,
        enable_utc=True,
        timezone="UTC",
        broker_connection_retry_on_startup=True,
        broker_connection_timeout=3,
    )
    from app.workers import maintenance
    from app.workers.export import export_file
    from app.workers.summarize import summarize
    from app.workers.transcribe import register

    register(app, settings)
    maintenance.register(app, settings)
    register_job_task(app, settings, "app.workers.export.file", export_file)
    register_job_task(app, settings, "app.workers.summarize.generate", summarize)
    return app


def register_job_task(
    app: Any, settings: Settings, name: str, handler: Handler, *, retry_delay: int = 60
) -> Any:
    def execute(task: Any, job_id: str) -> None:
        asyncio.run(
            run_job(
                settings,
                UUID(job_id),
                handler,
                attempt=task.request.retries,
                hostname=task.request.hostname or "worker",
            )
        )

    return app.task(
        bind=True,
        shared=False,
        name=name,
        autoretry_for=(RetryJob,),
        retry_backoff=retry_delay,
        retry_jitter=False,
        max_retries=1,
        throws=(RetryJob,),
    )(execute)


celery_app = create_celery(get_settings())
