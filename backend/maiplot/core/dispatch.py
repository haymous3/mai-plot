"""ModuleDispatcher — one ASGI entry point in front of every module's own app.

Each module stays a complete FastAPI app, exactly as it was when it was a
microservice: its exception handlers, its middleware (auth's trace-id
middleware), its 405 and trailing-slash behaviour. The dispatcher only
decides WHICH module app answers a request, the job Kong's per-service
routing did before. That is why a module can still be run on its own.
"""

from __future__ import annotations

from collections.abc import Sequence

from fastapi import FastAPI
from starlette.responses import JSONResponse
from starlette.routing import BaseRoute, Match
from starlette.types import Receive, Scope, Send

from maiplot.core.contract import CORE_PATHS

# What a FastAPI app with no lifespan uses. Taken from a fresh app rather than
# imported, because FastAPI and Starlette each ship a private `_DefaultLifespan`.
_DEFAULT_LIFESPAN = type(FastAPI().router.lifespan_context)


class DuplicateRouteError(RuntimeError):
    """Two modules declare the same method + path; the request would be ambiguous."""


class UnsupportedLifespanError(RuntimeError):
    """A module app has startup/shutdown hooks. The dispatcher does not run
    them, so it refuses to start rather than silently skip them."""


def _route_methods(route: BaseRoute) -> set[str]:
    methods = getattr(route, "methods", None)
    return set(methods) if methods else set()


def _check_lifespan(name: str, app: FastAPI) -> None:
    router = app.router
    if (
        router.on_startup
        or router.on_shutdown
        or not isinstance(router.lifespan_context, _DEFAULT_LIFESPAN)
    ):
        raise UnsupportedLifespanError(
            f"module {name!r} defines startup/shutdown/lifespan hooks; "
            "ModuleDispatcher does not run them yet"
        )


class ModuleDispatcher:
    def __init__(self, apps: Sequence[tuple[str, FastAPI]], service: str = "maiplot-api") -> None:
        self._service = service
        self._modules = tuple(name for name, _ in apps)
        self._routes: list[tuple[BaseRoute, str, FastAPI]] = []
        owners: dict[tuple[str, str], str] = {}
        for name, app in apps:
            _check_lifespan(name, app)
            for route in app.routes:
                path = getattr(route, "path", None)
                if path is None or path in CORE_PATHS:
                    continue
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
        while True:
            message = await receive()
            if message["type"] == "lifespan.startup":
                await send({"type": "lifespan.startup.complete"})
            elif message["type"] == "lifespan.shutdown":
                await send({"type": "lifespan.shutdown.complete"})
                return
