"""The public contract of a service or module: its routes and its Celery tasks.

Used twice: by scripts/snapshot_contract.py to record what each microservice
exposed (tests/contract/snapshots/), and by the contract tests to prove each
moved module still exposes exactly that.
"""

from __future__ import annotations

from typing import TypedDict

from celery import Celery
from fastapi import FastAPI
from fastapi.routing import APIRoute

# Paths the monolith answers itself. Every service had its own copy of these,
# so they are not part of any module's contract.
CORE_PATHS = frozenset({"/health", "/openapi.json", "/docs", "/docs/oauth2-redirect", "/redoc"})


class RouteRecord(TypedDict):
    methods: list[str]
    path: str
    # Handler location relative to the package, e.g. "routes.listings.get_listing",
    # so a moved module can be compared with the service it came from.
    endpoint: str


class BeatRecord(TypedDict):
    task: str
    schedule: str


class CeleryRecord(TypedDict):
    tasks: list[str]
    beat: dict[str, BeatRecord]


def _relative(module: str, package: str) -> str:
    return module.removeprefix(package + ".")


def extract_routes(app: FastAPI, package: str) -> list[RouteRecord]:
    records: list[RouteRecord] = [
        {
            "methods": sorted(route.methods),
            "path": route.path,
            "endpoint": _relative(route.endpoint.__module__, package)
            + "."
            + route.endpoint.__name__,
        }
        for route in app.routes
        if isinstance(route, APIRoute) and route.path not in CORE_PATHS
    ]
    return sorted(records, key=lambda r: (r["path"], r["methods"]))


def extract_celery(celery_app: Celery, package: str) -> CeleryRecord:
    tasks = sorted(
        name
        for name, task in celery_app.tasks.items()
        if type(task).__module__.startswith(package + ".")
    )
    beat: dict[str, BeatRecord] = {
        entry: {"task": str(config["task"]), "schedule": str(config["schedule"])}
        for entry, config in (celery_app.conf.beat_schedule or {}).items()
    }
    return {"tasks": tasks, "beat": beat}
