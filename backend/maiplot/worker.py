"""Celery entrypoint for the monolith's worker and scheduler.

    celery -A maiplot.worker worker     # consumes every enabled module's queue
    celery -A maiplot.worker beat       # one merged schedule

ENABLED_MODULES picks the modules, so `ENABLED_MODULES=notification celery -A
maiplot.worker worker` is the old notification worker again (split mode).
"""

from __future__ import annotations

import sentry_sdk
from sentry_sdk.integrations.celery import CeleryIntegration

from maiplot.core.celery import celery_app, configure_celery
from maiplot.core.modules import available_modules, load_specs, parse_enabled_modules
from maiplot.core.settings import get_core_settings

configure_celery(
    load_specs(parse_enabled_modules(get_core_settings().enabled_modules, available_modules()))
)

# Report Celery task failures to Sentry (review.md O8). No-op when SENTRY_DSN
# is unset, so local/CI runs are unaffected.
sentry_sdk.init(integrations=[CeleryIntegration()])

__all__ = ["celery_app"]
