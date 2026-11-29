"""One async SQLAlchemy engine per process, shared by every module.

Each service had its own lazily-created engine (app/db.py). Eight of them in
one process would mean eight connection pools against one database, which
matters on a hosted Postgres with a connection cap (Supabase, Phase 6). As
each module moves in (Phase 2), its `db._ensure_engine` delegates here;
`get_session` keeps the services' exact commit/rollback semantics.
"""

from __future__ import annotations

from collections.abc import AsyncIterator

from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from maiplot.core.settings import get_core_settings

_engine: AsyncEngine | None = None
_sessionmaker: async_sessionmaker[AsyncSession] | None = None


def get_sessionmaker() -> async_sessionmaker[AsyncSession]:
    """Created on first use, so importing a module never needs a database."""
    global _engine, _sessionmaker
    if _sessionmaker is None:
        _engine = create_async_engine(get_core_settings().database_url, pool_pre_ping=True)
        _sessionmaker = async_sessionmaker(_engine, expire_on_commit=False, class_=AsyncSession)
    return _sessionmaker


async def get_session() -> AsyncIterator[AsyncSession]:
    """FastAPI dependency — one session per request, committed on success."""
    async with get_sessionmaker()() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise


async def dispose_engine() -> None:
    """Close the pool and forget the engine (tests, and clean worker shutdown)."""
    global _engine, _sessionmaker
    if _engine is not None:
        await _engine.dispose()
    _engine = None
    _sessionmaker = None
