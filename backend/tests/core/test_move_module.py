"""The move tool's import rewrite: app.* -> maiplot.<name>.* without touching
Celery task names or unrelated words."""

from __future__ import annotations

import importlib.util
import json
import subprocess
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


def _demo_repo(tmp_path: Path, extra: dict[str, str] | None = None) -> None:
    """A throwaway git repo holding one small service, demo-service."""

    def git(*args: str) -> None:
        subprocess.run(["git", *args], cwd=tmp_path, check=True, capture_output=True)

    files = {
        "services/demo-service/app/__init__.py": "",
        "services/demo-service/app/main.py": (
            "from app.telemetry import setup_telemetry\nfrom app.config import x\n"
        ),
        "services/demo-service/app/telemetry.py": "def setup_telemetry() -> None: ...\n",
        "services/demo-service/migrations/env.py": "",
        "services/demo-service/alembic.ini": "[alembic]\n",
        "services/demo-service/tests/test_a.py": 'p = patch("app.config.x")\n',
        "services/demo-service/conftest.py": "",
        "services/demo-service/Dockerfile": "FROM scratch\n",
        "backend/maiplot/__init__.py": "",
        "backend/tests/contract/snapshots/demo-service.json": json.dumps({"celery": None}),
        **(extra or {}),
    }
    for relative, body in files.items():
        target = tmp_path / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(body, encoding="utf-8")
    git("init", "-q")
    git("config", "user.email", "test@example.invalid")
    git("config", "user.name", "test")
    git("add", "-A")
    git("commit", "-q", "-m", "init")


def test_main_moves_a_service_end_to_end(tool: ModuleType, tmp_path: Path) -> None:
    """A real run in a throwaway git repo (the first real run failed: `git rm`
    refused the telemetry.py that `git mv` had just staged)."""
    _demo_repo(tmp_path)

    tool.main("demo-service", "demo", repo=tmp_path)

    module = tmp_path / "backend" / "maiplot" / "demo"
    assert not (tmp_path / "services" / "demo-service").exists()
    assert not (module / "telemetry.py").exists()
    assert (module / "alembic.ini").exists()
    assert (module / "migrations" / "env.py").exists()
    assert (module / "main.py").read_text(encoding="utf-8").splitlines() == [
        "from maiplot.core.telemetry import setup_telemetry",
        "from maiplot.demo.config import x",
    ]
    test_file = tmp_path / "backend" / "tests" / "demo" / "test_a.py"
    assert 'patch("maiplot.demo.config.x")' in test_file.read_text(encoding="utf-8")


def test_main_drops_empty_test_package_markers(tool: ModuleType, tmp_path: Path) -> None:
    """Every service has tests/integration/__init__.py. Under backend/tests,
    pytest's importlib mode names a conftest inside such a package by its
    package path, so analytics' and notification's integration/conftest.py
    were BOTH `integration.conftest` and the second one failed collection."""
    _demo_repo(
        tmp_path,
        {
            "services/demo-service/tests/unit/__init__.py": "",
            "services/demo-service/tests/integration/__init__.py": "",
            "services/demo-service/tests/integration/conftest.py": "import pytest\n",
        },
    )

    tool.main("demo-service", "demo", repo=tmp_path)

    tests = tmp_path / "backend" / "tests" / "demo"
    assert sorted(p.relative_to(tests).as_posix() for p in tests.rglob("__init__.py")) == []
    assert (tests / "integration" / "conftest.py").exists()


def test_leftovers_flag_what_needs_a_human(tool: ModuleType) -> None:
    source = 'import app\nkey = f"app.tasks.{name}"\nok = "application"\n'
    leftovers: list[tuple[int, str]] = tool.leftovers(source, frozenset())
    assert [line for line, _ in leftovers] == [1, 2]
