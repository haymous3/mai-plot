"""Telemetry: process-wide providers are set up ONCE (the first name wins), and
every module app is still instrumented.

Eight services each calling the old setup_telemetry() in one process would
have labelled every span with whichever module happened to load first, and
OTel refuses to replace a provider anyway.
"""

from __future__ import annotations

from typing import Any

import pytest
from fastapi import FastAPI
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from opentelemetry.sdk.trace import TracerProvider

from maiplot.core import telemetry


@pytest.fixture
def recorder(monkeypatch: pytest.MonkeyPatch) -> dict[str, list[Any]]:
    calls: dict[str, list[Any]] = {"providers": [], "instrumented": []}

    def fake_install(service_name: str) -> TracerProvider:
        calls["providers"].append(service_name)
        return TracerProvider()

    def fake_instrument(app: FastAPI, **_: Any) -> None:
        calls["instrumented"].append(app)

    monkeypatch.delenv("OTEL_SDK_DISABLED", raising=False)
    monkeypatch.setattr(telemetry, "_tracer_provider", None)
    monkeypatch.setattr(telemetry, "_install_providers", fake_install)
    monkeypatch.setattr(telemetry, "_instrument_optional", lambda *a, **k: None)
    monkeypatch.setattr(telemetry, "configure_stdout_logging", lambda: None)
    monkeypatch.setattr(FastAPIInstrumentor, "instrument_app", staticmethod(fake_instrument))
    return calls


def test_providers_installed_once_with_first_name(recorder: dict[str, list[Any]]) -> None:
    telemetry.configure_telemetry("maiplot-api")
    telemetry.setup_telemetry("listing-service", FastAPI())
    telemetry.configure_telemetry("auth-service")
    assert recorder["providers"] == ["maiplot-api"]


def test_every_app_is_instrumented(recorder: dict[str, list[Any]]) -> None:
    first, second = FastAPI(), FastAPI()
    telemetry.setup_telemetry("listing-service", first)
    telemetry.setup_telemetry("auth-service", second)
    assert recorder["instrumented"] == [first, second]
    assert recorder["providers"] == ["listing-service"]


def test_disabled_sdk_is_noop(
    recorder: dict[str, list[Any]], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OTEL_SDK_DISABLED", "true")
    telemetry.setup_telemetry("listing-service", FastAPI())
    assert recorder == {"providers": [], "instrumented": []}
