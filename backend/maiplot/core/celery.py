"""One Celery app shared by every module, each task on its module's OLD queue.

CLAUDE.md non-negotiable: all background/async work goes through Celery.
Every service used to configure its own app with
`task_default_queue="<service>"` (SCRUM-210). Here one app routes each task
to `<module>-service`, so tasks already queued in Redis, and every
cross-module `send_task(..., queue="notification-service")`, still land where
a worker consumes them. A worker with no `-Q` consumes every queue in
`task_queues`, i.e. exactly the enabled modules' queues plus the fallback.
"""

from __future__ import annotations

import importlib
from collections.abc import Sequence
from typing import Any

from celery import Celery
from kombu import Queue

from maiplot.core.modules import BeatSchedule, ModuleSpec
from maiplot.core.settings import get_core_settings

# Where a task goes when no enabled module claims it. The monolith worker
# consumes it, so a misrouted task is visible in the logs, never stuck.
FALLBACK_QUEUE = "maiplot"

# task name -> queue. Swapped wholesale by configure_celery(). Routing reads it
# through _route() because Celery caches its router after the first message.
_routes: dict[str, str] = {}


def _route(name: str, args: Any, kwargs: Any, options: Any, task: Any = None, **kw: Any) -> Any:
    queue = _routes.get(name)
    return {"queue": queue} if queue else None


def _build() -> Celery:
    settings = get_core_settings()
    app = Celery(
        "maiplot",
        broker=settings.celery_broker_url,
        backend=settings.celery_result_backend,
    )
    app.conf.update(
        task_default_queue=FALLBACK_QUEUE,
        task_queues=[Queue(FALLBACK_QUEUE)],
        task_routes=(_route,),
        task_acks_late=True,
        task_reject_on_worker_lost=True,
        # SCRUM-249: never let Celery size the pool from os.cpu_count().
        worker_concurrency=settings.celery_worker_concurrency,
        worker_max_tasks_per_child=200,
        timezone="UTC",
    )
    return app


celery_app = _build()


def configure_celery(specs: Sequence[ModuleSpec]) -> None:
    """Register the enabled modules' tasks, queues and beat schedule.

    Replaces whatever a previous call set, so a process ends up with exactly
    the modules it was given.
    """
    for spec in specs:
        for task_module in spec.task_modules:
            importlib.import_module(task_module)

    routes: dict[str, str] = {}
    for name, task in celery_app.tasks.items():
        task_module_name = type(task).__module__
        for spec in specs:
            if task_module_name.startswith(spec.package + "."):
                routes[name] = spec.queue

    beat: BeatSchedule = {}
    owners: dict[str, str] = {}
    for spec in specs:
        if spec.beat_schedule is None:
            continue
        for entry, config in spec.beat_schedule().items():
            if entry in beat:
                raise ValueError(
                    f"beat entry {entry!r} is defined by both {owners[entry]!r} and {spec.name!r}"
                )
            beat[entry] = config
            owners[entry] = spec.name

    _routes.clear()
    _routes.update(routes)
    celery_app.conf.update(
        include=[task_module for spec in specs for task_module in spec.task_modules],
        task_queues=[Queue(spec.queue) for spec in specs] + [Queue(FALLBACK_QUEUE)],
        beat_schedule=beat,
    )
