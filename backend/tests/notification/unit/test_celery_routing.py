"""Celery queue routing (notification, SCRUM-210 → SCRUM-253).

Every service used to publish to — and every worker consumed from — the single
default "celery" queue, while each Celery app knows only its OWN tasks. A worker
that grabbed somebody else's task logged "Received unregistered task" and dropped
it, so on staging (ten workers) a task reached its owner about one time in ten.
That is how an approved realtor's registration-number email went missing.

SCRUM-210 fixed it with `task_default_queue="notification-service"` on this
service's own Celery app. In the monolith there is ONE app
(`maiplot.core.celery`), whose router sends each module's tasks to that module's
old queue, so the guarantee is now "routes to notification-service", not "the
default queue is notification-service".
"""

from __future__ import annotations

import pytest

from maiplot.core.celery import celery_app, configure_celery
from maiplot.notification.module import SPEC
from maiplot.notification.tasks.archive import run_notification_archive
from maiplot.notification.tasks.dispatch import dispatch_notification
from maiplot.notification.tasks.email import send_email_notification
from maiplot.notification.tasks.push import send_push_notification
from maiplot.notification.tasks.sms import send_sms_notification

_TASKS = [
    run_notification_archive,
    dispatch_notification,
    send_email_notification,
    send_push_notification,
    send_sms_notification,
]


@pytest.fixture(autouse=True)
def _notification_enabled() -> None:
    configure_celery([SPEC])


@pytest.mark.parametrize("task", _TASKS, ids=lambda t: t.name)
def test_tasks_belong_to_the_shared_app(task: object) -> None:
    """A task bound to a private Celery app publishes with THAT app's broker and
    config, and the private app re-ran sentry_sdk.init() on import, replacing
    the monolith's Sentry setup. One process, one app."""
    assert task.app is celery_app  # type: ignore[attr-defined]


@pytest.mark.parametrize("task", _TASKS, ids=lambda t: t.name)
def test_this_modules_tasks_run_on_its_own_queue(task: object) -> None:
    """Its tasks, beat included, must reach ITS worker, not whichever grabbed
    them first."""
    route = celery_app.amqp.router.route({}, task.name)  # type: ignore[attr-defined]
    assert route["queue"].name == "notification-service"


def test_the_beat_entry_targets_a_task_this_module_owns() -> None:
    beat = SPEC.beat_schedule() if SPEC.beat_schedule else {}
    assert beat["archive-old-notifications"]["task"] == run_notification_archive.name


def test_worker_pool_is_capped_not_sized_from_host_cpus() -> None:
    """SCRUM-249: unset, Celery forks one child per HOST core, each idling at
    ~100 MB — 3.5 GB per worker on Railway. None here would bring that back."""
    assert celery_app.conf.worker_concurrency == 2
