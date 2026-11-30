"""notification's Celery app IS the monolith's shared one (SCRUM-253).

The service used to build its own `Celery("notification-service", ...)` with
`task_default_queue="notification-service"` (SCRUM-210), its beat entry, and a
`sentry_sdk.init()`. In one process those would be a second app the tasks bind
to and a second Sentry init replacing the monolith's. Now:

- the tasks register on `maiplot.core.celery.celery_app`, whose router sends
  them to the old `notification-service` queue;
- the beat entry is `SPEC.beat_schedule` in `module.py`;
- `maiplot.worker` sets up Sentry's Celery integration once per worker.

Kept as a module so `from maiplot.notification.celery_app import celery_app`
in the tasks still reads the same.
"""

from __future__ import annotations

from maiplot.core.celery import celery_app

__all__ = ["celery_app"]
