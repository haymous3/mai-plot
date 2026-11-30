# One image for the whole backend (SCRUM-253 modular monolith).
#
# Default command serves the API. Worker and scheduler override it:
#   celery -A maiplot.worker worker --loglevel=INFO
#   celery -A maiplot.worker beat --loglevel=INFO
# Migrations: python -m maiplot.migrate
#
# ENABLED_MODULES picks which modules the process loads (default: all), so
# the same image also runs as any single former service (split mode). That is
# how docker-compose keeps the old service containers, ports and Kong
# upstreams while services move in one at a time.
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /srv

# Install EXACTLY the versions the tests ran against. requirements.lock.txt is
# exported from uv.lock (CI fails if it drifts):
#   uv export --frozen --no-hashes --no-header --package maiplot-backend \
#     --no-dev --no-emit-workspace -o backend/requirements.lock.txt
# A plain `pip install .` resolves the newest versions instead: the first
# build pulled FastAPI 0.165 against a lock of 0.136, whose include_router()
# no longer flattens routes, and every module route 404'd in the container.
COPY requirements.lock.txt ./
RUN pip install -r requirements.lock.txt

COPY pyproject.toml ./
# Each module's alembic.ini and migrations/ live inside its package, so this
# one COPY ships the code AND every module's migration history.
COPY maiplot/ ./maiplot/
RUN pip install --no-deps .

EXPOSE 8000

HEALTHCHECK --interval=10s --timeout=3s --start-period=10s --retries=3 \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://localhost:8000/health').status==200 else 1)"

CMD ["uvicorn", "--factory", "maiplot.main:create_app", "--host", "0.0.0.0", "--port", "8000"]
