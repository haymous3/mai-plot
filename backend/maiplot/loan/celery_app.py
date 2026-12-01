"""loan's Celery app IS the monolith's shared one (SCRUM-253).

The service used to build its own `Celery("loan-service", ...)` with
`task_default_queue="loan-service"` (SCRUM-210), the loan-status poll's beat
entry (SCRUM-130), and a `sentry_sdk.init()`. In one process those would be a
second app the task binds to and a second Sentry init replacing the
monolith's. Now:

- the task registers on `maiplot.core.celery.celery_app`, whose router sends
  it to the old `loan-service` queue;
- the beat entry is `SPEC.beat_schedule` in `module.py`;
- `maiplot.worker` sets up Sentry's Celery integration once per worker.

Kept as a module so `from maiplot.loan.celery_app import celery_app` in the
task still reads the same.
"""

from __future__ import annotations

from maiplot.core.celery import celery_app

__all__ = ["celery_app"]
