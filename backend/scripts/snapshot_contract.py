"""Record each microservice's public contract into backend/tests/contract/snapshots/.

Run from the repo root while services/ still matches tag `microservices-v1`:

    python backend/scripts/snapshot_contract.py

with the services' dependencies importable (`uv run`, or PYTHONPATH pointing at
an installed copy of the lockfile). Each service is imported in its own
subprocess because all eight ship a top-level package called `app`. The
snapshots are generated once and committed; the contract tests compare every
moved module against them, so regenerate them only on purpose.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import textwrap
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[2]
BACKEND = REPO / "backend"
SERVICES = REPO / "services"
OUT = BACKEND / "tests" / "contract" / "snapshots"

# Executed inside each service directory. Writes to the file named in argv[1]
# rather than stdout, because importing a service may log to stdout.
_DUMP = textwrap.dedent(
    """
    import json
    import sys

    from maiplot.core.contract import extract_celery, extract_routes
    from app.main import app

    record = {"routes": extract_routes(app, "app"), "celery": None}
    try:
        from app.celery_app import celery_app
    except ModuleNotFoundError as exc:
        if exc.name != "app.celery_app":
            raise
    else:
        celery_app.loader.import_default_modules()
        record["celery"] = {
            "queue": celery_app.conf.task_default_queue,
            **extract_celery(celery_app, "app"),
        }
    with open(sys.argv[1], "w", encoding="utf-8") as handle:
        json.dump(record, handle)
    """
)

# A minimal environment so every setting takes its default, exactly as the
# contract tests will see them. Only what Python needs to run on each OS.
_PASSTHROUGH = ("PATH", "SYSTEMROOT", "TEMP", "TMP", "HOME", "USERPROFILE", "LOCALAPPDATA")


def snapshot(service_dir: Path) -> dict[str, Any]:
    env = {key: value for key in _PASSTHROUGH if (value := os.environ.get(key))}
    env["PYTHONPATH"] = os.pathsep.join(
        part for part in (str(service_dir), str(BACKEND), os.environ.get("PYTHONPATH", "")) if part
    )
    env["OTEL_SDK_DISABLED"] = "true"
    with tempfile.TemporaryDirectory() as scratch:
        out_file = Path(scratch) / "contract.json"
        subprocess.run(
            [sys.executable, "-c", _DUMP, str(out_file)],
            cwd=service_dir,
            env=env,
            check=True,
        )
        record: dict[str, Any] = json.loads(out_file.read_text(encoding="utf-8"))
    return {"service": service_dir.name, **record}


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    total = 0
    for service_dir in sorted(p for p in SERVICES.iterdir() if (p / "app" / "main.py").exists()):
        record = snapshot(service_dir)
        (OUT / f"{service_dir.name}.json").write_text(
            json.dumps(record, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n"
        )
        celery = record["celery"]
        total += len(record["routes"])
        print(
            f"{service_dir.name}: {len(record['routes'])} routes, "
            + (f"{len(celery['tasks'])} tasks on {celery['queue']}" if celery else "no celery")
        )
    print(f"total routes: {total}")


if __name__ == "__main__":
    main()
