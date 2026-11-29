"""One Celery app for every module, each task still on its old queue.

Queue names are part of the contract: tasks already sitting in Redis and every
cross-module send_task(queue="notification-service") depend on them.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest

from maiplot.core.celery import FALLBACK_QUEUE, celery_app, configure_celery
from maiplot.core.modules import ModuleSpec

MakeModule = Callable[[str, str, dict[str, str]], Path]


def _tasks_source(task_name: str) -> str:
    return f"""
        from maiplot.core.celery import celery_app

        @celery_app.task(name="{task_name}")
        def do() -> None:
            return None
    """


def _spec(name: str, beat: dict[str, dict[str, object]] | None = None) -> ModuleSpec:
    return ModuleSpec(
        name=name,
        package=f"fakecel.{name}",
        app=f"fakecel.{name}.main:app",
        task_modules=(f"fakecel.{name}.tasks",),
        beat_schedule=(lambda: dict(beat)) if beat is not None else None,
    )


@pytest.fixture
def alpha_beta(fake_modules: MakeModule) -> tuple[ModuleSpec, ModuleSpec]:
    fake_modules("fakecel", "alpha", {"tasks.py": _tasks_source("alpha.do")})
    fake_modules("fakecel", "beta", {"tasks.py": _tasks_source("beta.do")})
    alpha = _spec("alpha", {"alpha-every-minute": {"task": "alpha.do", "schedule": 60.0}})
    beta = _spec("beta", {"beta-hourly": {"task": "beta.do", "schedule": 3600.0}})
    return alpha, beta


def _queue_for(task_name: str) -> str:
    routed = celery_app.amqp.router.route({}, task_name)
    return str(routed["queue"].name)


def _queue_names() -> set[str]:
    return {queue.name for queue in celery_app.conf.task_queues}


def test_shared_conf_matches_the_services() -> None:
    conf = celery_app.conf
    assert conf.task_default_queue == FALLBACK_QUEUE == "maiplot"
    assert conf.task_acks_late is True
    assert conf.task_reject_on_worker_lost is True
    assert conf.worker_concurrency == 2
    assert conf.worker_max_tasks_per_child == 200
    assert conf.timezone == "UTC"


def test_task_routes_to_module_queue(alpha_beta: tuple[ModuleSpec, ModuleSpec]) -> None:
    configure_celery(alpha_beta)
    assert _queue_for("alpha.do") == "alpha-service"
    assert _queue_for("beta.do") == "beta-service"


def test_worker_consumes_module_queues_and_fallback(
    alpha_beta: tuple[ModuleSpec, ModuleSpec],
) -> None:
    configure_celery(alpha_beta)
    assert _queue_names() == {"alpha-service", "beta-service", "maiplot"}


def test_unrouted_task_goes_to_fallback_queue(alpha_beta: tuple[ModuleSpec, ModuleSpec]) -> None:
    configure_celery(alpha_beta)
    assert _queue_for("never.registered") == "maiplot"


def test_beat_schedules_merge(alpha_beta: tuple[ModuleSpec, ModuleSpec]) -> None:
    configure_celery(alpha_beta)
    assert celery_app.conf.beat_schedule == {
        "alpha-every-minute": {"task": "alpha.do", "schedule": 60.0},
        "beta-hourly": {"task": "beta.do", "schedule": 3600.0},
    }


def test_duplicate_beat_entry_refused(alpha_beta: tuple[ModuleSpec, ModuleSpec]) -> None:
    alpha, _ = alpha_beta
    clash = _spec("beta", {"alpha-every-minute": {"task": "beta.do", "schedule": 1.0}})
    with pytest.raises(ValueError, match=r"alpha-every-minute.*'alpha'.*'beta'"):
        configure_celery([alpha, clash])


def test_reconfigure_replaces_not_appends(alpha_beta: tuple[ModuleSpec, ModuleSpec]) -> None:
    alpha, _ = alpha_beta
    configure_celery(alpha_beta)
    configure_celery([alpha])
    assert _queue_names() == {"alpha-service", "maiplot"}
    assert list(celery_app.conf.beat_schedule) == ["alpha-every-minute"]
    assert _queue_for("beta.do") == "maiplot"


def test_worker_entrypoint_imports() -> None:
    from maiplot import worker

    assert worker.celery_app is celery_app
