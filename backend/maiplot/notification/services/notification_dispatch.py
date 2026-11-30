"""Notification dispatch core (SCRUM-80).

The seam other services use to raise a notification. `dispatch` persists one row
per requested channel, then fans out the external sends off the request path:

  * in_app — written and immediately visible in the SCRUM-82 notification centre
    (sent_at stamped at insert, since "delivery" is just existing in the feed).
  * sms — written sent_at = NULL, then handed to the SMS dispatcher (Celery in
    prod, inline in dev/CI) which dials Termii and stamps sent_at on success.

`dispatch_critical_alert` is the common case for the deferred sends
(SCRUM-112/113/117): a critical event always reaches both the in-app centre AND
SMS, regardless of any future push/email preference (AC: "critical events
trigger SMS regardless of push preference"). Channel preferences belong to a
later ticket; nothing here consults them.

Commit ordering: with the Celery transport the SMS task is enqueued inside the
dispatch transaction, so the caller must commit promptly. If a worker picks the
task up before the row is visible the send is a no-op (logged NOT_FOUND), the
same best-effort/reconcile trade-off listing-service's index dispatcher makes.
An enqueue-after-commit hook (or a periodic reconcile of unsent sms rows) is a
follow-up to harden this once a caller wires it in.
"""

from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass
from uuid import UUID

from maiplot.notification.repositories.notification_repo import NotificationRepository
from maiplot.notification.repositories.preference_repo import PreferenceRepository
from maiplot.notification.services.email_dispatch import EmailDispatcher
from maiplot.notification.services.push_dispatch import PushDispatcher
from maiplot.notification.services.sms_dispatch import SmsDispatcher

IN_APP = "in_app"
SMS = "sms"
PUSH = "push"
EMAIL = "email"
# A critical alert reaches the in-app centre + SMS (the guaranteed fallback) +
# Web Push (best-effort — a no-op if the user has no subscription). Email is an
# opt-in channel (document actions / transaction milestones), not part of the
# critical path, so callers request it explicitly.
CRITICAL_CHANNELS: frozenset[str] = frozenset({IN_APP, SMS, PUSH})


@dataclass(frozen=True)
class DispatchResult:
    """The rows written by one dispatch, by channel (None if not requested)."""

    in_app_id: UUID | None = None
    sms_id: UUID | None = None
    push_id: UUID | None = None
    email_id: UUID | None = None


class NotificationDispatchService:
    def __init__(
        self,
        *,
        notifications: NotificationRepository,
        preferences: PreferenceRepository,
        sms: SmsDispatcher,
        push: PushDispatcher,
        email: EmailDispatcher,
    ) -> None:
        self._notifications = notifications
        self._preferences = preferences
        self._sms = sms
        self._push = push
        self._email = email

    async def dispatch(
        self,
        *,
        user_id: UUID,
        type: str,
        body: str,
        title: str | None = None,
        channels: Collection[str] = CRITICAL_CHANNELS,
        reference_type: str | None = None,
        reference_id: UUID | None = None,
        force: bool = False,
    ) -> DispatchResult:
        # Honour the recipient's channel preferences (SCRUM-122). in_app is always
        # delivered (it's their notification-centre record); push/sms/email are
        # suppressed if opted out — unless `force` (genuinely critical messages).
        prefs = await self._preferences.get(user_id)
        channels = {c for c in channels if c == IN_APP or force or prefs.allows(c)}

        in_app_id: UUID | None = None
        sms_id: UUID | None = None
        push_id: UUID | None = None
        email_id: UUID | None = None

        if IN_APP in channels:
            row = await self._notifications.create(
                user_id=user_id,
                channel=IN_APP,
                type=type,
                title=title,
                body=body,
                reference_type=reference_type,
                reference_id=reference_id,
                sent_now=True,
            )
            in_app_id = row.id

        if SMS in channels:
            row = await self._notifications.create(
                user_id=user_id,
                channel=SMS,
                type=type,
                title=title,
                body=body,
                reference_type=reference_type,
                reference_id=reference_id,
                sent_now=False,
            )
            sms_id = row.id
            await self._sms.enqueue(sms_id)

        if PUSH in channels:
            row = await self._notifications.create(
                user_id=user_id,
                channel=PUSH,
                type=type,
                title=title,
                body=body,
                reference_type=reference_type,
                reference_id=reference_id,
                sent_now=False,
            )
            push_id = row.id
            await self._push.enqueue(push_id)

        if EMAIL in channels:
            row = await self._notifications.create(
                user_id=user_id,
                channel=EMAIL,
                type=type,
                title=title,
                body=body,
                reference_type=reference_type,
                reference_id=reference_id,
                sent_now=False,
            )
            email_id = row.id
            await self._email.enqueue(email_id)

        return DispatchResult(
            in_app_id=in_app_id, sms_id=sms_id, push_id=push_id, email_id=email_id
        )

    async def dispatch_critical_alert(
        self,
        *,
        user_id: UUID,
        type: str,
        body: str,
        title: str | None = None,
        reference_type: str | None = None,
        reference_id: UUID | None = None,
    ) -> DispatchResult:
        """Raise a critical alert across the in-app centre, SMS, and Web Push.
        Critical alerts bypass channel preferences (`force`) — the user can't opt
        out of a guaranteed delivery."""
        return await self.dispatch(
            user_id=user_id,
            type=type,
            body=body,
            title=title,
            channels=CRITICAL_CHANNELS,
            reference_type=reference_type,
            reference_id=reference_id,
            force=True,
        )
