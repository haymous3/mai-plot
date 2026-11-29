"""The monolith's ASGI app.

    uvicorn --factory maiplot.main:create_app --host 0.0.0.0 --port 8000

Serves every module named by ENABLED_MODULES ("all" by default) behind one
ModuleDispatcher. `ENABLED_MODULES=listing` turns the same image back into
the listing microservice (split mode).
"""

from __future__ import annotations

import logging
from collections.abc import Sequence

from fastapi import FastAPI

from maiplot.core.celery import configure_celery
from maiplot.core.dispatch import ModuleDispatcher
from maiplot.core.modules import available_modules, import_string, load_specs, parse_enabled_modules
from maiplot.core.settings import get_core_settings
from maiplot.core.telemetry import configure_telemetry

SERVICE_NAME = "maiplot-api"

logger = logging.getLogger("maiplot.main")


def create_app(enabled: Sequence[str] | None = None, root: str = "maiplot") -> ModuleDispatcher:
    # Before any module app is imported: the first configure call names the
    # process's telemetry, and each module's own setup_telemetry() then only
    # instruments its app.
    configure_telemetry(SERVICE_NAME)

    raw = ",".join(enabled) if enabled is not None else get_core_settings().enabled_modules
    specs = load_specs(parse_enabled_modules(raw, available_modules(root)), root)
    # The API process enqueues tasks too (`.delay()` relies on task routes).
    configure_celery(specs)

    apps: list[tuple[str, FastAPI]] = [(spec.name, import_string(spec.app)) for spec in specs]
    dispatcher = ModuleDispatcher(apps, service=SERVICE_NAME)
    logger.info("maiplot.modules.loaded", extra={"modules": list(dispatcher.modules)})
    return dispatcher
