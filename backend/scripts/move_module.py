"""Move one microservice into the monolith as a module (SCRUM-253 Phase 2).

    python backend/scripts/move_module.py <service-dir-name> <module-name>
    e.g. python backend/scripts/move_module.py analytics-service analytics

What it does, all with `git mv`/`git rm` so history follows the files:
  services/<svc>/app/         -> backend/maiplot/<name>/
  services/<svc>/migrations/  -> backend/maiplot/<name>/migrations/
  services/<svc>/alembic.ini  -> backend/maiplot/<name>/alembic.ini
  services/<svc>/tests/       -> backend/tests/<name>/
drops the tests' empty `__init__.py` markers, rewrites `app.` imports and
import-path strings to `maiplot.<name>.`,
points telemetry at maiplot.core.telemetry, deletes the module's own
telemetry.py and everything left in services/<svc>/ (Dockerfile,
pyproject.toml, the sys.path-hack conftest.py; all preserved at tag
microservices-v1), and prints every line that still needs a human look.

Celery task names (from the service's contract snapshot) are never
rewritten: tasks already queued in Redis are addressed by those strings.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]

_FROM = re.compile(r"(?m)^(\s*)from app(?=[\s.])")
_IMPORT_DOTTED = re.compile(r"(?m)^(\s*)import app\.")
# A plain (non f-) string literal that starts with "app." up to its closing quote.
_STRING = re.compile(r"""(?<![\w])(?<![fF])(["'])app\.([^"'\s]*)\1""")
_FSTRING = re.compile(r"""[fF](["'])app\.""")
_BARE_IMPORT = re.compile(r"(?m)^\s*import app\s*$")


def rewrite_source(text: str, name: str, keep: frozenset[str]) -> str:
    """Rewrite one file's `app` imports for module `name`, leaving `keep` alone."""
    target = f"maiplot.{name}"
    text = _FROM.sub(rf"\1from {target}", text)
    text = _IMPORT_DOTTED.sub(rf"\1import {target}.", text)

    def _string(match: re.Match[str]) -> str:
        quote, rest = match.group(1), match.group(2)
        if f"app.{rest}" in keep:
            return match.group(0)
        return f"{quote}{target}.{rest}{quote}"

    text = _STRING.sub(_string, text)
    return text.replace(f"{target}.telemetry", "maiplot.core.telemetry")


def leftovers(text: str, keep: frozenset[str]) -> list[tuple[int, str]]:
    """Lines a human must look at after rewriting: a bare `import app`, an
    f-string that builds an `app.` path, or an `app.` literal that survived."""
    flagged = []
    for number, line in enumerate(text.splitlines(), start=1):
        survived = [m for m in _STRING.finditer(line) if f"app.{m.group(2)}" not in keep]
        if _BARE_IMPORT.match(line) or _FSTRING.search(line) or survived:
            flagged.append((number, line.strip()))
    return flagged


def _keep_for(repo: Path, service: str) -> frozenset[str]:
    snapshots = repo / "backend" / "tests" / "contract" / "snapshots"
    snapshot = json.loads((snapshots / f"{service}.json").read_text(encoding="utf-8"))
    celery = snapshot["celery"] or {"tasks": [], "beat": {}}
    return frozenset(celery["tasks"]) | {entry["task"] for entry in celery["beat"].values()}


def main(service: str, name: str, repo: Path = REPO) -> None:
    def _git(*args: str) -> None:
        subprocess.run(["git", *args], cwd=repo, check=True)

    src = repo / "services" / service
    package = repo / "backend" / "maiplot" / name
    tests = repo / "backend" / "tests" / name
    if not src.is_dir():
        sys.exit(f"{src} does not exist")
    if package.exists() or tests.exists():
        sys.exit(f"{package} or {tests} already exists; refusing to overwrite")

    _git("mv", f"services/{service}/app", f"backend/maiplot/{name}")
    _git("mv", f"services/{service}/migrations", f"backend/maiplot/{name}/migrations")
    _git("mv", f"services/{service}/alembic.ini", f"backend/maiplot/{name}/alembic.ini")
    _git("mv", f"services/{service}/tests", f"backend/tests/{name}")
    # Under backend/tests, pytest's importlib mode names a conftest inside a
    # package by its package path: every service's tests/integration/ would be
    # `integration.conftest`, and the second module to arrive fails collection.
    # Without the markers each file is named by its path, which is unique.
    for marker in sorted(tests.rglob("__init__.py")):
        if not marker.read_text(encoding="utf-8").strip():
            _git("rm", "-q", "-f", marker.relative_to(repo).as_posix())
    if (package / "telemetry.py").exists():
        # -f: `git mv` just staged this file, and plain `git rm` refuses staged
        # files. It is an unmodified copy, and the original stays at tag
        # microservices-v1.
        _git("rm", "-q", "-f", f"backend/maiplot/{name}/telemetry.py")
    remaining = subprocess.run(
        ["git", "ls-files", f"services/{service}"],
        cwd=repo,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.split()
    if remaining:
        _git("rm", "-q", "-r", "-f", f"services/{service}")
        print(f"removed from services/{service}: {', '.join(remaining)}")

    keep = _keep_for(repo, service)
    report: list[str] = []
    for path in sorted([*package.rglob("*.py"), *tests.rglob("*.py")]):
        with path.open(encoding="utf-8", newline="") as handle:
            original = handle.read()
        rewritten = rewrite_source(original, name, keep)
        if rewritten != original:
            with path.open("w", encoding="utf-8", newline="") as handle:
                handle.write(rewritten)
        for number, line in leftovers(rewritten, keep):
            report.append(f"{path.relative_to(repo)}:{number}: {line}")

    print(f"moved {service} -> maiplot.{name} ({len(keep)} Celery names protected)")
    print("lines that need a human look:" if report else "nothing left to review")
    for line in report:
        print(f"  {line}")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    main(sys.argv[1], sys.argv[2])
