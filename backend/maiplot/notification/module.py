"""notification: Web Push, SMS and email orchestration (formerly notification-service).

The first module with Celery work. Its tasks register on the shared
`maiplot.core.celery.celery_app` and keep their old names and their old
`notification-service` queue, so every other module's
`send_task("notifications.dispatch", queue="notification-service")` and every
task already sitting in Redis still reaches a notification worker.
"""

from __future__ import annotations

from pathlib import Path

from maiplot.core.modules import BeatSchedule, ModuleSpec


def _beat_schedule() -> BeatSchedule:
    # Read at configure time, not import time, so the interval still comes from
    # NOTIFICATION_ARCHIVE_BEAT_INTERVAL_SECONDS like it did in the service.
    from maiplot.notification.config import get_settings

    return {
        # Archive notifications older than the retention window (90 days).
        "archive-old-notifications": {
            "task": "app.tasks.archive.run_notification_archive",
            "schedule": get_settings().notification_archive_beat_interval_seconds,
        },
    }


SPEC = ModuleSpec(
    name="notification",
    package="maiplot.notification",
    app="maiplot.notification.main:app",
    task_modules=(
        "maiplot.notification.tasks.sms",
        "maiplot.notification.tasks.push",
        "maiplot.notification.tasks.email",
        "maiplot.notification.tasks.dispatch",
        "maiplot.notification.tasks.archive",
    ),
    beat_schedule=_beat_schedule,
    alembic_ini=Path(__file__).parent / "alembic.ini",
)
