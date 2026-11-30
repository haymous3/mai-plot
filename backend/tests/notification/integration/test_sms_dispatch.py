"""Integration tests for the SMS dispatch path (SCRUM-80).

Exercises NotificationDispatchService against the real DB with the inline SMS
dispatcher (no broker) + the in-memory Termii fake, asserting the rows written,
the sent_at stamp, and that SMS rows never leak into the SCRUM-82 in-app centre.
"""

from __future__ import annotations

from collections.abc import Callable
from uuid import UUID

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from maiplot.notification.adapters.ses_email import InMemorySesClient
from maiplot.notification.adapters.termii import InMemoryTermiiClient
from maiplot.notification.adapters.web_push import InMemoryWebPushClient
from maiplot.notification.repositories.notification_repo import NotificationRepository
from maiplot.notification.repositories.preference_repo import PreferenceRepository
from maiplot.notification.repositories.push_subscription_repo import PushSubscriptionRepository
from maiplot.notification.repositories.user_repo import UserRepository
from maiplot.notification.services.email_dispatch import InlineEmailDispatcher
from maiplot.notification.services.email_send import EmailSendService
from maiplot.notification.services.notification_dispatch import NotificationDispatchService
from maiplot.notification.services.push_dispatch import InlinePushDispatcher
from maiplot.notification.services.push_send import PushSendService
from maiplot.notification.services.sms_dispatch import InlineSmsDispatcher
from maiplot.notification.services.sms_send import SmsSendService

pytestmark = pytest.mark.asyncio


def _service(
    session: AsyncSession, termii: InMemoryTermiiClient
) -> tuple[NotificationDispatchService, NotificationRepository]:
    notifications = NotificationRepository(session)
    users = UserRepository(session)
    sms_send = SmsSendService(notifications=notifications, users=users, termii=termii)
    push_send = PushSendService(
        notifications=notifications,
        subscriptions=PushSubscriptionRepository(session),
        web_push=InMemoryWebPushClient(),
    )
    email_send = EmailSendService(
        notifications=notifications,
        users=users,
        email_client=InMemorySesClient(),
        unsubscribe_base_url="https://maihomme.com/notifications/unsubscribe",
        unsubscribe_secret="test-secret",
    )
    service = NotificationDispatchService(
        notifications=notifications,
        preferences=PreferenceRepository(session),
        sms=InlineSmsDispatcher(send_service=sms_send),
        push=InlinePushDispatcher(send_service=push_send),
        email=InlineEmailDispatcher(send_service=email_send),
    )
    return service, notifications


async def test_critical_alert_sends_sms_and_shows_in_app_once(
    clean_tables: None,
    async_session: AsyncSession,
    seed_user: Callable[..., UUID],
) -> None:
    user_id = seed_user(phone="08031234567")
    termii = InMemoryTermiiClient()
    service, notifications = _service(async_session, termii)

    result = await service.dispatch_critical_alert(
        user_id=user_id,
        type="offer_accepted",
        title="Offer accepted",
        body="Your offer was accepted.",
    )
    await async_session.commit()

    # SMS actually dialled, to the normalised E.164 number.
    assert len(termii.sent) == 1
    assert termii.sent[0].phone == "+2348031234567"
    assert termii.sent[0].message == "Your offer was accepted."

    # The sms row is stamped sent; the in_app row exists.
    sms_row = await notifications.get_by_id(result.sms_id)  # type: ignore[arg-type]
    assert sms_row is not None and sms_row.sent_at is not None

    # The in-app centre shows exactly ONE row (the in_app one) — the sms delivery
    # row does not double-surface in the feed.
    feed = await notifications.list_for_user(user_id, limit=10)
    assert [r.id for r in feed] == [result.in_app_id]
    assert feed[0].channel == "in_app"
    assert await notifications.unread_count(user_id) == 1


async def test_missing_phone_leaves_sms_unsent_but_keeps_in_app(
    clean_tables: None,
    async_session: AsyncSession,
    seed_user: Callable[..., UUID],
) -> None:
    user_id = seed_user()  # no user_pii row → no phone on file
    termii = InMemoryTermiiClient()
    service, notifications = _service(async_session, termii)

    result = await service.dispatch_critical_alert(
        user_id=user_id, type="loan_approved", body="Approved."
    )
    await async_session.commit()

    assert termii.sent == []  # nothing dialled
    sms_row = await notifications.get_by_id(result.sms_id)  # type: ignore[arg-type]
    assert sms_row is not None and sms_row.sent_at is None  # unsent
    # The in-app notification is unaffected by the SMS failure.
    feed = await notifications.list_for_user(user_id, limit=10)
    assert [r.id for r in feed] == [result.in_app_id]


async def test_termii_failure_is_swallowed_and_row_left_unsent(
    clean_tables: None,
    async_session: AsyncSession,
    seed_user: Callable[..., UUID],
) -> None:
    user_id = seed_user(phone="08031234567")
    termii = InMemoryTermiiClient(fail_next=True)
    service, notifications = _service(async_session, termii)

    # A Termii outage must not bubble out of dispatch (best-effort send).
    result = await service.dispatch_critical_alert(
        user_id=user_id, type="inspection_scheduled", body="Inspection booked."
    )
    await async_session.commit()

    assert termii.sent == []
    sms_row = await notifications.get_by_id(result.sms_id)  # type: ignore[arg-type]
    assert sms_row is not None and sms_row.sent_at is None
