"""The move tool's import rewrite: app.* -> maiplot.<name>.* without touching
Celery task names or unrelated words."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import ModuleType

import pytest

_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "move_module.py"


@pytest.fixture(scope="module")
def tool() -> ModuleType:
    spec = importlib.util.spec_from_file_location("move_module", _SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _rewrite(tool: ModuleType, text: str, keep: frozenset[str] = frozenset()) -> str:
    result: str = tool.rewrite_source(text, "listing", keep)
    return result


def test_rewrites_from_and_import_forms(tool: ModuleType) -> None:
    source = (
        "from app.config import get_settings\n"
        "from app import db\n"
        "import app.services.feed\n"
        "    from app.main import app\n"
    )
    assert _rewrite(tool, source) == (
        "from maiplot.listing.config import get_settings\n"
        "from maiplot.listing import db\n"
        "import maiplot.listing.services.feed\n"
        "    from maiplot.listing.main import app\n"
    )


def test_rewrites_patch_target_strings(tool: ModuleType) -> None:
    source = (
        'with patch("app.services.feed.get_with_fallback") as m:\n'
        "    monkeypatch.setattr('app.db._engine', None)\n"
        'APP = "app.main:app"\n'
    )
    assert _rewrite(tool, source) == (
        'with patch("maiplot.listing.services.feed.get_with_fallback") as m:\n'
        "    monkeypatch.setattr('maiplot.listing.db._engine', None)\n"
        'APP = "maiplot.listing.main:app"\n'
    )


def test_keeps_celery_task_names(tool: ModuleType) -> None:
    keep = frozenset({"app.tasks.listing_expiry.run_listing_expiry"})
    source = (
        '@celery_app.task(name="app.tasks.listing_expiry.run_listing_expiry")\n'
        'celery.send_task("app.tasks.listing_expiry.run_listing_expiry", queue="x")\n'
        'include=["app.tasks.listing_expiry"]\n'
    )
    assert _rewrite(tool, source, keep) == (
        '@celery_app.task(name="app.tasks.listing_expiry.run_listing_expiry")\n'
        'celery.send_task("app.tasks.listing_expiry.run_listing_expiry", queue="x")\n'
        'include=["maiplot.listing.tasks.listing_expiry"]\n'
    )


def test_leaves_unrelated_words(tool: ModuleType) -> None:
    source = (
        'msg = "application started"\n'
        'url = "webapp.example"\n'
        "request.app.state.x = 1\n"
        "app.include_router(router)\n"
        "from apps import thing\n"
        "import appdirs\n"
        'f"app.tasks.{name}"\n'
    )
    assert _rewrite(tool, source) == source


def test_telemetry_points_at_core(tool: ModuleType) -> None:
    source = "from app.telemetry import setup_telemetry\n"
    assert _rewrite(tool, source) == "from maiplot.core.telemetry import setup_telemetry\n"


def test_idempotent(tool: ModuleType) -> None:
    source = 'from app.config import x\npatch("app.db.y")\n'
    once = _rewrite(tool, source)
    assert _rewrite(tool, once) == once


def test_leftovers_flag_what_needs_a_human(tool: ModuleType) -> None:
    source = 'import app\nkey = f"app.tasks.{name}"\nok = "application"\n'
    leftovers: list[tuple[int, str]] = tool.leftovers(source, frozenset())
    assert [line for line, _ in leftovers] == [1, 2]
