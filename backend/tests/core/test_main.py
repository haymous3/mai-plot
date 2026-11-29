"""create_app(): serve exactly the enabled modules behind one dispatcher."""

from __future__ import annotations

import logging
from collections.abc import Callable
from pathlib import Path

import httpx
import pytest

from maiplot.main import create_app

MakeModule = Callable[[str, str, dict[str, str]], Path]


def _module_files(name: str) -> dict[str, str]:
    return {
        "module.py": f"""
            from maiplot.core.modules import ModuleSpec

            SPEC = ModuleSpec(
                name="{name}", package="fakeapp.{name}", app="fakeapp.{name}.main:app"
            )
        """,
        "main.py": f"""
            from fastapi import FastAPI

            app = FastAPI()

            @app.get("/{name}/ping")
            async def ping() -> dict[str, str]:
                return {{"module": "{name}"}}
        """,
    }


@pytest.fixture
def two_modules(fake_modules: MakeModule) -> None:
    fake_modules("fakeapp", "auth", _module_files("auth"))
    fake_modules("fakeapp", "listing", _module_files("listing"))


async def _get(app: object, path: str) -> httpx.Response:
    transport = httpx.ASGITransport(app=app)  # type: ignore[arg-type]
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        return await client.get(path)


async def test_zero_modules_boots_with_health() -> None:
    app = create_app(root="fakeapp_nothing_here")
    response = await _get(app, "/health")
    assert response.status_code == 200
    assert response.json()["modules"] == []


@pytest.mark.usefixtures("two_modules")
async def test_all_serves_every_available_module() -> None:
    app = create_app(root="fakeapp")
    assert app.modules == ("auth", "listing")
    assert (await _get(app, "/listing/ping")).json() == {"module": "listing"}


@pytest.mark.usefixtures("two_modules")
async def test_boots_each_module_alone() -> None:
    app = create_app(["auth"], root="fakeapp")
    assert app.modules == ("auth",)
    assert (await _get(app, "/auth/ping")).json() == {"module": "auth"}
    assert (await _get(app, "/listing/ping")).status_code == 404


@pytest.mark.usefixtures("two_modules")
def test_enabled_modules_setting_is_honoured(monkeypatch: pytest.MonkeyPatch) -> None:
    from maiplot.core import settings

    monkeypatch.setenv("ENABLED_MODULES", "listing")
    settings.get_core_settings.cache_clear()
    try:
        assert create_app(root="fakeapp").modules == ("listing",)
    finally:
        settings.get_core_settings.cache_clear()


@pytest.mark.usefixtures("two_modules")
def test_loaded_modules_logged(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.INFO, logger="maiplot"):
        create_app(root="fakeapp")
    (record,) = [r for r in caplog.records if r.getMessage() == "maiplot.modules.loaded"]
    assert record.__dict__["modules"] == ["auth", "listing"]
