"""Celery queue routing (loan, SCRUM-210 → SCRUM-253).

Every service used to publish to — and every worker consumed from — the single
default "celery" queue, while each Celery app knows only its OWN tasks. A worker
that grabbed somebody else's task logged "Received unregistered task" and dropped
it, so on staging (ten workers) a task reached its owner about one time in ten.
That is how an approved realtor's registration-number email went missing, and it
is why loan-service's own `poll_pending_loan_status` beat task turned up in the
NOTIFICATION worker's log as a KeyError.

SCRUM-210 fixed it with `task_default_queue="loan-service"` on this service's own
Celery app. In the monolith there is ONE app (`maiplot.core.celery`), whose
router sends each module's tasks to that module's old queue, so the guarantee is
now "routes to loan-service", not "the default queue is loan-service".

The producers (notifier, transaction tasks) send to OTHER modules by task name
with an explicit queue; nothing tested them at all before SCRUM-210, which is
precisely how the theft shipped.
"""

from __future__ import annotations

from uuid import uuid4

import pytest

from maiplot.core.celery import celery_app, configure_celery
from maiplot.loan.config import get_settings
from maiplot.loan.module import SPEC
from maiplot.loan.services.loan_notifier import CeleryLoanNotifier
from maiplot.loan.services.tx_tasks import CeleryTxTaskProducer
from maiplot.loan.tasks.loan_poll import poll_pending_loan_status

_BROKER = "memory://"


@pytest.fixture(autouse=True)
def _loan_enabled() -> None:
    configure_celery([SPEC])


class _RecordingApp:
    """Stands in for the ad-hoc Celery client the producers build: constructed
    with a broker URL, but nothing connects until a send, so swapping `_app`
    records the publish without a broker."""

    def __init__(self) -> None:
        self.sends: list[tuple[str, str | None]] = []

    def send_task(self, name: str, **kwargs: object) -> None:
        queue = kwargs.get("queue")
        self.sends.append((name, queue if isinstance(queue, str) else None))


def test_the_poll_task_belongs_to_the_shared_app() -> None:
    """A task bound to a private Celery app publishes with THAT app's broker and
    config, and the private app re-ran sentry_sdk.init() on import, replacing
    the monolith's Sentry setup. One process, one app."""
    assert poll_pending_loan_status.app is celery_app


def test_the_poll_task_runs_on_this_modules_own_queue() -> None:
    """The loan status poll is the task the Railway logs caught landing in
    notification-celery-worker, which dropped it."""
    route = celery_app.amqp.router.route({}, poll_pending_loan_status.name)
    assert route["queue"].name == "loan-service"


def test_the_beat_entry_targets_the_poll_task_on_the_configured_interval() -> None:
    """Read from Settings when the worker configures Celery, so
    LOAN_POLL_INTERVAL_SECONDS still sets it."""
    beat = SPEC.beat_schedule() if SPEC.beat_schedule else {}
    entry = beat["poll-pending-loan-status"]
    assert entry["task"] == poll_pending_loan_status.name
    assert entry["schedule"] == get_settings().loan_poll_interval_seconds


@pytest.mark.asyncio
async def test_loan_decision_goes_to_the_notification_queue() -> None:
    notifier = CeleryLoanNotifier(broker_url=_BROKER)
    recorder = _RecordingApp()
    notifier._app = recorder

    await notifier.loan_decision(
        buyer_id=uuid4(), loan_id=uuid4(), decision="approved", approved_amount_kobo=500_000_00
    )

    assert recorder.sends == [("notifications.dispatch", "notification-service")]


def test_transaction_tasks_go_to_the_transaction_queue() -> None:
    """Both are MONEY/state work owned by transaction-service. Eaten by the wrong
    worker, a disbursement credit simply never happened."""
    producer = CeleryTxTaskProducer(broker_url=_BROKER)
    recorder = _RecordingApp()
    producer._app = recorder

    producer.credit_loan_disbursement(
        loan_id=uuid4(), transaction_id=uuid4(), buyer_id=uuid4(), amount_kobo=500_000_00
    )
    producer.advance_loan_decision(transaction_id=uuid4(), decision="approved")

    assert recorder.sends == [
        ("payments.credit_loan_disbursement", "transaction-service"),
        ("transactions.advance_loan_decision", "transaction-service"),
    ]


def test_worker_pool_is_capped_not_sized_from_host_cpus() -> None:
    """SCRUM-249: unset, Celery forks one child per HOST core, each idling at
    ~100 MB — 3.5 GB per worker on Railway. None here would bring that back."""
    assert celery_app.conf.worker_concurrency == 2
