"""python -m maiplot.migrate: every module's own Alembic history, in the order
scripts/migrate-all.sh has always used (transaction after realtor + loan)."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest
from alembic.config import Config

from maiplot import migrate
from maiplot.core.modules import available_modules, load_specs

MakeModule = Callable[[str, str, dict[str, str]], Path]


def _files(name: str, with_migrations: bool) -> dict[str, str]:
    ini_line = 'alembic_ini=Path(__file__).parent / "alembic.ini"' if with_migrations else ""
    files = {
        "module.py": f"""
            from pathlib import Path

            from maiplot.core.modules import ModuleSpec

            SPEC = ModuleSpec(
                name="{name}", package="fakemig.{name}", app="x:y", {ini_line}
            )
        """
    }
    if with_migrations:
        files["alembic.ini"] = (
            f"[alembic]\nscript_location = migrations\nservice_name = {name}-service\n"
        )
    return files


@pytest.fixture
def recorder() -> tuple[list[tuple[str, str]], Callable[[Config, str], None]]:
    calls: list[tuple[str, str]] = []

    def upgrade(cfg: Config, revision: str) -> None:
        calls.append((str(cfg.get_main_option("script_location")), revision))

    return calls, upgrade


@pytest.fixture
def four_modules(fake_modules: MakeModule) -> dict[str, Path]:
    return {
        name: fake_modules("fakemig", name, _files(name, with_migrations=name != "analytics"))
        for name in ("transaction", "auth", "analytics", "realtor")
    }


def test_runs_in_migration_order_and_skips_modules_without_migrations(
    four_modules: dict[str, Path],
    recorder: tuple[list[tuple[str, str]], Callable[[Config, str], None]],
) -> None:
    calls, upgrade = recorder
    # Deliberately out of order: run_migrations must not trust its caller.
    specs = load_specs(["transaction", "analytics", "auth", "realtor"], "fakemig")
    assert migrate.run_migrations(specs, upgrade=upgrade) == ["auth", "realtor", "transaction"]
    assert [revision for _, revision in calls] == ["head", "head", "head"]


def test_script_location_is_absolute(
    four_modules: dict[str, Path],
    recorder: tuple[list[tuple[str, str]], Callable[[Config, str], None]],
) -> None:
    calls, upgrade = recorder
    migrate.run_migrations(load_specs(["auth"], "fakemig"), upgrade=upgrade)
    ((location, _),) = calls
    assert Path(location).is_absolute()
    assert Path(location) == four_modules["auth"] / "migrations"


def test_main_migrates_every_installed_module(monkeypatch: pytest.MonkeyPatch) -> None:
    """With the default ENABLED_MODULES=all, main() upgrades every installed
    module that has migrations, in MIGRATION_ORDER (grows as modules move in)."""
    migrated: list[str] = []

    def fake_upgrade(cfg: Config, revision: str) -> None:
        migrated.append(Path(str(cfg.get_main_option("script_location"))).parent.name)

    monkeypatch.setattr("alembic.command.upgrade", fake_upgrade)
    migrate.main()
    expected = [s.name for s in load_specs(available_modules()) if s.alembic_ini is not None]
    assert migrated == expected
