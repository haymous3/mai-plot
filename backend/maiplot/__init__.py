"""Maiplot backend — the modular monolith (SCRUM-253).

Every former microservice lives here as a module (`maiplot.<name>`) that is
still a complete FastAPI app of its own. `maiplot.main` serves the enabled
modules behind one ASGI dispatcher, `maiplot.worker` runs their Celery tasks,
and `maiplot.migrate` runs their Alembic histories. `ENABLED_MODULES` decides
which modules a process loads, so the same image can be split back into
separate services. See docs/modular-monolith-migration.md.
"""
