"""ModuleDispatcher: one ASGI entry point that hands each request to the
module app that owns the route, so every module keeps its own behaviour."""

from __future__ import annotations

from collections.abc import AsyncIterator, MutableMapping
from contextlib import asynccontextmanager
from typing import Any

import httpx
import pytest
from fastapi import APIRouter, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from starlette.responses import PlainTextResponse
from starlette.routing import BaseRoute, Match, NoMatchFound
from starlette.types import Receive, Scope, Send

from maiplot.core.dispatch import DuplicateRouteError, ModuleDispatcher


class Item(BaseModel):
    name: str


def _module_app(tag: str, prefix: str) -> FastAPI:
    """A miniature service: one resource plus its own 422 envelope."""
    app = FastAPI()

    @app.exception_handler(RequestValidationError)
    async def _validation(request: Request, exc: RequestValidationError) -> JSONResponse:
        return JSONResponse(status_code=422, content={"from": tag})

    @app.get(prefix)
    async def list_items() -> dict[str, str]:
        return {"handled_by": tag}

    @app.post(prefix)
    async def create_item(item: Item) -> dict[str, str]:
        return {"handled_by": tag}

    return app


@pytest.fixture
def dispatcher() -> ModuleDispatcher:
    a = _module_app("a", "/a/items")
    b = _module_app("b", "/b/things")

    @a.get("/shared")
    async def shared_get() -> dict[str, str]:
        return {"handled_by": "a"}

    @b.post("/shared")
    async def shared_post() -> dict[str, str]:
        return {"handled_by": "b"}

    return ModuleDispatcher([("a", a), ("b", b)])


@pytest.fixture
async def client(dispatcher: ModuleDispatcher) -> AsyncIterator[httpx.AsyncClient]:
    transport = httpx.ASGITransport(app=dispatcher)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


async def test_request_reaches_owning_module(client: httpx.AsyncClient) -> None:
    assert (await client.get("/a/items")).json() == {"handled_by": "a"}
    assert (await client.get("/b/things")).json() == {"handled_by": "b"}


async def test_each_module_keeps_its_own_error_handler(client: httpx.AsyncClient) -> None:
    bad_a = await client.post("/a/items", json={})
    bad_b = await client.post("/b/things", json={})
    assert (bad_a.status_code, bad_a.json()) == (422, {"from": "a"})
    assert (bad_b.status_code, bad_b.json()) == (422, {"from": "b"})


async def test_wrong_method_is_405_from_owner(client: httpx.AsyncClient) -> None:
    assert (await client.put("/a/items")).status_code == 405


async def test_same_path_different_methods_split_across_modules(
    client: httpx.AsyncClient,
) -> None:
    assert (await client.get("/shared")).json() == {"handled_by": "a"}
    assert (await client.post("/shared")).json() == {"handled_by": "b"}


async def test_trailing_slash_redirects_like_fastapi(client: httpx.AsyncClient) -> None:
    response = await client.get("/a/items/", follow_redirects=False)
    assert response.status_code == 307
    assert response.headers["location"].endswith("/a/items")


async def test_unknown_path_is_fastapi_404(client: httpx.AsyncClient) -> None:
    response = await client.get("/nope")
    assert (response.status_code, response.json()) == (404, {"detail": "Not Found"})


async def test_module_docs_paths_are_not_exposed(client: httpx.AsyncClient) -> None:
    assert (await client.get("/docs")).status_code == 404
    assert (await client.get("/openapi.json")).status_code == 404


async def test_health_lists_modules(client: httpx.AsyncClient) -> None:
    response = await client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "service": "maiplot-api", "modules": ["a", "b"]}


def test_modules_property(dispatcher: ModuleDispatcher) -> None:
    assert dispatcher.modules == ("a", "b")


def test_duplicate_method_and_path_across_modules_refused() -> None:
    with pytest.raises(DuplicateRouteError, match=r"GET /a/items.*'a'.*'dup'"):
        ModuleDispatcher(
            [("a", _module_app("a", "/a/items")), ("dup", _module_app("dup", "/a/items"))]
        )


def test_module_using_include_router_is_accepted() -> None:
    """Every real service builds its app with include_router(), which makes
    FastAPI wrap the default lifespan; that must not look like a custom hook."""
    router = APIRouter()

    @router.get("/r/items")
    async def items() -> dict[str, str]:
        return {"handled_by": "r"}

    app = FastAPI()
    app.include_router(router)
    assert ModuleDispatcher([("r", app)]).owner_of("GET", "/r/items") == "r"


async def _run_lifespan(dispatcher: ModuleDispatcher) -> list[str]:
    incoming: list[dict[str, Any]] = [{"type": "lifespan.startup"}, {"type": "lifespan.shutdown"}]
    sent: list[str] = []

    async def receive() -> MutableMapping[str, Any]:
        return incoming.pop(0)

    async def send(message: MutableMapping[str, Any]) -> None:
        sent.append(message["type"])

    await dispatcher({"type": "lifespan"}, receive, send)
    return sent


async def test_lifespan_runs_every_module_startup_and_shutdown() -> None:
    events: list[str] = []
    a = _module_app("a", "/a/items")
    a.router.on_startup.append(lambda: events.append("a-up"))
    a.router.on_shutdown.append(lambda: events.append("a-down"))

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        events.append("b-up")
        yield
        events.append("b-down")

    b = FastAPI(lifespan=lifespan)
    sent = await _run_lifespan(ModuleDispatcher([("a", a), ("b", b)]))
    assert sent == ["lifespan.startup.complete", "lifespan.shutdown.complete"]
    # Started in module order, stopped in reverse.
    assert events == ["a-up", "b-up", "b-down", "a-down"]


async def test_failing_module_startup_reports_failed() -> None:
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        raise RuntimeError("no database")
        yield

    sent = await _run_lifespan(ModuleDispatcher([("a", FastAPI(lifespan=lifespan))]))
    assert sent == ["lifespan.startup.failed"]


async def test_lifespan_state_is_refused_at_startup() -> None:
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[dict[str, Any]]:
        yield {"pool": object()}

    sent = await _run_lifespan(ModuleDispatcher([("a", FastAPI(lifespan=lifespan))]))
    assert sent == ["lifespan.startup.failed"]


class _PathlessRoute(BaseRoute):
    """Shaped like FastAPI >=0.16x's `_IncludedRouter`: answers matches() but
    has no `.path` (found when the image installed a newer FastAPI)."""

    def matches(self, scope: Scope) -> tuple[Match, Scope]:
        return (Match.FULL, {}) if scope["path"] == "/pathless" else (Match.NONE, {})

    def url_path_for(self, name: str, /, **path_params: Any) -> Any:
        raise NoMatchFound(name, path_params)

    async def handle(self, scope: Scope, receive: Receive, send: Send) -> None:
        await PlainTextResponse("pathless")(scope, receive, send)


async def test_route_without_a_path_is_still_dispatched() -> None:
    app = FastAPI()
    app.router.routes.append(_PathlessRoute())
    dispatcher = ModuleDispatcher([("p", app)])
    assert dispatcher.owner_of("GET", "/pathless") == "p"
    transport = httpx.ASGITransport(app=dispatcher)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        response = await c.get("/pathless")
    assert (response.status_code, response.text) == (200, "pathless")


def test_owner_of(dispatcher: ModuleDispatcher) -> None:
    assert dispatcher.owner_of("GET", "/a/items") == "a"
    assert dispatcher.owner_of("POST", "/shared") == "b"
    assert dispatcher.owner_of("GET", "/nope") is None


async def test_lifespan_scope_completes(dispatcher: ModuleDispatcher) -> None:
    assert await _run_lifespan(dispatcher) == [
        "lifespan.startup.complete",
        "lifespan.shutdown.complete",
    ]
