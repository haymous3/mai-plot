"""Run every enabled module's Alembic history, in MIGRATION_ORDER.

    python -m maiplot.migrate                          # every module
    ENABLED_MODULES=realtor python -m maiplot.migrate  # one module

Each module keeps its own history and its own `alembic_version_<service>`
table, exactly as when it was a service, so an existing database upgrades
with nothing re-stamped. DATABASE_URL is read by each module's env.py.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence

from alembic import command
from alembic.config import Config

from maiplot.core.modules import (
    MIGRATION_ORDER,
    ModuleSpec,
    available_modules,
    load_specs,
    parse_enabled_modules,
)
from maiplot.core.settings import get_core_settings

Upgrade = Callable[[Config, str], None]


def _order(spec: ModuleSpec) -> int:
    return (
        MIGRATION_ORDER.index(spec.name) if spec.name in MIGRATION_ORDER else len(MIGRATION_ORDER)
    )


def run_migrations(specs: Sequence[ModuleSpec], upgrade: Upgrade | None = None) -> list[str]:
    """Upgrade each module with migrations to head; returns the names migrated, in order."""
    do_upgrade = upgrade or command.upgrade
    migrated = []
    # Sorted here, not trusted from the caller: on a fresh database the order
    # is what makes cross-module foreign keys succeed.
    for spec in sorted(specs, key=_order):
        if spec.alembic_ini is None:
            continue
        cfg = Config(str(spec.alembic_ini))
        # Services ran alembic from their own directory; anchoring
        # script_location to the ini makes the working directory irrelevant.
        cfg.set_main_option("script_location", str(spec.alembic_ini.parent / "migrations"))
        do_upgrade(cfg, "head")
        migrated.append(spec.name)
    return migrated


def main() -> None:
    names = parse_enabled_modules(get_core_settings().enabled_modules, available_modules())
    for name in run_migrations(load_specs(names)):
        print(f"==> migrated {name}")


if __name__ == "__main__":
    main()
