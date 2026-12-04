"""The nightly schedule canary resolves dependencies in a 2-day window; every other run keeps its own.

A run started by hand installs the tree uv.lock pins. The nightly schedule run resolves afresh, and
used to do so inside the project's own ``[tool.uv] exclude-newer`` cooldown, the same window the
lock refresh and the deployed hosts use, so it could not see a breaking release before they did.
It now passes ``--exclude-newer "2 days"`` to ``uv pip install`` and to pip-audit's
``uv pip compile``. These tests run the workflow's own step scripts against a sample project with a
fake ``uv`` on PATH that records its argv: a copy of the logic would pass while the workflow
drifted.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any, cast

import pytest
import yaml

pytestmark = [
    pytest.mark.skipif(sys.version_info < (3, 11), reason="the steps' tomllib needs 3.11+"),
    pytest.mark.skipif(os.name == "nt", reason="the fake uv is a shebang script"),
]

CICD = Path(__file__).resolve().parents[1] / ".github" / "workflows" / "default_cicd_public.yml"
WINDOW = ["--exclude-newer", "2 days"]

PROJECT = """\
[project]
name = "sample"
version = "0.0.1"
dependencies = []

[project.optional-dependencies]
dev = ["pytest"]
"""

# Records each call as one JSON line and creates the file an `-o PATH` names, which the steps read.
FAKE = """\
#!{python}
import json, os, sys
with open(os.environ["FAKE_LOG"], "a", encoding="utf-8") as log:
    log.write(json.dumps([os.path.basename(sys.argv[0]), *sys.argv[1:]]) + "\\n")
if "-o" in sys.argv:
    open(sys.argv[sys.argv.index("-o") + 1], "w", encoding="utf-8").close()
"""


def _script(prefix: str) -> str:
    workflow = cast("dict[str, Any]", yaml.safe_load(CICD.read_text(encoding="utf-8")))
    steps = cast("list[dict[str, Any]]", workflow["jobs"]["test"]["steps"])
    return cast("str", next(s for s in steps if str(s.get("name", "")).startswith(prefix))["run"])


def _calls(tmp_path: Path, step: str, *, event: str, lock: bool) -> list[list[str]]:
    project = tmp_path / "project"
    project.mkdir()
    (project / "pyproject.toml").write_text(PROJECT, encoding="utf-8")
    if lock:
        (project / "uv.lock").write_text("version = 1\n", encoding="utf-8")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name in ("uv", "pip-audit"):
        fake = bin_dir / name
        fake.write_text(FAKE.format(python=sys.executable), encoding="utf-8")
        fake.chmod(0o755)
    log = tmp_path / "calls.jsonl"
    env = {
        **os.environ,
        "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
        "FAKE_LOG": str(log),
        "GITHUB_EVENT_NAME": event,
    }
    done = subprocess.run(
        [sys.executable, "-c", _script(step)],
        cwd=project,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]


def _resolving(calls: list[list[str]], verb: str) -> list[list[str]]:
    return [c for c in calls if c[:3] == ["uv", "pip", verb]]


@pytest.mark.parametrize("lock", [True, False])
def test_the_schedule_install_resolves_in_the_2_day_window(tmp_path: Path, lock: bool) -> None:
    """With or without a lock, the canary resolves afresh, and in the canary's window."""
    calls = _calls(tmp_path, "Install dev deps", event="schedule", lock=lock)

    installs = _resolving(calls, "install")
    assert len(installs) == 1
    at = installs[0].index("--exclude-newer")
    assert installs[0][at : at + 2] == WINDOW
    assert not [c for c in calls if c[:2] == ["uv", "export"]]


def test_a_dispatched_run_installs_the_lock_with_no_window(tmp_path: Path) -> None:
    calls = _calls(tmp_path, "Install dev deps", event="workflow_dispatch", lock=True)

    assert [c for c in calls if c[:2] == ["uv", "export"]]
    assert all("--exclude-newer" not in c for c in calls)


def test_a_lockless_project_outside_the_schedule_keeps_its_own_cooldown(tmp_path: Path) -> None:
    calls = _calls(tmp_path, "Install dev deps", event="push", lock=False)

    assert len(_resolving(calls, "install")) == 1
    assert all("--exclude-newer" not in c for c in calls)


def test_the_schedule_audit_compiles_in_the_same_window(tmp_path: Path) -> None:
    """pip-audit must audit the tree the canary installed, so it resolves in the same window."""
    calls = _calls(tmp_path, "Run pip-audit", event="schedule", lock=True)

    compiles = _resolving(calls, "compile")
    assert len(compiles) == 1
    at = compiles[0].index("--exclude-newer")
    assert compiles[0][at : at + 2] == WINDOW
    assert [c for c in calls if c[0] == "pip-audit"]


def test_a_dispatched_audit_exports_the_lock_with_no_window(tmp_path: Path) -> None:
    calls = _calls(tmp_path, "Run pip-audit", event="workflow_dispatch", lock=True)

    assert [c for c in calls if c[:2] == ["uv", "export"]]
    assert all("--exclude-newer" not in c for c in calls)
