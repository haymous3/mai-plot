# SCRUM-253 Phase 2, PR 1 — Move analytics + the reusable move recipe

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** analytics-service becomes the first module of the monolith (`maiplot.analytics`), behaving exactly as before. Along the way, build the tooling and infrastructure that the other seven moves reuse.

**Architecture:** Move code with minimal edits (Phase 1 design: each module is still its own FastAPI app). A tested script does the mechanical part: `git mv` and rewriting `app.` imports. The `analytics-service` container keeps its name and port, but now runs the monolith image with `ENABLED_MODULES=analytics` (split mode). Kong and the frontend don't change.

**Tech Stack:** same as Phase 1; Docker (python:3.12-slim).

**Spec:** `docs/modular-monolith-migration.md` (Phase 2 + invariants). Phase 1 plan: `docs/plans/2026-11-29-scrum-253-phase-1-skeleton.md`.

## Global Constraints

- Branch `feature/SCRUM-253-p2-analytics` off the integration branch; PR into `feature/SCRUM-253-modular-monolith`.
- Invariants from the spec: public routes, Celery task names and queues, each module's Alembic history and version table, env var names, and per-module Settings are all unchanged.
- **Moves are verbatim except for three edits:** (1) `app.` → `maiplot.<name>.` in imports and in patch/import strings; (2) the module's copy of `telemetry.py` is deleted and imports point at `maiplot.core.telemetry`; (3) the service-root `conftest.py` (a sys.path hack for the shared `app` name) is deleted. Any other change needs a ledger ruling.
- **The module keeps its own `db.py`.** Its tests override `DATABASE_URL` and clear the module's own settings cache, so pointing it at `maiplot.core.db` now would silently change which database the tests hit. Moving to the shared engine is a separate step once every module has moved (added to the tracker's Phase 3).
- Celery task-name strings are never rewritten (analytics has none; the tool must still protect them for later modules).
- Test layout: `backend/tests/<name>/` mirrors the old `tests/`. Importlib mode, so identical file names in different modules are fine.

## Review Focus

1. **A string that only looks like an import** (`"app.tasks.x.y"` task names, or an `"app"` inside SQL or prose): the move tool must leave Celery task names alone. Test in Task 3.
2. **`mock.patch("app.services.x.y")` targets in tests**: these must be rewritten, or the patch silently targets nothing and the test passes for the wrong reason. Test in Task 3.
3. **Integration tests silently skipping** because Postgres is down: CI must show the analytics integration tests ran, not skipped. Verify in the CI log in Task 6.
4. **The analytics container booting the wrong thing** (all modules, or no modules): with `ENABLED_MODULES=analytics`, `/health` must list exactly `["analytics"]`. Test in Task 2 and in compose.
5. **The same Celery task name defined by two modules**: one shared registry would silently keep only the last one. Guard in Task 5.

---

### Task 1: Sync `main`, refresh the listing snapshot, tick Phase 1

**Files:** merge `origin/main`; regenerate `backend/tests/contract/snapshots/*.json`; modify `backend/tests/contract/test_contract.py` (route total), `docs/modular-monolith-migration.md`, `plan.md`.

- [ ] Branch from the integration branch, then `git merge origin/main`. This brings in #270 (listing photos: listing-service routes + Kong).
- [ ] Regenerate the snapshots with `python backend/scripts/snapshot_contract.py`. Expected: only `listing-service.json` changes (+`GET /listings/media/{media_id}`), and the total becomes 132.
- [ ] Update the total in `test_snapshots_cover_exactly_the_known_modules` to the new number, with a comment naming #270.
- [ ] Tick the Phase 1 boxes in the tracker (#271 merged), and note in the tracker's rules: "a backend change merged into `main` during the freeze → merge `main` in and regenerate that service's snapshot before it moves".
- [ ] Run `cd backend && pytest`: all green. Commit `chore(SCRUM-253): sync main (#270), refresh listing snapshot, tick Phase 1`.

### Task 2: One backend image

**Files:** Create `backend/Dockerfile`, `backend/.dockerignore`; Test `backend/tests/core/test_image_entrypoint.py`

**Interfaces:** The image's default `CMD` is `uvicorn --factory maiplot.main:create_app --host 0.0.0.0 --port 8000`. Worker and scheduler run with an overridden command (`celery -A maiplot.worker worker|beat`). `HEALTHCHECK` hits `/health`. Build context `./backend`, `pip install .`, the same way as the services. Module `alembic.ini` and `migrations/` ship inside the package (hatchling includes non-Python files under `maiplot/`).

- [ ] **Test (failing first):** `test_wheel_includes_module_data_files` builds the wheel with `hatchling` into `tmp_path`. Its file list must contain `maiplot/__init__.py`; once analytics exists, it must also contain `maiplot/analytics/alembic.ini` and `maiplot/analytics/migrations/env.py` (parametrized over `available_modules()`).
- [ ] **Test:** `test_factory_with_one_enabled_module_lists_only_it`: with `ENABLED_MODULES` set to each available module, `/health` → `modules == [that module]` (Review Focus 4).
- [ ] Write the Dockerfile. Locally: `docker build ./backend` and boot it with `ENABLED_MODULES=analytics` if Docker can be started; otherwise CI's build job is the check (ledger ruling).
- [ ] Commit `feat(SCRUM-253): one backend image (api default, worker/beat by command)`.

### Task 3: The move tool

**Files:** Create `backend/scripts/move_module.py`; Test `backend/tests/core/test_move_module.py`

**Interfaces:** `rewrite_source(text: str, name: str, keep: frozenset[str]) -> str` (a pure function), and `main(service: str, name: str) -> None`. `main` does `git mv` of `app/` → `backend/maiplot/<name>/`, `migrations/` → `backend/maiplot/<name>/migrations/`, `alembic.ini` → `backend/maiplot/<name>/alembic.ini` and `tests/` → `backend/tests/<name>/`. It then rewrites every moved `.py` file, deletes the module's `telemetry.py` and the service-root `conftest.py`, and prints every remaining line containing a bare `app` token for manual review. `keep` = the service's snapshot task names plus beat task values.

Rewrite rules, applied to code and to string literals:
- `from app import x` → `from maiplot.<name> import x`
- `from app.<p> import` / `import app.<p>` → `maiplot.<name>.<p>`
- a string literal starting with `app.` (patch targets, `importlib` paths, `"app.main:app"`) → `maiplot.<name>.` …, **unless the full literal is in `keep`**
- `maiplot.<name>.telemetry` → `maiplot.core.telemetry`

- [ ] **Failing tests:**
  - `test_rewrites_from_and_import_forms`
  - `test_rewrites_patch_target_strings` (`patch("app.services.x.y")`) (Review Focus 2)
  - `test_keeps_celery_task_names` (`send_task("app.tasks.lock_sweep.run_lock_sweep")` unchanged when listed in `keep`) (Review Focus 1)
  - `test_leaves_unrelated_words` (`"application"`, `webapp.`, `self.app.state`, `from apps import`)
  - `test_telemetry_points_at_core`
  - `test_idempotent` (rewriting twice == rewriting once)
- [ ] Implement: a regex over `(?<![\w.])app(?=\.)` in import statements and quoted literals; the `keep` check applies to whole string literals. → PASS.
- [ ] Commit `feat(SCRUM-253): move_module tool (git mv + import rewrite)`.

### Task 4: Move analytics

**Files:** Run `python backend/scripts/move_module.py analytics-service analytics`. Create `backend/maiplot/analytics/module.py`. Modify `backend/pyproject.toml` (add `pyjwt>=2.9`, analytics' only dependency the backend doesn't already have), the workspace lockfile (`uv lock`), and `backend/tests/analytics/conftest.py` (the shared-fixture copy, its imports rewritten). Delete the rest of `services/analytics-service/` (Dockerfile, pyproject.toml).

**Interfaces:** `SPEC = ModuleSpec(name="analytics", package="maiplot.analytics", app="maiplot.analytics.main:app", alembic_ini=Path(__file__).parent / "alembic.ini")`. No tasks, no beat.

- [ ] Run the tool; review its "remaining `app`" report line by line and record any ambiguous hit as a ruling.
- [ ] `cd backend && pytest tests/analytics tests/contract`: analytics unit tests pass; **contract tests now activate** for analytics (routes == snapshot, no Celery, dispatcher parity) and pass. Integration tests pass or skip locally depending on Postgres (Review Focus 3 is checked in CI).
- [ ] `mypy maiplot tests` clean (the module now type-checks inside the backend package).
- [ ] Commit `feat(SCRUM-253): move analytics-service into maiplot.analytics`.

### Task 5: Infrastructure follows the module

**Files:** `docker-compose.yml`, `.github/workflows/ci.yml`, `backend/pyproject.toml` (import-linter), `backend/tests/contract/test_contract.py`

- [ ] **compose:** `analytics-service` now builds `./backend`, keeps `container_name`, port `8018:8000` and the fastapi defaults, and adds `ENABLED_MODULES: analytics`. Kong's upstream (`analytics-service:8000`) is unchanged.
- [ ] **CI:** remove `analytics-service` from the changes job's `ALL` list (its Docker build would fail on the missing directory); add a `Build backend image` job (`docker buildx build ./backend`, same retry pattern) that runs whenever services or backend change. mypy and pytest already cover `backend/`. The services loop simply no longer includes analytics.
- [ ] **import-linter:** add `forbidden` (source `maiplot.core` → forbidden `maiplot.analytics`) and an `independence` contract over the moved modules (`["maiplot.analytics"]`, extended by every later move).
- [ ] **Contract guard (Review Focus 5):** `test_task_names_unique_across_services`: every task name across all snapshots appears once.
- [ ] render.yaml still points at `services/analytics-service`. It deploys from `main` only, so it's left for Phase 4, but the tracker's Phase 4 gets an explicit line.
- [ ] Commit `ci(SCRUM-253): analytics runs from the backend image; build + boundary checks`.

### Task 6: Gate, tracker, PR, CI evidence

- [ ] Pre-push gate (last thing before committing): ruff check + format over `services/ backend/`, `mypy maiplot tests`, the full `backend` pytest, `lint-imports`.
- [ ] Tracker: Phase 2 table row 1 → "PR raised"; add the Phase 3 item "point every module's `db.py` at `maiplot.core.db`". Mirror in `plan.md`.
- [ ] Push, then open a PR into the integration branch.
- [ ] **CI evidence:** in the Test job log, `tests/analytics/integration` shows PASSED, not skipped (Review Focus 3). The Build backend image job is green. The migrations step shows `==> Migrating analytics-service` running through `maiplot.migrate`.
