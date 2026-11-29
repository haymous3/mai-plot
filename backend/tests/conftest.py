"""Shared fixtures for the backend test suite.

`fake_modules` builds throwaway module packages on disk, so the registry,
dispatcher, Celery and migrate code can be exercised against real imports
before any service has been moved into `maiplot/` (Phase 2).
"""

from __future__ import annotations

import importlib
import os
import sys
import textwrap
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

# The workspace-root conftest does this too, but only when pytest's rootdir is
# the repo root; set it here as well so `pytest` from backend/ never spawns
# OTLP exporter threads aimed at a collector that is not running.
os.environ.setdefault("OTEL_SDK_DISABLED", "true")

MakeModule = Callable[[str, str, dict[str, str]], Path]


@pytest.fixture
def fake_modules(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[MakeModule]:
    """Factory: make(root, name, {relative_path: source}) -> package dir.

    Writes `<tmp>/<root>/<name>/...`, puts `<tmp>` on sys.path, and on teardown
    forgets every `<root>*` module so the next test starts clean.
    """
    roots: set[str] = set()
    monkeypatch.syspath_prepend(str(tmp_path))

    def make(root: str, name: str, files: dict[str, str]) -> Path:
        root_dir = tmp_path / root
        package = root_dir / name
        package.mkdir(parents=True, exist_ok=True)
        (root_dir / "__init__.py").touch()
        (package / "__init__.py").touch()
        for relative, source in files.items():
            target = package / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(textwrap.dedent(source), encoding="utf-8")
        roots.add(root)
        importlib.invalidate_caches()
        return package

    yield make

    for module_name in list(sys.modules):
        if any(module_name == r or module_name.startswith(r + ".") for r in roots):
            del sys.modules[module_name]
