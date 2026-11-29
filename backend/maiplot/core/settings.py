"""Process-wide settings for the monolith's shared plumbing.

Every name and default matches the services' own `Settings` classes, so the
environment a service was deployed with carries over unchanged. Each module
keeps its own settings class for everything else.
"""

from __future__ import annotations

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class CoreSettings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", case_sensitive=False)

    # Comma-separated module names, or "all". Decides which routers this process
    # serves and which Celery queues it consumes (the split-ready seam).
    enabled_modules: str = "all"

    database_url: str = "postgresql+asyncpg://maiplot:change-me-local@localhost:5432/maiplot"
    celery_broker_url: str = "redis://localhost:6379/1"
    celery_result_backend: str = "redis://localhost:6379/1"
    # SCRUM-249: never let Celery size the pool from os.cpu_count().
    celery_worker_concurrency: int = 2


@lru_cache(maxsize=1)
def get_core_settings() -> CoreSettings:
    return CoreSettings()
