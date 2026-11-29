"""The module registry: which modules exist, which are enabled, what each one is.

A module is a package `maiplot.<name>` with a `module.py` that exposes
`SPEC = ModuleSpec(...)`. Core never imports a module statically; it finds
and loads them by name, so a process can run any subset of them.
"""

from __future__ import annotations

import importlib
import importlib.util
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

# Copied from scripts/migrate-all.sh, which has run migrations in this order on
# every environment: auth first (everything references users), and transaction
# after realtor + loan because its first migration adds the foreign keys from
# inspections and loans to transactions.
MIGRATION_ORDER: tuple[str, ...] = (
    "auth",
    "realtor",
    "listing",
    "document",
    "loan",
    "transaction",
    "notification",
    "analytics",
)

BeatSchedule = dict[str, dict[str, Any]]


@dataclass(frozen=True)
class ModuleSpec:
    """Everything the monolith needs to know to serve, run and migrate a module."""

    name: str
    package: str
    # "pkg.module:attribute" of the module's own FastAPI app.
    app: str
    task_modules: tuple[str, ...] = ()
    beat_schedule: Callable[[], BeatSchedule] | None = None
    alembic_ini: Path | None = None

    @property
    def service_name(self) -> str:
        """The microservice this module used to be."""
        return f"{self.name}-service"

    @property
    def queue(self) -> str:
        """Unchanged from the microservices, so queued tasks keep reaching it."""
        return self.service_name


def available_modules(root: str = "maiplot") -> tuple[str, ...]:
    """Known modules whose package is present, in MIGRATION_ORDER."""
    present = []
    for name in MIGRATION_ORDER:
        try:
            found = importlib.util.find_spec(f"{root}.{name}.module")
        except ModuleNotFoundError:
            found = None
        if found is not None:
            present.append(name)
    return tuple(present)


def parse_enabled_modules(raw: str, available: Sequence[str]) -> tuple[str, ...]:
    """Turn ENABLED_MODULES into module names, in MIGRATION_ORDER.

    "all" (or empty) means every available module. A name that is not a known
    module, or a known module that is not installed, is refused, never skipped:
    a typo must stop the process, not boot it with a module missing.
    """
    value = raw.strip().lower()
    if value in ("", "all"):
        requested = set(available)
    else:
        requested = {part.strip() for part in value.split(",") if part.strip()}

    unknown = sorted(requested - set(MIGRATION_ORDER))
    if unknown:
        raise ValueError(
            f"ENABLED_MODULES names unknown module(s) {unknown}; "
            f"valid modules are: {', '.join(MIGRATION_ORDER)}"
        )
    missing = sorted(requested - set(available))
    if missing:
        raise ValueError(f"ENABLED_MODULES names module(s) {missing} that are not installed")
    return tuple(name for name in MIGRATION_ORDER if name in requested)


def load_specs(names: Sequence[str], root: str = "maiplot") -> tuple[ModuleSpec, ...]:
    """Import each module's `module.py` and return its SPEC, checked for identity."""
    specs = []
    for name in names:
        module = importlib.import_module(f"{root}.{name}.module")
        spec = module.SPEC
        if not isinstance(spec, ModuleSpec):
            raise ValueError(f"{root}.{name}.module.SPEC is not a ModuleSpec")
        if spec.name != name:
            raise ValueError(f"{root}.{name}.module SPEC.name is {spec.name!r}, expected {name!r}")
        if spec.package != f"{root}.{name}":
            raise ValueError(
                f"{root}.{name}.module SPEC.package is {spec.package!r}, "
                f"expected {root}.{name!r}"
            )
        specs.append(spec)
    return tuple(specs)


def import_string(path: str) -> Any:
    """Resolve "pkg.module:attribute"."""
    module_path, _, attribute = path.partition(":")
    if not attribute:
        raise ValueError(f"{path!r} is not in 'module:attribute' form")
    return getattr(importlib.import_module(module_path), attribute)
