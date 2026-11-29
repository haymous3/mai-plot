"""One engine per process: modules share a connection pool instead of each
opening its own (eight pools in one process would multiply connections)."""

from __future__ import annotations

from collections.abc import AsyncGenerator, AsyncIterator
from typing import Any, cast
from unittest.mock import AsyncMock

import pytest

from maiplot.core import db


@pytest.fixture(autouse=True)
async def _fresh_engine() -> AsyncIterator[None]:
    await db.dispose_engine()
    yield
    await db.dispose_engine()


class _FakeSession:
    def __init__(self) -> None:
        self.commit = AsyncMock()
        self.rollback = AsyncMock()

    async def __aenter__(self) -> _FakeSession:
        return self

    async def __aexit__(self, *exc: Any) -> None:
        return None


def test_sessionmaker_is_shared() -> None:
    assert db.get_sessionmaker() is db.get_sessionmaker()


async def test_dispose_resets() -> None:
    first = db.get_sessionmaker()
    await db.dispose_engine()
    assert db.get_sessionmaker() is not first


async def test_get_session_commits_on_success(monkeypatch: pytest.MonkeyPatch) -> None:
    session = _FakeSession()
    monkeypatch.setattr(db, "get_sessionmaker", lambda: lambda: session)
    gen = cast(AsyncGenerator[object, None], db.get_session())
    assert await gen.__anext__() is session
    with pytest.raises(StopAsyncIteration):
        await gen.__anext__()
    session.commit.assert_awaited_once()
    session.rollback.assert_not_awaited()


async def test_get_session_rolls_back_on_error(monkeypatch: pytest.MonkeyPatch) -> None:
    session = _FakeSession()
    monkeypatch.setattr(db, "get_sessionmaker", lambda: lambda: session)
    gen = cast(AsyncGenerator[object, None], db.get_session())
    await gen.__anext__()
    with pytest.raises(RuntimeError, match="boom"):
        await gen.athrow(RuntimeError("boom"))
    session.rollback.assert_awaited_once()
    session.commit.assert_not_awaited()
