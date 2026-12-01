# Modular Monolith + Supabase Migration

> **Tickets:** SCRUM-253 (modular monolith) · SCRUM-254 (Supabase database)
> **Integration branch:** `feature/SCRUM-253-modular-monolith`
> **Microservices preserved at:** tag `microservices-v1` + branch `archive/microservices` (both at `9c07646`)
> **Started:** 2026-11-29 · **Last updated:** 2026-11-29

This file is the single place to track the migration. Tick a box when its
item is merged, and add a dated line to the [Progress log](#progress-log).

---

## Status at a glance

| Phase | What | Status | PR(s) |
|---|---|---|---|
| 0 | Prep: decisions, branches, this doc | 🟢 Done | — |
| 1 | Skeleton: one app, one worker, guard-rail tests | 🟢 Done | #271 |
| 2 | Move the 8 services in as modules, one at a time | 🟡 In progress (2 of 8 merged: analytics, notification; loan in review) | #272, #274, #275, #277 |
| 3 | Replace the 2 internal HTTP calls with in-process calls | ⚪ Not started | — |
| 4 | Infrastructure: Docker, compose, Kong, Railway, CI | ⚪ Not started | — |
| 5 | Parity gate: prove everything still works | ⚪ Not started | — |
| 6 | Supabase (Frankfurt) cutover — SCRUM-254 | ⚪ Not started | — |
| 7 | Docs, merge to `main`, retire old services | ⚪ Not started | — |

Legend: ⚪ not started · 🟡 in progress · 🟢 done · 🔴 blocked

---

## Decisions (agreed 2026-11-29)

| # | Decision | Why |
|---|---|---|
| D1 | Move the backend to a **modular monolith**: one codebase, one image, run as ~3 processes (API, worker, scheduler). | 23 Railway services is too many to operate for the current load. Several real bugs came from services drifting apart: tasks taken off the wrong queue (SCRUM-210), migrations failing on a fresh database, and the same setting configured in 8 places. |
| D2 | **Lift and shift**: each service becomes a module with its code mostly unchanged. No rewrite. | Lowest risk — the code that runs barely changes. |
| D3 | **Monolith first, Supabase second**, never in the same PR. | If something breaks we know which change caused it. |
| D4 | **Supabase, Frankfurt (`eu-central-1`)**, used as plain managed Postgres only. Supabase Auth, the Data API and Realtime are **not** used. | Managed backups, PostGIS, no volume management, and independence from Railway. Our own JWT/NIN/realtor login stays. |
| D5 | **⚠️ §9 deviation accepted by the product owner**: user PII (names, emails, phones, encrypted NINs) will be stored in the EU. | Supabase has no African region. Same class of accepted trade-off as Resend (eu-west-1). |
| D6 | Microservices kept as tag `microservices-v1` + branch `archive/microservices`. Monolith built on `feature/SCRUM-253-modular-monolith`, merged into `main` **only after Phase 5 passes**. | `main` keeps receiving frontend work; a separate long-lived backend branch would drift. |
| D7 | The monolith is **split-ready**: the same image can run as separate services again by configuration (see next section). | So we can scale back out when usage grows, without resurrecting old code. |

---

## Keeping the microservices option for the future

There are two safety nets. The second is the one we would actually use.

### 1. The old code is frozen and kept

- `git checkout microservices-v1` gives the exact architecture as of 2026-11-29:
  8 services, 8 Dockerfiles, `docker-compose.yml`, `infra/kong/kong.yml`,
  `render.yaml` and CI.
- `archive/microservices` is the same commit as a branch. **Never delete it.**
- Limitation: it is a snapshot. Features merged after today will not be in
  it, so over time it becomes a reference, not something to redeploy.

### 2. The monolith can split itself again (split-ready design)

The monolith keeps every seam the microservices had, so "go back to
microservices" means **running the same image more than once with a
different setting**, not rewriting code.

```
Today (monolith)                      Later (scaled out) — same image
┌──────────────────────────────┐      ┌──────────────┐ ┌──────────────┐
│ maiplot-api                  │      │ api: auth,   │ │ api: listing │  ← ENABLED_MODULES=listing
│ ENABLED_MODULES=all          │  →   │ loan, ...    │ │              │
│ auth listing transaction ... │      └──────────────┘ └──────────────┘
└──────────────────────────────┘      Kong routes /listings/* to the second one
┌──────────────────────────────┐      ┌──────────────┐ ┌──────────────┐
│ maiplot-worker (all queues)  │  →   │ worker: rest │ │ worker:      │  ← -Q notification-service
└──────────────────────────────┘      └──────────────┘ │ notification │
                                                       └──────────────┘
```

What makes this work. These are **rules enforced by CI**, not good intentions:

| Seam | Rule | Enforced by |
|---|---|---|
| Module switch | `ENABLED_MODULES` (default: all) decides which routers a process mounts and which task modules it loads. | Phase 1 test: app boots with any subset. |
| Boundaries | A module may import another module **only** through `maiplot.<module>.api`. Never its services, repositories or models. | `import-linter` contract in CI. |
| Async calls | Cross-module background work stays a Celery `send_task` by **name** with an explicit `queue=`. Task names and queue names (`listing-service`, `notification-service`, …) are **unchanged** from today. | Task-registry test (every name from today is registered and routed to its old queue). |
| Sync calls | A cross-module synchronous call goes through an adapter with two implementations: **in-process** when the target module is enabled in this process, **HTTP** when it is not. The existing httpx adapters are kept for this. | Unit tests for both implementations. |
| Data | Each module keeps its **own Alembic history and version table** (`alembic_version_<name>`), exactly as today. | Migration test on an empty database. |
| Config | Each module keeps its **own settings class and the same environment variable names** as today. | Settings test. |
| Routing | Kong stays in front, with the same public paths (`strip_path: false` today). Splitting a module out = pointing its Kong routes at a new upstream. | Route-table test (Phase 1). |

Rule for **new** code from now on: a module never writes another module's
tables. Reads of shared tables that already exist are catalogued in Phase 3.

---

## Things that must NOT change during the migration

- **Public URLs.** All 131 module routes (plus `/health`) keep their exact method + path, so the
  frontend and its BFF proxies are untouched.
- **Celery task names and queue names.** Tasks already sitting in Redis, and
  every cross-module `send_task`, depend on them.
- **Migration histories.** No re-stamping and no squashing. Existing
  databases upgrade with zero schema changes.
- **Environment variable names.** Deployed values carry over as-is.
- **All CLAUDE.md §4 non-negotiables**: kobo BIGINT money, idempotency keys,
  route → service → repository, `get_with_fallback`, Celery for all async
  work, audit log, NIN handling (`NIN_ENCRYPTION_KEY` unchanged).
- **Behaviour.** This is a packaging change. Any bug found along the way gets
  its own ticket; it is not fixed inside this migration.

---

## Phases

### Phase 0 — Prep (no code)

- [x] Pros/cons reviewed; recommendations approved (2026-11-29)
- [x] Supabase region chosen: Frankfurt `eu-central-1`
- [x] Tag `microservices-v1` + branch `archive/microservices` created at `9c07646`
- [x] Integration branch `feature/SCRUM-253-modular-monolith` created
- [x] This tracking doc created
- [x] SCRUM-253 / SCRUM-254 added to `plan.md`
- [x] Tag + archive branch + integration branch pushed to GitHub (2026-11-29)
- [x] Real data in Railway Postgres? **No**: Supabase starts empty, no data copy (2026-11-29)
- [x] **Backend freeze on `main` during Phases 1–5** (urgent fixes only): **agreed** (2026-11-29)

### Phase 1 — Skeleton (SCRUM-253, PR 1)

Detailed task plan: [`plans/2026-11-29-scrum-253-phase-1-skeleton.md`](plans/2026-11-29-scrum-253-phase-1-skeleton.md).
Phase 1 work happens on `feature/SCRUM-253-p1-skeleton`, with a PR **into the integration branch**, not `main`.

Key design choice: each module stays its own FastAPI app (its error handlers and
middleware differ slightly per service: auth adds a trace header and middleware).
A thin dispatcher sends each request to the module that owns the route, so every
module keeps exactly its current behaviour and can still run on its own.

Target layout:

```
backend/
├── pyproject.toml            # one package; deps merged from the 8 services
├── maiplot/
│   ├── core/                 # db engine, cache (get_with_fallback), logging, otel, security
│   ├── main.py               # FastAPI app: mounts routers of ENABLED_MODULES
│   ├── worker.py             # ONE Celery app: tasks of ENABLED_MODULES, old names + queues
│   ├── beat.py               # ONE merged beat schedule
│   └── <module>/             # auth, listing, document, transaction, loan,
│       ├── api.py            #   notification, realtor, analytics
│       ├── routes/ services/ repositories/ models/ adapters/ tasks/ config.py
│       └── migrations/       # the module's own Alembic history (unchanged)
└── tests/<module>/
```

*(**PR #271 merged** into the integration branch, 2026-11-29.)*

- [x] `backend/` package, `ENABLED_MODULES` setting, dispatcher with one `/health` (`maiplot/main.py`, `core/dispatch.py`, `core/modules.py`)
- [x] One Celery app + one beat, with routing that keeps each module's old queue (`core/celery.py`, `maiplot/worker.py`)
- [x] `migrate` command that runs every module's Alembic history in a fixed safe order (realtor + loan before transaction; fixes the cold-database ordering trap) (`maiplot/migrate.py`; `scripts/migrate-all.sh` now also runs moved modules at the same position)
- [x] Guard-rail tests (`tests/contract/`):
  - [x] route table equals the microservices route snapshot (**131** module routes at microservices-v1, **132** after #270; the 8 per-service `/health` endpoints are now one core `/health`). No duplicate method + path, and no route can be captured by another module's route pattern: checked against the snapshots and passing today
  - [x] task registry equals the microservices task-name snapshot (20 tasks), each on its old queue
  - [x] app boots with every single module enabled alone
- [x] `import-linter` contracts in CI (one contract: core never imports the composition roots)
- [x] Shared telemetry (providers set once per process, every module app instrumented) and one shared DB engine (`core/telemetry.py`, `core/db.py`)

**Done when:** the skeleton boots with zero modules, CI runs the guard-rail tests (they activate per module as each one moves in, so CI stays green), and the old `services/` tree is untouched.

### Phase 2 — Move modules in, one at a time

Smallest first, so the pattern is proven before the risky ones. Each line
is one PR: move the code, rewrite `from app.…` imports, move the tests, and
keep that module's tests green before starting the next.

| Order | Module | App LOC | Test files | Migrations | Status | PR |
|---|---|---|---|---|---|---|
| 1 | analytics | 920 | 8 | 1 | ✅ Merged | #272 |
| 2 | notification | 3,909 | 28 | 5 | ✅ Merged (+ SCRUM-257 push-endpoint allowlist) | #274, #275 |
| 3 | loan | 3,733 | 25 | 4 | 🟡 PR raised | #277 |
| 4 | document | 4,346 | 30 | 4 | ⚪ | |
| 5 | listing | 6,322 | 41 | 6 | ⚪ | |
| 6 | realtor | 6,771 | 30 | 8 | ⚪ | |
| 7 | transaction | 7,761 | 54 | 2 | ⚪ | |
| 8 | auth | 12,868 | 86 | 20 | ⚪ | |

- [ ] Each moved service's `services/<x>-service/` directory deleted in the same PR (it is preserved in `microservices-v1`)

**Move recipe** (proven on analytics): `python backend/scripts/move_module.py <svc>-service <name>`, then `ruff check --fix` + `ruff format` over `backend/` (the longer import paths break line length and import order), then add `maiplot/<name>/module.py` (SPEC), the module's extra dependencies in `backend/pyproject.toml`, the module to both import-linter contracts, the module to the `build-backend` smoke loop in CI, and the service's compose entry switched to the backend image with `ENABLED_MODULES=<name>`; remove `<svc>-service` from CI's `ALL` list. Contract tests activate on their own (once `module.py` exists).

**Modules with Celery** (proven on notification): the module's `celery_app.py` becomes a re-export of `maiplot.core.celery.celery_app` (its own `Celery(...)`, `task_default_queue`, beat and `sentry_sdk.init` go); `SPEC.task_modules` lists the task modules and `SPEC.beat_schedule` returns the old beat entries (read from Settings at call time). ⚠️ Celery tasks are *shared*: with the old app left in place every contract test still passes, but each task stays bound to the private app and re-initialises Sentry, so the module's routing test must assert `task.app is celery_app`. Compose workers run `celery -A maiplot.worker worker` with `ENABLED_MODULES=<name>`; CI's smoke also checks the image's worker registers the snapshot's tasks on `<name>-service` and schedules exactly the snapshot's beat entries. A module with its own beat container (loan) runs `celery -A maiplot.worker beat` with `ENABLED_MODULES=<name>`, which gives it that module's schedule and no other. A module's *sends* to other modules (`send_task` by name with an explicit `queue=`) need no change: they use their own lightweight Celery client, not the module's app.
- [ ] `main` merged into the integration branch after each PR, so backend fixes landing on `main` are not lost. **Rule:** a backend change merged into `main` during the freeze means merging `main` in AND regenerating that service's contract snapshot before it moves (done for #270 / listing in Phase 2 PR 1).

**Done when:** `services/` is gone and every guard-rail test from Phase 1 passes.

### Phase 3 — In-process calls

- [ ] auth → transaction "open deals" check (`adapters/deals.py`): in-process implementation, HTTP kept for split mode
- [ ] realtor → auth registration number (`adapters/registration_number.py`): in-process, so it no longer forwards the admin's bearer token or answers 503
- [ ] Catalogue every cross-module table read/write that exists today (e.g. other modules reading listing `cdn_url`). Document them here; leave them unchanged.
- [ ] Point every module's `db.py` at the shared engine (`maiplot.core.db`). Not done during the moves, because each module's integration fixtures override `DATABASE_URL` and clear that module's own settings cache; switch the fixtures and the modules together.

### Phase 4 — Infrastructure

- [ ] One `backend/Dockerfile`; container starts `api`, `worker` or `beat` by command
- [ ] `docker-compose.yml`: postgres, redis, kong, api, worker, beat (+ observability), down from ~31 services. *(Until then each moved service's compose entry runs the backend image with `ENABLED_MODULES=<module>`, keeping its old name, port and Kong upstream; analytics since Phase 2 PR 1.)*
- [ ] Kong: every route's upstream → `maiplot-api`; paths, JWT, rate-limit and IP-restriction plugins unchanged; `infra/kong/smoke.sh` passes
- [ ] CI: one backend job (ruff over `backend/`, mypy, pytest with Postgres **and** Redis, import-linter)
- [ ] Railway: new `maiplot-api`, `maiplot-worker`, `maiplot-beat` services. The 18 old app services are **stopped, not deleted**, until Phase 7.
- [ ] `render.yaml` updated the same way. ⚠️ Its `analytics-service`, `notification-service`, `notification-celery-worker`, `loan-service`, `loan-celery-worker` and `loan-celery-beat` still point at `rootDir: services/<svc>` (the workers and beat also at `celery -A app.celery_app`), which no longer exist on the integration branch; harmless while Render deploys from `main` (`branch: main`), but they must be fixed before Phase 7 merges.
- [ ] Settings check (moved here from Phase 1: it only matters once one process serves every module). List the environment variable names read by more than one module (`DATABASE_URL`, `JWT_*`, `CELERY_*`, `ADMIN_IP_ALLOWLIST`, `NOTIFICATIONS_ENABLED`, `EMAIL_PROVIDER`, `RESEND_API_KEY`, …) and confirm their **deployed** values agree across the old Railway services.
- [ ] Pre-push gate (memory note) updated for the new paths

### Phase 5 — Parity gate ("make sure everything works")

Nothing merges to `main` until every box is ticked.

- [ ] Full test suite green, all ~300 test files, with Postgres and Redis both running (a missing Redis makes rate-limit tests pass for the wrong reason)
- [ ] Route-table and task-registry snapshots identical to the microservices
- [ ] `ENABLED_MODULES=all` made strict: all 8 modules must be present, or the process refuses to start (during Phase 2, "all" means "every module moved so far")
- [ ] Migrations run clean on an **empty** database and on a copy of an existing one
- [ ] SLO latency tests pass (CLAUDE.md §5)
- [ ] Paystack mocked-webhook end-to-end test passes
- [ ] Container boots; `/health` OK through Kong
- [ ] Manual staging run-through: register + email verify, seller lists a property with photos, search (text + radius), offer → accept, realtor approval + MH-R sign-in, admin NIN console, payout account
- [ ] Railway memory/cost re-measured and recorded here

### Phase 6 — Supabase cutover (SCRUM-254)

⚠️ Needs your explicit go before the data copy: it moves `users`,
`transactions` and `escrow_ledger` data (CLAUDE.md §11).

- [ ] You create the Supabase **Pro** project in **Frankfurt** and put the connection strings straight into Railway variables. **Do not paste them in chat.**
- [ ] Data API **disabled** (Integrations → Data API). Grants for `anon` / `authenticated` revoked on `public` as a second lock.
- [ ] PostGIS enabled in the `extensions` schema before migrations run (listing `0001` does `CREATE EXTENSION IF NOT EXISTS postgis`, which then no-ops)
- [ ] Connection settings: the app uses the **pooler in session mode** (IPv4, prepared statements work). If the transaction pooler (6543) is ever used: `statement_cache_size=0` + `NullPool`. Migrations use a session/direct connection.
- [ ] All migrations run on the empty Supabase database
- [x] ~~Data copy from Railway~~: **not needed**. There is no real data, so Supabase starts empty (decided 2026-11-29). Still set a real `NIN_ENCRYPTION_KEY` before the first NIN is stored, and never change it afterwards.
- [ ] Switch `DATABASE_URL`; Phase 5 manual run-through repeated on Supabase
- [ ] Railway Postgres kept stopped (not deleted) for 14 days as the rollback
- [ ] Backups confirmed (Pro: daily, 7 days). Decide later whether point-in-time recovery is worth the extra cost.

### Phase 7 — Docs, merge, cleanup

- [ ] `CLAUDE.md` §2 (stack + Supabase), §3 (layout), §4 (queue rule rewritten for modules), §9 (PII-in-EU deviation recorded), §10 (env vars)
- [ ] `data-model.md`, `api-contracts.md` (URLs unchanged, note the new deployment), `deployment.md`
- [ ] Integration branch → `main` PR (**you merge it**)
- [ ] After 14 stable days: delete the 18 old Railway app services, Railway Postgres and the `elasticsearch` service
- [ ] Memory notes updated (pre-push gate, Railway, Celery queues)

---

## Risks and how we handle them

| Risk | Mitigation |
|---|---|
| A module moves but behaves differently | Code moves with minimal edits; its own tests must pass before the next module; snapshot tests catch lost routes or tasks. |
| Backend changes land on `main` mid-migration and get lost | Merge `main` into the integration branch after every PR; ideally a backend freeze on `main`. |
| Two modules disagree on a shared environment variable | Phase 1 settings check against the real deployed values. |
| One crash or memory leak takes the whole API down | Healthchecks + restart policy; the split-ready design lets a noisy module move to its own process. |
| Boundaries erode over time | `import-linter` fails CI on any import outside `maiplot.<module>.api`. |
| Supabase pooler breaks asyncpg | Session-mode pooler; transaction mode only with prepared statements disabled. |
| Tables exposed through Supabase's Data API | Data API disabled + grants revoked; checked in Phase 6. |
| PII stored outside Africa (§9) | Accepted deviation (D5), recorded in CLAUDE.md §9 in Phase 7. |
| **Images install untested library versions** (found 2026-11-29). Every service Dockerfile runs `pip install .`, which resolves the NEWEST versions, not `uv.lock`'s: the first backend image pulled FastAPI 0.165 against a lock of 0.136 and every module route 404'd. | Backend image now installs `backend/requirements.lock.txt` (exported from `uv.lock`, CI fails on drift) and its smoke test hits a real route per module. ⚠️ **The current production microservices on `main` have the same exposure.** Needs its own ticket; out of scope for this migration. |

---

## Progress log

- **2026-11-29** — Pros/cons reviewed; modular monolith + Supabase Frankfurt approved. Tag `microservices-v1`, branch `archive/microservices` and integration branch `feature/SCRUM-253-modular-monolith` created at `9c07646`. Tracking doc written. Railway staging is still offline (since 2026-10-19).
- **2026-11-29** — Phase 0 closed: backend freeze on `main` agreed; no real data, so Supabase starts empty. Phase 1 plan written; work starts on `feature/SCRUM-253-p1-skeleton`.
- **2026-11-29** — Phase 1 skeleton built on `feature/SCRUM-253-p1-skeleton` (10 tasks, 57 tests passing + 2 that switch on as modules arrive). Findings: 131 module routes and 20 tasks recorded as the contract; **no cross-service route overlap**, so the dispatcher cannot misroute; FastAPI ships its own private default-lifespan class (handled). PR #271 into the integration branch.
- **2026-11-29** — Phase 1 merged (#271). Phase 2 PR 1 (#272): `main` synced (#270, listing snapshot now 132 routes); analytics moved with the new move tool; one backend image pinned to `uv.lock`; compose runs analytics from it with `ENABLED_MODULES=analytics`. Booting the real image found 3 bugs (FastAPI version drift → every module route 404; path-less routes dropped; include_router lifespan wrapping), all fixed with tests. ⚠️ The services' Dockerfiles on `main` share the version-drift exposure (see Risks).
- **2026-11-30** — Phase 2 PR 2 (#274, stacked on #272): notification moved, the first module with Celery. Its five tasks keep their names and the `notification-service` queue on the shared app (beat entry via `SPEC`); routing test now asserts the shared app and the route. Found: (1) Celery shares tasks across apps, so leaving the service's own app in place passed every contract test while binding tasks to a second app; (2) two modules' `tests/integration/__init__.py` both imported as `integration.conftest` under importlib mode, which broke collection; the move tool now drops empty test markers; (3) compose's notification API container only ever received `UNSUBSCRIBE_SECRET` (no `DATABASE_URL`/`REDIS_URL`/`JWT_SECRET`); the moved entry repeats the defaults like analytics. Also SCRUM-255 (#273, `main`): fonts self-hosted after Google Fonts downloads broke the Vercel preview on #272; merge `main` in once it lands.
- **2026-11-30** — #272, #274 and #275 merged. The stack landed through #272 (#275 into the notification branch, #274 into the analytics branch, then #272 here), so analytics, notification and SCRUM-257 arrived together. SCRUM-257 (#275): a push subscription is accepted only on a browser push service's own host, checked at registration and again before every send, with the host urllib3 will actually connect to compared against the host that was checked; the sender never follows a redirect. ⚠️ `main`'s `services/notification-service` still has the hole; port the fix if `main` is redeployed before Phase 7. `main` merged in (SCRUM-255 self-hosted fonts, #273), so this branch's frontend builds no longer download Google Fonts. Next module: loan.
- **2026-12-01** — Phase 2 PR 3 (#277): loan moved. Its one task, the loan-status poll, keeps its name (`app.tasks.loan_poll.poll_pending_loan_status`) and the `loan-service` queue on the shared app; its beat entry moved to `SPEC.beat_schedule`, still read from `LOAN_POLL_INTERVAL_SECONDS`. Loan is the first moved module with its own beat container: compose's `loan-celery-beat` now runs `celery -A maiplot.worker beat` from the backend image, and CI's image check asserts the beat entries as well as the tasks. The image was not booted locally for this PR (PyPI downloads timed out, then the retry was stopped for low memory); CI's build-backend job is the boot check. Still to do locally: beat publishing the poll onto `loan-service` and a loan worker running it. Loan's sends to other modules (`notifications.dispatch`, and transaction's `payments.credit_loan_disbursement` / `transactions.advance_loan_decision`) are unchanged apart from import paths: same names, same explicit queues, same error handling. Found: compose's loan API container had no `DATABASE_URL` / `REDIS_URL` / `JWT_SECRET` without the override file (the same gap notification had); the moved entry repeats the defaults. No new dependencies: the backend already declared everything loan imports.
