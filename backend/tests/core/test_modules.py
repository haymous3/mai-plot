"""Module registry: which modules exist, which are enabled, and their specs."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest

from maiplot.core.modules import (
    MIGRATION_ORDER,
    ModuleSpec,
    available_modules,
    load_specs,
    parse_enabled_modules,
)

# Signature of the `fake_modules` fixture (tests/conftest.py). Test modules are
# imported in importlib mode, so they cannot import the conftest directly.
MakeModule = Callable[[str, str, dict[str, str]], Path]

_AUTH_SPEC = """
    from maiplot.core.modules import ModuleSpec

    SPEC = ModuleSpec(name="auth", package="fakemods.auth", app="fakemods.auth.main:app")
"""


def test_migration_order_is_the_migrate_all_order() -> None:
    assert MIGRATION_ORDER == (
        "auth",
        "realtor",
        "listing",
        "document",
        "loan",
        "transaction",
        "notification",
        "analytics",
    )


@pytest.mark.parametrize("raw", ["all", "", " ALL "])
def test_all_means_every_available_module_in_migration_order(raw: str) -> None:
    assert parse_enabled_modules(raw, ("listing", "auth")) == ("auth", "listing")


def test_explicit_list_is_ordered_and_deduped() -> None:
    assert parse_enabled_modules("listing, auth,listing", ("auth", "listing")) == (
        "auth",
        "listing",
    )


def test_unknown_name_fails_and_lists_valid_names() -> None:
    with pytest.raises(ValueError, match="listings") as excinfo:
        parse_enabled_modules("auth,listings", ("auth", "listing"))
    for name in MIGRATION_ORDER:
        assert name in str(excinfo.value)


def test_known_but_not_installed_fails() -> None:
    with pytest.raises(ValueError, match="not installed"):
        parse_enabled_modules("loan", ("auth",))


def test_available_modules_finds_only_present_packages(fake_modules: MakeModule) -> None:
    fake_modules("fakemods", "auth", {"module.py": _AUTH_SPEC})
    assert available_modules("fakemods") == ("auth",)


def test_available_modules_with_missing_root_is_empty() -> None:
    assert available_modules("no_such_root_package") == ()


def test_load_specs_returns_spec(fake_modules: MakeModule) -> None:
    fake_modules("fakemods", "auth", {"module.py": _AUTH_SPEC})
    (spec,) = load_specs(["auth"], "fakemods")
    assert spec.name == "auth"
    assert spec.service_name == "auth-service"
    assert spec.queue == "auth-service"


def test_load_specs_rejects_a_spec_with_the_wrong_name(fake_modules: MakeModule) -> None:
    fake_modules(
        "fakemods",
        "auth",
        {
            "module.py": """
                from maiplot.core.modules import ModuleSpec

                SPEC = ModuleSpec(name="other", package="fakemods.auth", app="x:y")
            """
        },
    )
    with pytest.raises(ValueError, match="SPEC.name"):
        load_specs(["auth"], "fakemods")


def test_load_specs_rejects_a_spec_with_the_wrong_package(fake_modules: MakeModule) -> None:
    fake_modules(
        "fakemods",
        "auth",
        {
            "module.py": """
                from maiplot.core.modules import ModuleSpec

                SPEC = ModuleSpec(name="auth", package="elsewhere.auth", app="x:y")
            """
        },
    )
    with pytest.raises(ValueError, match="SPEC.package"):
        load_specs(["auth"], "fakemods")


def test_spec_is_immutable() -> None:
    spec = ModuleSpec(name="auth", package="maiplot.auth", app="maiplot.auth.main:app")
    with pytest.raises(AttributeError):
        spec.name = "other"  # type: ignore[misc]
