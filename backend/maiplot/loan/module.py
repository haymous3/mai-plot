"""loan: bank-partner loan workflow (formerly loan-service).

Its one task, the loan-status poll, registers on the shared
`maiplot.core.celery.celery_app` and keeps its old name and its old
`loan-service` queue, so a poll already sitting in Redis still reaches a loan
worker. Loan's own sends to other modules (`notifications.dispatch`, and
transaction's `payments.credit_loan_disbursement` /
`transactions.advance_loan_decision`) are unchanged: by task name, with the
destination queue named explicitly.
"""

from __future__ import annotations

from pathlib import Path

from maiplot.core.modules import BeatSchedule, ModuleSpec


def _beat_schedule() -> BeatSchedule:
    # Read at configure time, not import time, so the interval still comes from
    # LOAN_POLL_INTERVAL_SECONDS like it did in the service.
    from maiplot.loan.config import get_settings

    return {
        # Poll the bank for loans still pending past the stale threshold and
        # apply a delayed/dropped decision (SCRUM-130).
        "poll-pending-loan-status": {
            "task": "app.tasks.loan_poll.poll_pending_loan_status",
            "schedule": get_settings().loan_poll_interval_seconds,
        },
    }


SPEC = ModuleSpec(
    name="loan",
    package="maiplot.loan",
    app="maiplot.loan.main:app",
    task_modules=("maiplot.loan.tasks.loan_poll",),
    beat_schedule=_beat_schedule,
    alembic_ini=Path(__file__).parent / "alembic.ini",
)
