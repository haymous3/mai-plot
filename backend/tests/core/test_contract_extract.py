"""Contract extraction: the routes and Celery tasks a service/module exposes."""

from __future__ import annotations

import json

from celery import Celery
from fastapi import FastAPI

from maiplot.core.contract import CORE_PATHS, extract_celery, extract_routes

_PACKAGE, _, _LEAF = __name__.rpartition(".")


def list_items() -> list[str]:
    return []


def create_item() -> dict[str, str]:
    return {}


def health() -> dict[str, str]:
    return {"status": "ok"}


def test_core_paths() -> None:
    assert CORE_PATHS == frozenset(
        {"/health", "/openapi.json", "/docs", "/docs/oauth2-redirect", "/redoc"}
    )


def test_extract_routes_skips_core_paths_and_strips_package() -> None:
    assert _PACKAGE, "test module must live in a package for this test to mean anything"
    app = FastAPI()
    app.get("/health")(health)
    app.post("/items")(create_item)
    app.get("/items")(list_items)

    assert extract_routes(app, _PACKAGE) == [
        {"methods": ["GET"], "path": "/items", "endpoint": f"{_LEAF}.list_items"},
        {"methods": ["POST"], "path": "/items", "endpoint": f"{_LEAF}.create_item"},
    ]


def test_extract_celery_lists_only_package_tasks_and_beat() -> None:
    app = Celery("t")

    @app.task(name="x.y")  # type: ignore[untyped-decorator]
    def do() -> None:
        return None

    # A task whose code lives outside the package must not be reported.
    app.task(name="other.z")(json.dumps)
    app.conf.beat_schedule = {"e": {"task": "x.y", "schedule": 60.0}}

    assert extract_celery(app, _PACKAGE) == {
        "tasks": ["x.y"],
        "beat": {"e": {"task": "x.y", "schedule": "60.0"}},
    }
