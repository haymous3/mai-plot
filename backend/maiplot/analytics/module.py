"""analytics: admin audit-log reads (formerly analytics-service). No Celery tasks."""

from __future__ import annotations

from pathlib import Path

from maiplot.core.modules import ModuleSpec

SPEC = ModuleSpec(
    name="analytics",
    package="maiplot.analytics",
    app="maiplot.analytics.main:app",
    alembic_ini=Path(__file__).parent / "alembic.ini",
)
