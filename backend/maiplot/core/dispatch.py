"""ModuleDispatcher — one ASGI entry point in front of every module's own app.

Each module stays a complete FastAPI app, exactly as it was when it was a
microservice: its exception handlers, its middleware (auth's trace-id
middleware), its 405 and trailing-slash behaviour. The dispatcher only
decides WHICH module app answers a request, the job Kong's per-service
routing did before. That is why a module can still be run on its own.

Lifespan: on startup the dispatcher enters every module app's own lifespan
(its on_startup/on_shutdown hooks or `lifespan=`) in module order, and exits
them in reverse on shutdown, so no module's hooks are silently skipped.
"""

from __future__ import annotations

from collections.abc import Sequence
from contextlib import AsyncExitStack

from fastapi import FastAPI
from starlette.responses import JSONResponse
from starlette.routing import BaseRoute, Match
from starlette.types import Receive, Scope, Send

from maiplot.core.contract import CORE_PATHS


class DuplicateRouteError(RuntimeError):
    """Two modules declare the same method + path; the request would be ambiguous."""


class UnsupportedLifespanError(RuntimeError):
    """A module's lifespan yields state. Starlette would merge it into each
    request's scope; the dispatcher does not, so it fails startup instead."""


def _route_methods(route: BaseRoute) -> set[str]:
    methods = getattr(route, "methods", None)
    return set(methods) if methods else set()


class ModuleDispatcher:
    def __init__(self, apps: Sequence[tuple[str, FastAPI]], service: str = "maiplot-api") -> None:
        self._service = service
        self._modules = tuple(name for name, _ in apps)
        self._apps = tuple(apps)
        self._routes: list[tuple[BaseRoute, str, FastAPI]] = []
        owners: dict[tuple[str, str], str] = {}
        for name, app in apps:
            for route in app.routes:
                path = getattr(route, "path", None)
                if path in CORE_PATHS:
                    continue
                # A route with no `.path` (FastAPI >=0.16x keeps an included
                # router as one `_IncludedRouter`) still answers matches(), so
                # it is dispatched too; only the duplicate check needs a path.
                if path is not None:
                    for method in sorted(_route_methods(route)):
                        other = owners.setdefault((method, path), name)
                        if other != name:
                            raise DuplicateRouteError(
                                f"{method} {path} is defined by both {other!r} and {name!r}"
                            )
                self._routes.append((route, name, app))

    @property
    def modules(self) -> tuple[str, ...]:
        return self._modules

    def _match(self, scope: Scope) -> tuple[str, FastAPI] | None:
        """First full match wins; else the first path-only match (its app answers 405)."""
        partial: tuple[str, FastAPI] | None = None
        for route, name, app in self._routes:
            match, _ = route.matches(scope)
            if match is Match.FULL:
                return name, app
            if match is Match.PARTIAL and partial is None:
                partial = (name, app)
        return partial

    def owner_of(self, method: str, path: str) -> str | None:
        """The module that would fully handle `method path`, if any."""
        scope: Scope = {"type": "http", "method": method, "path": path, "root_path": ""}
        for route, name, _ in self._routes:
            if route.matches(scope)[0] is Match.FULL:
                return name
        return None

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        kind = scope["type"]
        if kind == "lifespan":
            await self._lifespan(receive, send)
            return
        if kind == "websocket":
            # No module serves websockets; refuse the handshake.
            await receive()
            await send({"type": "websocket.close", "code": 1000})
            return

        path: str = scope["path"]
        if path == "/health":
            body = {"status": "ok", "service": self._service, "modules": list(self._modules)}
            await JSONResponse(body)(scope, receive, send)
            return

        target = None if path in CORE_PATHS else self._match(scope)
        if target is None and path not in CORE_PATHS and path != "/":
            # Hand the ORIGINAL request to the app that owns the slash-toggled
            # path: its router answers with the same 307 FastAPI always sent.
            toggled = path[:-1] if path.endswith("/") else path + "/"
            target = self._match({**scope, "path": toggled})
        if target is None:
            await JSONResponse({"detail": "Not Found"}, status_code=404)(scope, receive, send)
            return
        await target[1](scope, receive, send)

    async def _lifespan(self, receive: Receive, send: Send) -> None:
        stack = AsyncExitStack()
        while True:
            message = await receive()
            if message["type"] == "lifespan.startup":
                try:
                    for name, app in self._apps:
                        state = await stack.enter_async_context(app.router.lifespan_context(app))
                        if state:
                            raise UnsupportedLifespanError(
                                f"module {name!r} lifespan yields state, "
                                "which ModuleDispatcher does not pass to requests"
                            )
                except Exception as exc:
                    await stack.aclose()
                    await send({"type": "lifespan.startup.failed", "message": repr(exc)})
                    return
                await send({"type": "lifespan.startup.complete"})
            elif message["type"] == "lifespan.shutdown":
                try:
                    await stack.aclose()
                except Exception as exc:
                    await send({"type": "lifespan.shutdown.failed", "message": repr(exc)})
                    return
                await send({"type": "lifespan.shutdown.complete"})
                return
