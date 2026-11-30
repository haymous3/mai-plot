"""Integration test fixtures — real DB, real JWT.

notification-service owns the notifications table but references users from the
shared DB, so the tests seed users directly (sync db_engine), seed notification
rows, and mint a real access token with the same secret/issuer the app verifies
with. Loaded by path to avoid the cross-service `tests.integration.conftest`
name collision.
"""

from __future__ import annotations

import asyncio
import os
import sys
from collections.abc import AsyncIterator, Callable, Generator
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import jwt
import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.engine import Engine

# psycopg's async mode refuses to run on Windows' default ProactorEventLoop.
# Selecting the psycopg escape hatch therefore also has to select a compatible
# loop policy, at import time — before pytest-asyncio creates any loop.
# Mirrors auth-service's conftest (SCRUM-188).
if os.environ.get("TEST_DB_DRIVER") == "psycopg" and sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
from sqlalchemy.ext.asyncio import AsyncSession

from maiplot.notification.config import get_settings
from maiplot.notification.db import dispose_engine

# FK-safe truncation order (CASCADE covers the rest).
_TABLES = (
    "notifications",
    "push_subscriptions",
    "notification_preferences",
    "users",
)


@pytest.fixture
def clean_tables(db_engine: Engine) -> Generator[None, None, None]:
    with db_engine.begin() as conn:
        conn.execute(text(f"TRUNCATE {', '.join(_TABLES)} RESTART IDENTITY CASCADE"))
    yield


@pytest.fixture(autouse=True)
def _force_async_database_url() -> Generator[None, None, None]:
    port = os.environ.get("POSTGRES_HOST_PORT", "5432")
    user = os.environ.get("POSTGRES_USER", "maiplot")
    password = os.environ.get("POSTGRES_PASSWORD", "change-me-local")
    db = os.environ.get("POSTGRES_DB", "maiplot")
    # asyncpg on Windows intermittently drops the connection mid-suite with
    # "WinError 64: The specified network name is no longer available", failing
    # every DB-touching test for reasons unrelated to the code under test.
    # psycopg3 does not, so a developer on Windows can run the suite with
    # TEST_DB_DRIVER=psycopg. CI keeps the default and exercises asyncpg, which
    # is what production uses — this is a local escape hatch, not a swap.
    driver = os.environ.get("TEST_DB_DRIVER", "asyncpg")
    async_url = f"postgresql+{driver}://{user}:{password}@localhost:{port}/{db}"
    original = os.environ.get("DATABASE_URL")
    os.environ["DATABASE_URL"] = async_url
    get_settings.cache_clear()
    yield
    if original is None:
        os.environ.pop("DATABASE_URL", None)
    else:
        os.environ["DATABASE_URL"] = original
    get_settings.cache_clear()


@pytest_asyncio.fixture
async def http_client() -> AsyncIterator[AsyncClient]:
    from maiplot.notification.main import app

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as ac:
        yield ac
    await dispose_engine()


@pytest.fixture
def mint_token() -> Callable[[UUID, str], str]:
    def _mint(user_id: UUID, role: str) -> str:
        settings = get_settings()
        now = datetime.now(UTC)
        payload = {
            "iss": settings.jwt_issuer,
            "sub": str(user_id),
            "role": role,
            "iat": int(now.timestamp()),
            "exp": int((now + timedelta(minutes=15)).timestamp()),
            "type": "access",
        }
        return jwt.encode(payload, settings.jwt_secret, algorithm="HS256")

    return _mint


@pytest.fixture
def seed_user(db_engine: Engine) -> Callable[..., UUID]:
    def _seed(*, role: str = "buyer", phone: str | None = None, email: str | None = None) -> UUID:
        user_id = uuid4()
        with db_engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO users (id, role, email, verified_status, is_active) "
                    "VALUES (:id, :role, :email, 'id_verified', TRUE)"
                ),
                {"id": user_id, "role": role, "email": email},
            )
            # user_pii holds the phone (owned by auth-service); seed it only when
            # a test needs an SMS recipient. phone is UNIQUE, so each call mints
            # a distinct number unless the test pins one.
            if phone is not None:
                conn.execute(
                    text(
                        "INSERT INTO user_pii (user_id, phone, full_name) "
                        "VALUES (:uid, :phone, 'Test User')"
                    ),
                    {"uid": user_id, "phone": phone},
                )
        return user_id

    return _seed


@pytest_asyncio.fixture
async def async_session() -> AsyncIterator[AsyncSession]:
    """An async session bound to the test DB, for exercising service/repo code
    directly (the dispatch path has no HTTP entrypoint yet). Named distinctly
    from the sync `db_session` in the service-root conftest to avoid shadowing
    it."""
    from maiplot.notification.db import _ensure_engine

    sm = _ensure_engine()
    async with sm() as session:
        yield session
    await dispose_engine()


@pytest.fixture
def seed_notification(db_engine: Engine) -> Callable[..., UUID]:
    def _seed(
        *,
        user_id: UUID,
        channel: str = "in_app",
        type: str = "offer_accepted",
        title: str | None = "Offer accepted",
        body: str = "Your offer was accepted.",
        is_read: bool = False,
        created_at: datetime | None = None,
    ) -> UUID:
        notif_id = uuid4()
        params: dict[str, object] = {
            "id": notif_id,
            "uid": user_id,
            "channel": channel,
            "type": type,
            "title": title,
            "body": body,
            "is_read": is_read,
        }
        created_clause = "DEFAULT"
        if created_at is not None:
            created_clause = ":created_at"
            params["created_at"] = created_at
        with db_engine.begin() as conn:
            conn.execute(
                text(
                    f"""
                    INSERT INTO notifications
                        (id, user_id, channel, type, title, body, is_read, created_at)
                    VALUES
                        (:id, :uid, :channel, :type, :title, :body, :is_read, {created_clause})
                    """
                ),
                params,
            )
        return notif_id

    return _seed


@pytest.fixture
def seed_push_subscription(db_engine: Engine) -> Callable[..., UUID]:
    def _seed(
        *,
        user_id: UUID,
        endpoint: str,
        p256dh: str = "BPpublicKey",
        auth: str = "authSecret",
    ) -> UUID:
        sub_id = uuid4()
        with db_engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO push_subscriptions (id, user_id, endpoint, p256dh, auth) "
                    "VALUES (:id, :uid, :endpoint, :p256dh, :auth)"
                ),
                {
                    "id": sub_id,
                    "uid": user_id,
                    "endpoint": endpoint,
                    "p256dh": p256dh,
                    "auth": auth,
                },
            )
        return sub_id

    return _seed


@pytest.fixture
def auth_header() -> Callable[[str], dict[str, str]]:
    def _header(token: str) -> dict[str, str]:
        return {"Authorization": f"Bearer {token}"}

    return _header
