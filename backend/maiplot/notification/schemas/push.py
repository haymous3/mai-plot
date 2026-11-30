"""Schemas for Web Push subscription management (SCRUM-79).

Shapes mirror the browser PushSubscription.toJSON() — `{endpoint, keys:{p256dh,
auth}}` — so the frontend can POST the subscription object near-verbatim.
"""

from __future__ import annotations

from uuid import UUID

from pydantic import BaseModel, Field, field_validator

from maiplot.notification.push_endpoints import is_allowed_push_endpoint


class PushKeys(BaseModel):
    p256dh: str = Field(min_length=1, max_length=255)
    auth: str = Field(min_length=1, max_length=255)


class PushSubscriptionCreate(BaseModel):
    endpoint: str = Field(min_length=1, max_length=2048)
    keys: PushKeys

    @field_validator("endpoint")
    @classmethod
    def _must_be_a_browser_push_service(cls, endpoint: str) -> str:
        # SCRUM-257: the worker POSTs to this URL, so only a real push
        # service's host is accepted (see push_endpoints.py).
        if not is_allowed_push_endpoint(endpoint):
            raise ValueError("endpoint must be an https URL on a browser push service")
        return endpoint


class PushSubscriptionResponse(BaseModel):
    id: UUID


class PushUnsubscribeRequest(BaseModel):
    endpoint: str = Field(min_length=1, max_length=2048)
