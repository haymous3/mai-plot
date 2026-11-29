# SCRUM-253 Phase 1 — Monolith Skeleton Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A `backend/` package that can host the 8 services as modules (one ASGI app, one Celery app, one migrate command), plus the guard-rail tests that prove each module still behaves like its old service. No service moves yet.

**Architecture:** Each module stays a complete FastAPI app of its own (`maiplot.<name>.main:app`) with its error handlers and middleware untouched. A thin ASGI `ModuleDispatcher` in front sends each request to the module app that owns the route. One shared Celery app routes every task to its module's old queue (`<name>-service`). `ENABLED_MODULES` picks which modules a process loads, which is what keeps the monolith split-ready.

**Tech Stack:** Python 3.12, FastAPI/Starlette, Celery 5 + Redis, SQLAlchemy 2 async + asyncpg, Alembic, pydantic-settings, OpenTelemetry, uv workspace, pytest (asyncio auto, importlib mode), mypy strict, ruff, import-linter.

**Spec:** `docs/modular-monolith-migration.md` (Phase 1 + "Keeping the microservices option" + "Things that must NOT change").

## Global Constraints

- Nothing under `services/` changes in Phase 1. The only shared file touched is `scripts/migrate-all.sh`, and only so that it also runs moved modules (it must behave identically while no module has moved).
- Module names and migration order, copied verbatim from `scripts/migrate-all.sh`: `MIGRATION_ORDER = ("auth", "realtor", "listing", "document", "loan", "transaction", "notification", "analytics")`.
- A module's old service name, Celery queue and Alembic version-table suffix are all `f"{name}-service"`. The fallback queue is `"maiplot"`. The telemetry service name for the monolith is `"maiplot-api"`.
- Env var names and defaults are identical to the services: `DATABASE_URL="postgresql+asyncpg://maiplot:change-me-local@localhost:5432/maiplot"`, `CELERY_BROKER_URL="redis://localhost:6379/1"`, `CELERY_RESULT_BACKEND="redis://localhost:6379/1"`, `CELERY_WORKER_CONCURRENCY=2`. New: `ENABLED_MODULES="all"`. Use `SettingsConfigDict(env_file=".env", extra="ignore", case_sensitive=False)` and `@lru_cache(maxsize=1)` getters, like the services.
- Celery conf copied from the services: `task_acks_late=True`, `task_reject_on_worker_lost=True`, `worker_concurrency=<setting>`, `worker_max_tasks_per_child=200`, `timezone="UTC"`.
- Core paths the dispatcher owns (never routed to a module): `CORE_PATHS = frozenset({"/health", "/openapi.json", "/docs", "/docs/oauth2-redirect", "/redoc"})`.
- Lint/type config comes from the root `pyproject.toml` (ruff line 100, rules E,F,W,I,B,UP; mypy strict). CI runs `ruff check`/`ruff format --check` over `services/ backend/` and `mypy maiplot tests` from `backend/`.
- `maiplot.core` must never import a module package or `maiplot.main` / `maiplot.worker` / `maiplot.migrate` (import-linter contract).

## Review Focus

1. **Trailing slash** (`GET /items/` when only `/items` exists): the microservice answered 307 → `/items`; the dispatcher must hand the request to the owning app so it still does. Test in Task 3.
2. **Wrong method on a real path** (`POST` to a GET-only route): the old answer was 405, not 404. Test in Task 3.
3. **Same path, different methods in different modules** (`GET /x` in A, `POST /x` in B): each goes to its own module. Test in Task 3.
4. **A module app with startup/shutdown handlers or a custom lifespan**: the dispatcher does not run them, so it must refuse to start rather than silently skip them. Test in Task 3.
5. **Typo in `ENABLED_MODULES`** (`listings`): the process must refuse to start and name the valid modules, never boot with that module missing. Test in Task 1.

---

## File Structure

```
backend/
  pyproject.toml                       # workspace member "maiplot-backend", import package "maiplot"
  maiplot/__init__.py
  maiplot/core/__init__.py
  maiplot/core/settings.py             # CoreSettings + get_core_settings()
  maiplot/core/modules.py              # ModuleSpec, MIGRATION_ORDER, parse/available/load
  maiplot/core/contract.py             # extract_routes / extract_celery (shared by snapshot script + tests)
  maiplot/core/dispatch.py             # ModuleDispatcher ASGI app
  maiplot/core/telemetry.py            # telemetry.py from the services, providers configured once
  maiplot/core/db.py                   # one engine per process
  maiplot/core/celery.py               # shared celery_app + configure_celery(specs)
  maiplot/main.py                      # create_app() factory (uvicorn --factory)
  maiplot/worker.py                    # Celery entrypoint for worker + beat
  maiplot/migrate.py                   # python -m maiplot.migrate
  scripts/snapshot_contract.py         # writes tests/contract/snapshots/<service>.json from services/
  tests/conftest.py                    # fake-module package factory fixture
  tests/core/test_*.py
  tests/contract/snapshots/*.json      # generated once from microservices-v1, committed
  tests/contract/test_contract.py
```

Module packages (added in Phase 2) each provide `maiplot/<name>/module.py` with `SPEC = ModuleSpec(...)`.

---

### Task 1: Package scaffold, settings and module registry

**Files:**
- Create: `backend/pyproject.toml`, `backend/maiplot/__init__.py`, `backend/maiplot/core/__init__.py`, `backend/maiplot/core/settings.py`, `backend/maiplot/core/modules.py`, `backend/tests/conftest.py`
- Modify: `pyproject.toml` (workspace `members = ["services/*", "backend"]`), `uv.lock` (regenerated by `uv lock`)
- Test: `backend/tests/core/test_modules.py`

**Interfaces:**
- Produces:
  - `CoreSettings` fields `enabled_modules: str`, `database_url: str`, `celery_broker_url: str`, `celery_result_backend: str`, `celery_worker_concurrency: int`; `get_core_settings() -> CoreSettings`
  - `@dataclass(frozen=True) class ModuleSpec: name: str; package: str; app: str; task_modules: tuple[str, ...] = (); beat_schedule: Callable[[], dict[str, dict[str, Any]]] | None = None; alembic_ini: Path | None = None`, with properties `service_name -> f"{name}-service"` and `queue -> service_name`
  - `MIGRATION_ORDER: tuple[str, ...]`
  - `available_modules(root: str = "maiplot") -> tuple[str, ...]`: names in `MIGRATION_ORDER` whose `f"{root}.{name}.module"` is importable (`importlib.util.find_spec`), in `MIGRATION_ORDER` order. A missing root or parent package (`ModuleNotFoundError` from `find_spec`) counts as absent.
  - `parse_enabled_modules(raw: str, available: Sequence[str]) -> tuple[str, ...]`
  - `load_specs(names: Sequence[str], root: str = "maiplot") -> tuple[ModuleSpec, ...]`
  - `import_string(path: str) -> Any` (`"pkg.mod:attr"`)
  - Fixture `fake_modules(tmp_path, monkeypatch)` in `tests/conftest.py`: a factory `make(root: str, name: str, files: dict[str, str]) -> None` that writes a package `<root>/<name>/...` under `tmp_path`, prepends `tmp_path` to `sys.path`, and purges `<root>*` from `sys.modules` on teardown.

- [ ] **Step 1: Write the failing tests** in `test_modules.py`:
  - `test_all_means_every_available_module_in_migration_order`: `parse_enabled_modules("all", ("listing", "auth")) == ("auth", "listing")`; same for `""` and `" ALL "`.
  - `test_explicit_list_is_ordered_and_deduped`: `parse_enabled_modules("listing,auth,listing", ("auth", "listing")) == ("auth", "listing")`.
  - `test_unknown_name_fails_and_lists_valid_names` (Review Focus 5): `pytest.raises(ValueError, match="listings")`, and the message contains every name in `MIGRATION_ORDER`.
  - `test_known_but_not_installed_fails`: `parse_enabled_modules("loan", ("auth",))` raises `ValueError` matching `"not installed"`.
  - `test_available_modules_finds_only_present_packages`: with `fake_modules` creating `fakemods/auth/module.py`, `available_modules("fakemods") == ("auth",)`.
  - `test_load_specs_returns_spec_and_checks_identity`: the fake `module.py` defines `SPEC = ModuleSpec(name="auth", package="fakemods.auth", app="fakemods.auth.main:app")`; `load_specs(["auth"], "fakemods")[0].queue == "auth-service"`. A second fake whose `SPEC.name` is `"other"` raises `ValueError` matching `"SPEC.name"`.
- [ ] **Step 2: Run** `cd backend && uv run pytest tests/core/test_modules.py -v`. Expected: FAIL (import errors).
- [ ] **Step 3: Implement.** `pyproject.toml` uses hatchling with `packages = ["maiplot"]` and lists only what `maiplot.core` imports: `fastapi>=0.110`, `uvicorn[standard]>=0.29`, `celery>=5.3`, `redis>=5.0`, `sqlalchemy[asyncio]>=2.0`, `asyncpg>=0.29`, `alembic>=1.13`, `pydantic-settings>=2.4`, `structlog>=24.1`, the six `opentelemetry-*` pins and `sentry-sdk[fastapi]>=2.10` copied from a service's pyproject; dev group `pytest>=8.2`, `pytest-asyncio>=0.23`, `httpx>=0.27`, `import-linter>=2.1`. Phase 2 adds each module's extra deps as it moves.
- [ ] **Step 4: Run** `uv lock && cd backend && uv run pytest tests/core/test_modules.py -v`. Expected: PASS.
- [ ] **Step 5: Commit** `feat(SCRUM-253): backend package, core settings and module registry`.

### Task 2: Contract extraction and microservices snapshots

**Files:**
- Create: `backend/maiplot/core/contract.py`, `backend/scripts/snapshot_contract.py`, `backend/tests/contract/snapshots/<service>.json` (8 files, generated)
- Test: `backend/tests/core/test_contract_extract.py`

**Interfaces:**
- Consumes: `CORE_PATHS` (define it here in `contract.py`; Task 3 imports it from here).
- Produces:
  - `RouteRecord = TypedDict("RouteRecord", {"methods": list[str], "path": str, "endpoint": str})`
  - `extract_routes(app: FastAPI, package: str) -> list[RouteRecord]`: every `APIRoute` whose path is not in `CORE_PATHS`; `methods` sorted; `endpoint = f"{endpoint.__module__.removeprefix(package + '.')}.{endpoint.__name__}"`; list sorted by `(path, methods)`.
  - `extract_celery(celery_app: Celery, package: str) -> CeleryRecord`, where `CeleryRecord = {"tasks": list[str], "beat": dict[str, {"task": str, "schedule": str}]}`. `tasks` = sorted registered task names whose task `__module__` starts with `package + "."`; `beat` = the app's `beat_schedule` with `schedule` rendered by `str()`.
  - Snapshot file shape: `{"service": "listing-service", "routes": [RouteRecord...], "celery": {"queue": "listing-service", "tasks": [...], "beat": {...}} | null}`

- [ ] **Step 1: Write failing tests:** `test_extract_routes_skips_core_paths_and_strips_package` (a FastAPI app built in the test with `/health`, `GET /items`, `POST /items` → two records, `endpoint == "test_contract_extract.list_items"` once the test module's own name is stripped); `test_extract_celery_lists_only_package_tasks_and_beat` (a `Celery("t")` with one task named `"x.y"` defined in the test module and a beat entry `{"e": {"task": "x.y", "schedule": 60.0}}` → `{"tasks": ["x.y"], "beat": {"e": {"task": "x.y", "schedule": "60.0"}}}`).
- [ ] **Step 2: Run them**, expect FAIL. **Step 3: Implement** `contract.py`.
- [ ] **Step 4: Implement `scripts/snapshot_contract.py`**: for each `services/<svc>/`, run a subprocess with `cwd=<svc dir>`, a clean env (`PATH`, `SYSTEMROOT`, `PYTHONPATH=<svc dir>;<backend dir>;<inherited PYTHONPATH>`, `OTEL_SDK_DISABLED=true`) and `python -c` code that imports `app.main:app` (and `app.celery_app:celery_app` if present, after `celery_app.loader.import_default_modules()`), calls `extract_routes(app, "app")` / `extract_celery(celery_app, "app")`, reads `task_default_queue`, and prints JSON. Write `backend/tests/contract/snapshots/<svc>.json` with `indent=2` and sorted keys.
- [ ] **Step 5: Generate** from `services/` (identical to tag `microservices-v1`): `python backend/scripts/snapshot_contract.py`. Expected: 8 files, **131 routes in total** (139 decorators minus the eight `/health`; see ledger ruling), `celery: null` for auth and analytics, 6 queues equal to their service names.
- [ ] **Step 6: Run** `cd backend && uv run pytest tests/core/test_contract_extract.py -v` → PASS. **Commit** `feat(SCRUM-253): contract extraction + microservices route/task snapshots`.

### Task 3: ModuleDispatcher

**Files:** Create `backend/maiplot/core/dispatch.py`; Test `backend/tests/core/test_dispatch.py`

**Interfaces:**
- Consumes: `CORE_PATHS` from `maiplot.core.contract`.
- Produces: `class DuplicateRouteError(RuntimeError)`, `class UnsupportedLifespanError(RuntimeError)`, `class ModuleDispatcher` with `__init__(self, apps: Sequence[tuple[str, FastAPI]], service: str = "maiplot-api")`, `async __call__(scope, receive, send)`, `owner_of(method: str, path: str) -> str | None`, and `modules -> tuple[str, ...]`.

Routing rule (the algorithm, since tests don't pin the order): build one flat list of `(route, module_name, app)` over every `APIRoute` not in `CORE_PATHS`, in the order the apps are given. For an HTTP request: the first `Match.FULL` wins; otherwise the first `Match.PARTIAL` (the owning app answers 405); otherwise retry with the trailing slash toggled and, on any match, hand the *original* request to that app (its router issues the redirect); otherwise answer `404 {"detail": "Not Found"}`. `/health` → `200 {"status": "ok", "service": <service>, "modules": [...]}`. The other `CORE_PATHS` → 404. `lifespan` scope: answer startup/shutdown complete. `websocket`: close.

- [ ] **Step 1: Write failing tests** (two inline apps `a` and `b`, each with its own `RequestValidationError` handler returning `{"from": "a"}` / `{"from": "b"}` with status 422, driven by `httpx.AsyncClient(transport=ASGITransport(dispatcher))`):
  - `test_request_reaches_owning_module` (`GET /a/items` → handled by a, `GET /b/things` → by b)
  - `test_each_module_keeps_its_own_error_handler` (`POST /a/items` with a bad body → `{"from": "a"}`; `POST /b/things` with a bad body → `{"from": "b"}`)
  - `test_wrong_method_is_405_from_owner` (Review Focus 2)
  - `test_same_path_different_methods_split_across_modules` (`GET /shared` in a, `POST /shared` in b) (Review Focus 3)
  - `test_trailing_slash_redirects_like_fastapi` (`GET /a/items/` → 307, `location` ends with `/a/items`) (Review Focus 1)
  - `test_unknown_path_is_fastapi_404` (body `{"detail": "Not Found"}`)
  - `test_health_lists_modules` (`modules == ["a", "b"]`)
  - `test_duplicate_method_and_path_across_modules_refused` (`DuplicateRouteError` naming both modules)
  - `test_module_with_startup_handler_refused` (an app with `@app.on_event("startup")` → `UnsupportedLifespanError`) (Review Focus 4)
  - `test_owner_of` (`owner_of("GET", "/a/items") == "a"`, `owner_of("GET", "/nope") is None`)
- [ ] **Step 2: Run**, expect FAIL. **Step 3: Implement.** **Step 4: Run** → PASS.
- [ ] **Step 5: Commit** `feat(SCRUM-253): ModuleDispatcher routes each request to its module app`.

### Task 4: Telemetry configured once per process

**Files:** Create `backend/maiplot/core/telemetry.py` (copied verbatim from `services/listing-service/app/telemetry.py`, all 8 copies are identical); Test `backend/tests/core/test_telemetry.py`

**Interfaces:** Produces `configure_telemetry(service_name: str) -> None` (sets the tracer/meter/logger providers, logging, structlog and Sentry once per process; later calls are no-ops) and `setup_telemetry(service_name: str, app: FastAPI) -> None` (calls `configure_telemetry`, then instruments `app` with FastAPI plus the optional asyncpg/httpx instrumentation). Same signature as today, so a moved module's `main.py` only changes its import. `OTEL_SDK_DISABLED` still short-circuits both.

- [ ] **Step 1: Failing tests** (with `OTEL_SDK_DISABLED` removed via monkeypatch, and the provider-installing helper monkeypatched to a recorder): `test_providers_installed_once_with_first_name` (`configure_telemetry("maiplot-api")` then `setup_telemetry("listing-service", app)` → recorder called once with `"maiplot-api"`); `test_every_app_is_instrumented` (two `setup_telemetry` calls → `FastAPIInstrumentor.instrument_app` called for both apps); `test_disabled_sdk_is_noop`.
- [ ] **Step 2–4:** run FAIL → implement (move the provider/logging/Sentry block of `setup_telemetry` into `configure_telemetry` behind a module-level `_configured` flag) → run PASS.
- [ ] **Step 5: Commit** `feat(SCRUM-253): telemetry providers configured once, each module app instrumented`.

### Task 5: One database engine per process

**Files:** Create `backend/maiplot/core/db.py`; Test `backend/tests/core/test_db.py`

**Interfaces:** Produces `get_sessionmaker() -> async_sessionmaker[AsyncSession]` (lazy; `create_async_engine(get_core_settings().database_url, pool_pre_ping=True)`; `expire_on_commit=False`), `get_session() -> AsyncIterator[AsyncSession]` (commit on clean exit, rollback and re-raise on exception, identical to the services' `db.get_session`), and `async dispose_engine() -> None`. Phase 2 points each module's `db._ensure_engine` here.

- [ ] **Step 1: Failing tests:** `test_sessionmaker_is_shared` (two calls return the same object); `test_dispose_resets` (after `await dispose_engine()` a new object is returned); `test_get_session_rolls_back_on_error` (sessionmaker monkeypatched to a fake session; an exception thrown into the generator → `rollback` awaited, `commit` not awaited, exception re-raised).
- [ ] **Step 2–4:** FAIL → implement → PASS. **Step 5: Commit** `feat(SCRUM-253): shared async engine`.

### Task 6: Shared Celery app and worker entrypoint

**Files:** Create `backend/maiplot/core/celery.py`, `backend/maiplot/worker.py`; Test `backend/tests/core/test_celery.py`

**Interfaces:**
- Consumes: `ModuleSpec`, `get_core_settings`, `load_specs`, `parse_enabled_modules`, `available_modules`.
- Produces:
  - `celery_app: Celery` (`Celery("maiplot", broker=..., backend=...)` with the Global Constraints conf)
  - `configure_celery(specs: Sequence[ModuleSpec]) -> None`: imports every `spec.task_modules`; then sets, **replacing previous values** (Celery caches `amqp.router`, so `task_routes` is a single router function that reads a module-level dict which `configure_celery` swaps; tests read `conf.task_queues` rather than the cached `amqp.queues`), `include` (all task modules), `task_queues` (`Queue(spec.queue)` per spec + `Queue("maiplot")`), `task_default_queue = "maiplot"`, `task_routes = {task_name: {"queue": spec.queue}}` for every registered task whose `__module__` starts with `spec.package + "."`, and `beat_schedule` (merged from each `spec.beat_schedule()`; a duplicate entry name raises `ValueError` naming both modules)
  - `maiplot/worker.py`: at import, `configure_celery(load_specs(parse_enabled_modules(get_core_settings().enabled_modules, available_modules())))`, `sentry_sdk.init(integrations=[CeleryIntegration()])`, and re-export `celery_app`. Used as `celery -A maiplot.worker worker` and `celery -A maiplot.worker beat`.
- [ ] **Step 1: Failing tests** (two fake modules via `fake_modules`, each with a `tasks.py` defining `@celery_app.task(name="alpha.do")` / `name="beta.do"`, and beat entries):
  - `test_task_routes_to_module_queue` (`celery_app.amqp.router.route({}, "alpha.do")["queue"].name == "alpha-service"`)
  - `test_worker_consumes_module_queues_and_fallback` (queue names == `{"alpha-service", "beta-service", "maiplot"}`)
  - `test_unrouted_task_goes_to_fallback_queue` (`route({}, "never.registered")` → `"maiplot"`)
  - `test_beat_schedules_merge` and `test_duplicate_beat_entry_refused`
  - `test_reconfigure_replaces_not_appends` (configure with `[alpha]` after `[alpha, beta]` → only `alpha-service` + `maiplot` queues)
- [ ] **Step 2–4:** FAIL → implement → PASS. **Step 5: Commit** `feat(SCRUM-253): one Celery app routing each module's tasks to its old queue`.

### Task 7: App factory

**Files:** Create `backend/maiplot/main.py`; Test `backend/tests/core/test_main.py`

**Interfaces:** Produces `create_app(enabled: Sequence[str] | None = None, root: str = "maiplot") -> ModuleDispatcher`. It calls `configure_telemetry("maiplot-api")` first, resolves names via `parse_enabled_modules(",".join(enabled) if enabled is not None else get_core_settings().enabled_modules, available_modules(root))`, then `load_specs`, `configure_celery(specs)`, imports each `spec.app`, builds `ModuleDispatcher`, and logs `maiplot.modules.loaded` with `extra={"modules": [...]}`. Run with `uvicorn --factory maiplot.main:create_app`.

- [ ] **Step 1: Failing tests:** `test_zero_modules_boots_with_health` (`create_app(root="fakemods_empty")` → `/health` 200, `modules == []`); `test_boots_each_module_alone` (fake `alpha` and `beta` apps; `create_app(["alpha"], "fakemods")` serves `/alpha/ping` and 404s `/beta/ping`); `test_loaded_modules_logged` (caplog shows `maiplot.modules.loaded`).
- [ ] **Step 2–4:** FAIL → implement → PASS. **Step 5: Commit** `feat(SCRUM-253): create_app factory honouring ENABLED_MODULES`.

### Task 8: Migrate command + hybrid migrate-all.sh

**Files:** Create `backend/maiplot/migrate.py`; Modify `scripts/migrate-all.sh`; Test `backend/tests/core/test_migrate.py`

**Interfaces:** Produces `run_migrations(specs: Sequence[ModuleSpec], upgrade: Callable[[Config, str], None] = alembic.command.upgrade) -> list[str]`, which returns the names it migrated. For each spec with `alembic_ini` (specs already in `MIGRATION_ORDER`): `Config(str(ini))`, then `set_main_option("script_location", str(ini.parent / "migrations"))` so the working directory no longer matters, then `upgrade(cfg, "head")`. `main() -> None` resolves specs from `ENABLED_MODULES` and runs them. Entry: `python -m maiplot.migrate`.

- [ ] **Step 1: Failing tests:** `test_runs_in_migration_order_and_skips_modules_without_migrations` (fake specs `transaction`, `auth`, `realtor` loaded through `load_specs`, plus `analytics` with no ini; the recorder sees `["auth", "realtor", "transaction"]`); `test_script_location_is_absolute`.
- [ ] **Step 2–4:** FAIL → implement → PASS.
- [ ] **Step 5: Change `scripts/migrate-all.sh`**: keep the same `SERVICES` order; for each entry, if `services/$svc` exists run it exactly as today, else run `(cd backend && ENABLED_MODULES="${svc%-service}" uv run python -m maiplot.migrate)`. With no module moved yet the output must be unchanged. Verify against local Postgres: `POSTGRES_HOST_PORT=5434 bash scripts/migrate-all.sh` ends with `All migrations complete.`
- [ ] **Step 6: Commit** `feat(SCRUM-253): python -m maiplot.migrate + migrate-all handles moved modules`.

### Task 9: Contract guard-rail tests

**Files:** Create `backend/tests/contract/test_contract.py`

**Interfaces:** Consumes the snapshots (Task 2), `available_modules`, `load_specs`, `import_string`, `extract_routes`, `extract_celery`, `configure_celery`, `create_app`, `ModuleDispatcher.owner_of`.

All tests are parametrized over `available_modules()`. In Phase 1 that is empty, so they collect as skipped. Each Phase 2 PR activates them for its module.

- [ ] **Step 1: Write:**
  - `test_snapshots_cover_exactly_the_known_modules` (always runs): snapshot file stems == `{f"{n}-service" for n in MIGRATION_ORDER}`; total routes == 131.
  - `test_routes_match_snapshot[name]`: `extract_routes(import_string(spec.app), spec.package) == snapshot["routes"]`.
  - `test_tasks_and_queue_match_snapshot[name]`: after `configure_celery([spec])`, `extract_celery(celery_app, spec.package)` equals the snapshot's tasks + beat, and every snapshot task routes to `snapshot["celery"]["queue"]`. Skip when the snapshot's `celery` is null, and assert `spec.task_modules == ()` in that case.
  - `test_dispatcher_sends_every_snapshot_route_to_its_module`: one `create_app()` with all available modules; for every route of every available module, build a sample path (`{x:int}` → `1`, any other `{x}` or `{x:conv}` → `00000000-0000-4000-8000-000000000000`) and assert `owner_of(method, sample) == name`.
- [ ] **Step 2: Run** `cd backend && uv run pytest tests/contract -v`. Expected: the snapshot test PASSES, and the parametrized ones are reported as skipped (empty parameter set).
- [ ] **Step 3: Commit** `test(SCRUM-253): contract guard rails against the microservices snapshots`.

### Task 10: import-linter, CI wiring, tracker, PR

**Files:** Modify `backend/pyproject.toml` (`[tool.importlinter]`), `.github/workflows/ci.yml`, `docs/modular-monolith-migration.md`, `plan.md` (workspace root)

- [ ] **Step 1:** Add `[tool.importlinter] root_package = "maiplot"` with one forbidden contract: `source_modules = ["maiplot.core"]`, `forbidden_modules = ["maiplot.main", "maiplot.worker", "maiplot.migrate"]`. Each Phase 2 PR adds its module to an independence contract that ignores imports of `maiplot.<module>.api`. Run `cd backend && uv run lint-imports`. Expected: `Contracts: 1 kept, 0 broken.`
- [ ] **Step 2: CI.** Lint runs `ruff check services/ backend/` and `ruff format --check services/ backend/`. Typecheck adds `(cd backend && uv run mypy maiplot tests)` after the service loop. Test adds `(cd backend && uv run pytest --cov=maiplot --cov-append --cov-config=../pyproject.toml --cov-report= --cov-report=term)` after the service loop, plus a step `cd backend && uv run lint-imports`.
- [ ] **Step 3: Pre-push gate**, as the last thing before committing: `ruff check --no-cache services/ backend/`, `ruff format --check services/ backend/`, `cd backend && python -m mypy maiplot tests`, the full `cd backend && pytest`, and `lint-imports`.
- [ ] **Step 4:** Tick the Phase 1 boxes in the tracker and add a progress-log line. Commit `ci(SCRUM-253): backend lint/type/test/import-linter in CI`, push, and open a PR into `feature/SCRUM-253-modular-monolith` (not `main`).
