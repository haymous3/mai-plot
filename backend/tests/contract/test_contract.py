"""Guard rails: every moved module exposes exactly what its microservice did.

The snapshots in ./snapshots were recorded from services/ at tag
microservices-v1 (scripts/snapshot_contract.py). The per-module tests are
parametrized over the modules present in maiplot/, so they switch on one by
one as Phase 2 moves each service in, and CI stays green in between.
"""

from __future__ import annotations

import json
import re
from functools import cache
from pathlib import Path
from typing import Any

import pytest
from starlette.routing import compile_path

from maiplot.core.celery import celery_app, configure_celery
from maiplot.core.contract import extract_celery, extract_routes
from maiplot.core.modules import MIGRATION_ORDER, available_modules, import_string, load_specs
from maiplot.main import create_app

SNAPSHOTS = Path(__file__).parent / "snapshots"
MODULES = available_modules()
_SAMPLE_UUID = "00000000-0000-4000-8000-000000000000"
_PARAM = re.compile(r"\{(\w+)(?::(\w+))?\}")


@cache
def _snapshot(name: str) -> dict[str, Any]:
    data: dict[str, Any] = json.loads((SNAPSHOTS / f"{name}-service.json").read_text("utf-8"))
    return data


def _sample(path: str) -> str:
    """A concrete request path that the route template `path` matches."""
    return _PARAM.sub(lambda m: "1" if m.group(2) == "int" else _SAMPLE_UUID, path)


def test_sample_paths() -> None:
    assert _sample("/a/{id}/b/{n:int}/c/{p:path}") == f"/a/{_SAMPLE_UUID}/b/1/c/{_SAMPLE_UUID}"


def test_snapshots_cover_exactly_the_known_modules() -> None:
    assert {p.stem for p in SNAPSHOTS.glob("*.json")} == {f"{n}-service" for n in MIGRATION_ORDER}
    # The route decorators across services/ minus the eight /health ones: 131 at
    # microservices-v1, +1 from #270 (GET /listings/media/{media_id}), merged
    # into main during the freeze and pulled in before listing moves.
    assert sum(len(_snapshot(n)["routes"]) for n in MIGRATION_ORDER) == 132


def test_no_route_is_claimed_by_an_earlier_module() -> None:
    """The dispatcher gives a request to the FIRST module (MIGRATION_ORDER)
    whose route matches. Prove from the snapshots alone that no service's
    route would be captured by another service's route template first."""
    templates = [
        (name, method, compile_path(route["path"])[0], route["path"])
        for name in MIGRATION_ORDER
        for route in _snapshot(name)["routes"]
        for method in route["methods"]
    ]
    clashes = []
    for owner in MIGRATION_ORDER:
        for route in _snapshot(owner)["routes"]:
            sample = _sample(route["path"])
            for method in route["methods"]:
                for name, other_method, regex, template in templates:
                    if name == owner:
                        break  # reached the owner first: it wins
                    if other_method == method and regex.match(sample):
                        clashes.append(f"{method} {route['path']} ({owner}) -> {template} ({name})")
                        break
    assert clashes == []


def test_task_names_unique_across_services() -> None:
    """The monolith has ONE Celery registry, which silently keeps only the last
    task registered under a name. As separate services, two could share a name
    without harm; as modules, one of them would vanish. Prove none do."""
    owners: dict[str, list[str]] = {}
    for name in MIGRATION_ORDER:
        celery = _snapshot(name)["celery"]
        for task in celery["tasks"] if celery else []:
            owners.setdefault(task, []).append(name)
    assert {task: names for task, names in owners.items() if len(names) > 1} == {}
    assert len(owners) == 20


@pytest.mark.parametrize("name", MODULES)
def test_routes_match_snapshot(name: str) -> None:
    (spec,) = load_specs([name])
    assert extract_routes(import_string(spec.app), spec.package) == _snapshot(name)["routes"]


@pytest.mark.parametrize("name", MODULES)
def test_tasks_and_queue_match_snapshot(name: str) -> None:
    (spec,) = load_specs([name])
    expected = _snapshot(name)["celery"]
    if expected is None:
        assert spec.task_modules == ()
        return
    configure_celery([spec])
    assert extract_celery(celery_app, spec.package) == {
        "tasks": expected["tasks"],
        "beat": expected["beat"],
    }
    for task_name in expected["tasks"]:
        routed = celery_app.amqp.router.route({}, task_name)
        assert routed["queue"].name == expected["queue"], task_name


@pytest.mark.parametrize("name", MODULES)
def test_enabled_modules_env_boots_only_that_module(
    name: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Split mode, the way the image runs it: ENABLED_MODULES=<name>."""
    from maiplot.core import settings

    monkeypatch.setenv("ENABLED_MODULES", name)
    settings.get_core_settings.cache_clear()
    try:
        assert create_app().modules == (name,)
    finally:
        settings.get_core_settings.cache_clear()


def test_dispatcher_sends_every_snapshot_route_to_its_module() -> None:
    app = create_app()
    misrouted = [
        f"{method} {route['path']}: expected {name}, got {owner}"
        for name in app.modules
        for route in _snapshot(name)["routes"]
        for method in route["methods"]
        if (owner := app.owner_of(method, _sample(route["path"]))) != name
    ]
    assert misrouted == []
