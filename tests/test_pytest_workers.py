"""The test job runs pytest across processes exactly when bmk's ``make test`` would.

A project that lists pytest-xdist in its dev extra runs its suite in parallel locally, through bmk;
CI ran the same suite in one process, so a cell took two to three times as long as the suite
needed. The ``Choose pytest workers`` step applies bmk's own rule (bmk
``adapters/stagerunner/helpers/_parallel.py``): parallel only when the project's configured pytest
loads both pytest-xdist and pytest-cov, the worker count from ``[tool.scripts.test] workers``
(``1`` is serial), ``--dist loadgroup`` unless the project picks a mode, and a project's own ``-n``
left alone. These tests run that exact script against sample projects and read what it writes to
GITHUB_OUTPUT: a copy of the logic would pass while the workflow drifted.
"""

from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
from pathlib import Path
from typing import Any, cast

import pytest
import yaml

# The step parses pyproject.toml with tomllib (3.11+), and asks the project's pytest which plugins
# it loads, so the interpreter running these tests must have both plugins: the template's own dev
# extra lists them.
pytestmark = [
    pytest.mark.skipif(sys.version_info < (3, 11), reason="the step's tomllib needs 3.11+"),
    pytest.mark.skipif(
        importlib.util.find_spec("xdist") is None or importlib.util.find_spec("pytest_cov") is None,
        reason="the probe needs pytest-xdist and pytest-cov installed",
    ),
]

WORKFLOWS = Path(__file__).resolve().parents[1] / ".github" / "workflows"
CICD = WORKFLOWS / "default_cicd_public.yml"
WORKERS_STEP = "Choose pytest workers"


def _steps() -> list[dict[str, Any]]:
    workflow = cast("dict[str, Any]", yaml.safe_load(CICD.read_text(encoding="utf-8")))
    return cast("list[dict[str, Any]]", workflow["jobs"]["test"]["steps"])


def _step(name: str) -> dict[str, Any]:
    return next(s for s in _steps() if s.get("name") == name)


# pytest 9.2.0 builds Node.nodeid from a structured id and never reads _nodeid, which is where
# pytest-xdist 3.8.0 writes an item's group (pytest-xdist issue #1386), so --dist loadgroup spreads
# every xdist_group over all workers and the run stays green; pytest-xdist 3.9.0 no longer renames.
# Each sample project carries a conftest that fixes both halves, whether its xdist renames and
# whether its pytest reads the rename, so the tests hold whichever releases the dev extra resolved:
# bmk raises the floors to the newest ones, and an unpinned test reads those releases' answer.
# The conftest puts itself in place of xdist.remote, whose source the step searches for the rename.
_XDIST_RENAMES = (
    "import sys\n"
    "import xdist\n"
    "def _group(item, name):\n"
    '    item._nodeid = f"{item.nodeid}@{name}"\n'
    'xdist.remote = sys.modules["xdist.remote"] = sys.modules[__name__]\n'
)
_XDIST_LEAVES_NODEIDS = (
    'import sys\nimport xdist\nxdist.remote = sys.modules["xdist.remote"] = sys.modules[__name__]\n'
)
_PYTEST_READS_STRUCTURED_IDS = (
    'from _pytest.nodes import Node\nNode.nodeid = property(lambda self: "structured-id")\n'
)
_NODEID_IGNORES_RENAME = _XDIST_RENAMES + _PYTEST_READS_STRUCTURED_IDS
_NO_RENAME_TO_IGNORE = _XDIST_LEAVES_NODEIDS + _PYTEST_READS_STRUCTURED_IDS
_NODEID_HONOURS_RENAME = _XDIST_RENAMES + (
    "from _pytest.nodes import Node\n"
    "_structured = Node.nodeid\n"
    "Node.nodeid = property(\n"
    '    lambda self: self.__dict__.get("_nodeid") or _structured.fget(self)\n'
    ")\n"
)


def _run(
    tmp_path: Path, pyproject: str, conftest: str = _NODEID_HONOURS_RENAME
) -> tuple[subprocess.CompletedProcess[str], dict[str, str]]:
    """Run the step as GitHub's ``shell: python`` does, in a project holding ``pyproject``."""
    (tmp_path / "pyproject.toml").write_text(pyproject, encoding="utf-8")
    (tmp_path / "conftest.py").write_text(conftest, encoding="utf-8")
    output = tmp_path / "github_output"
    output.write_text("", encoding="utf-8")
    script = tmp_path.parent / f"{tmp_path.name}-step.py"
    script.write_text(str(_step(WORKERS_STEP)["run"]), encoding="utf-8")
    env = {
        k: v for k, v in os.environ.items() if k not in {"PYTEST_ADDOPTS", "PYTEST_XDIST_WORKER"}
    }
    result = subprocess.run(
        [sys.executable, str(script)],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        encoding="utf-8",
        env={**env, "GITHUB_OUTPUT": str(output), "PYTEST_CI_EXCLUDES": _CI_EXCLUDES},
        check=False,
    )
    lines = output.read_text(encoding="utf-8").splitlines()
    return result, dict(line.split("=", 1) for line in lines if "=" in line)


PROJECT = '[project]\nname = "x"\nversion = "0"\n'
# What the job excludes, as extract-metadata builds it for a project with no pytest-exclude-markers.
_CI_EXCLUDES = "not local_only"


def _with_addopts(addopts: str, extra: str = "") -> str:
    return f'{PROJECT}\n[tool.pytest.ini_options]\naddopts = "{addopts}"\n{extra}'


def test_a_project_whose_pytest_loads_xdist_and_cov_runs_on_every_core(tmp_path: Path) -> None:
    result, out = _run(tmp_path, PROJECT)
    assert result.returncode == 0, result.stdout + result.stderr
    assert out["args"] == "-n auto --dist loadgroup"


def test_a_worker_count_from_tool_scripts_test_is_passed_through(tmp_path: Path) -> None:
    result, out = _run(tmp_path, f"{PROJECT}\n[tool.scripts.test]\nworkers = 3\n")
    assert result.returncode == 0, result.stdout + result.stderr
    assert out["args"] == "-n 3 --dist loadgroup"


def test_workers_1_keeps_the_suite_in_one_process(tmp_path: Path) -> None:
    result, out = _run(tmp_path, f"{PROJECT}\n[tool.scripts.test]\nworkers = 1\n")
    assert result.returncode == 0, result.stdout + result.stderr
    assert out["args"] == ""


def test_workers_1_overrides_a_projects_own_n_with_n_0(tmp_path: Path) -> None:
    result, out = _run(tmp_path, _with_addopts("-n 4", "\n[tool.scripts.test]\nworkers = 1\n"))
    assert result.returncode == 0, result.stdout + result.stderr
    assert out["args"] == "-n 0"


def test_a_projects_own_n_is_left_alone(tmp_path: Path) -> None:
    result, out = _run(tmp_path, _with_addopts("-n 2"))
    assert result.returncode == 0, result.stdout + result.stderr
    assert out["args"] == ""


def test_a_projects_own_dist_mode_is_kept(tmp_path: Path) -> None:
    result, out = _run(tmp_path, _with_addopts("--dist loadfile"))
    assert result.returncode == 0, result.stdout + result.stderr
    assert out["args"] == "-n auto"


def test_a_project_that_blocks_xdist_stays_serial(tmp_path: Path) -> None:
    result, out = _run(tmp_path, _with_addopts("-p no:xdist"))
    assert result.returncode == 0, result.stdout + result.stderr
    assert out["args"] == ""
    assert "serial" in result.stdout


def test_a_project_that_blocks_pytest_cov_stays_serial(tmp_path: Path) -> None:
    # The test job always measures coverage, and only pytest-cov carries it into the workers.
    result, out = _run(tmp_path, _with_addopts("-p no:pytest_cov"))
    assert result.returncode == 0, result.stdout + result.stderr
    assert out["args"] == ""


def test_a_pytest_that_drops_xdist_group_marks_stays_serial(tmp_path: Path) -> None:
    result, out = _run(tmp_path, PROJECT, conftest=_NODEID_IGNORES_RENAME)
    assert result.returncode == 0, result.stdout + result.stderr
    assert out["args"] == ""
    assert "pytest runs serial" in result.stdout
    assert "#1386" in result.stdout


def test_an_xdist_that_no_longer_renames_runs_in_parallel(tmp_path: Path) -> None:
    result, out = _run(tmp_path, PROJECT, conftest=_NO_RENAME_TO_IGNORE)
    assert result.returncode == 0, result.stdout + result.stderr
    assert out["args"] == "-n auto --dist loadgroup"


def test_a_pytest_that_drops_xdist_group_marks_overrides_a_projects_own_n(tmp_path: Path) -> None:
    result, out = _run(tmp_path, _with_addopts("-n 4"), conftest=_NODEID_IGNORES_RENAME)
    assert result.returncode == 0, result.stdout + result.stderr
    assert out["args"] == "-n 0"


@pytest.mark.parametrize("bad", ['"many"', "0", "true", "-2"])
def test_a_worker_setting_that_is_no_count_fails_the_step(tmp_path: Path, bad: str) -> None:
    result, out = _run(tmp_path, f"{PROJECT}\n[tool.scripts.test]\nworkers = {bad}\n")
    assert result.returncode == 1
    assert "::error::" in result.stdout
    assert "[tool.scripts.test] workers" in result.stdout
    assert "args" not in out


def test_the_step_names_the_machine_it_runs_on(tmp_path: Path) -> None:
    # A cell's runtime depends on the runner's CPU as much as on the code, so the log says which.
    result, _ = _run(tmp_path, PROJECT)
    assert f"{os.cpu_count()} CPUs" in result.stdout


def test_the_step_runs_on_every_os_after_the_dev_deps_and_before_pytest() -> None:
    names = [s.get("name") for s in _steps()]
    step = _step(WORKERS_STEP)
    assert (
        names.index("Install dev deps")
        < names.index(WORKERS_STEP)
        < names.index("Run pytest (tests + coverage)")
    )
    assert "if" not in step
    assert step.get("shell") == "python"
    assert step.get("id") == "workers"


def test_pytest_receives_the_chosen_arguments() -> None:
    run = str(_step("Run pytest (tests + coverage)")["run"])
    assert "${{ steps.workers.outputs.args }}" in run


def test_pytest_is_told_where_its_coverage_data_goes() -> None:
    # pytest-cov fixes its data file before any conftest runs, and pytest-xdist workers start
    # later and inherit the environment. A conftest that sets COVERAGE_FILE therefore sends the
    # workers' data somewhere the controller never combines from: every test passes and the total
    # reads 0% wherever the conftest's path differs from the configured one (Windows, where
    # tempfile.gettempdir() is not /tmp). Setting it before pytest starts makes both agree.
    env = _step("Run pytest (tests + coverage)").get("env", {})
    assert env.get("COVERAGE_FILE") == "${{ runner.temp }}/.coverage"


# pytest's -m is an argparse "store" option: the last one wins, so the -m this job passes replaces
# an -m the project keeps in [tool.pytest.ini_options] addopts, and tests the project excludes from
# its own runs ran in CI anyway (a project with addopts -m "not slow" ran its slow suite). The step
# asks the project's pytest which -m its configuration ends up with - pytest has merged addopts and
# PYTEST_ADDOPTS by then - and combines it with what CI excludes, as bmk 3.32.0's make test does.
def test_a_project_without_its_own_marker_expression_gets_the_ci_exclusion(tmp_path: Path) -> None:
    result, out = _run(tmp_path, PROJECT)
    assert result.returncode == 0, result.stdout + result.stderr
    assert out["markexpr"] == _CI_EXCLUDES


def test_a_projects_own_marker_expression_is_combined_with_the_ci_exclusion(tmp_path: Path) -> None:
    result, out = _run(tmp_path, _with_addopts("-m 'not slow'"))
    assert result.returncode == 0, result.stdout + result.stderr
    assert out["markexpr"] == f"(not slow) and ({_CI_EXCLUDES})"


def test_a_test_the_project_excludes_stays_excluded_when_pytest_runs_with_the_chosen_expression(
    tmp_path: Path,
) -> None:
    tests = tmp_path / "tests"
    tests.mkdir()
    (tests / "test_sample.py").write_text(
        "import pytest\n\n"
        "def test_fast():\n    pass\n\n"
        "@pytest.mark.slow\ndef test_slow():\n    raise AssertionError('a slow test ran')\n",
        encoding="utf-8",
    )
    pyproject = _with_addopts("-m 'not slow' -p no:cacheprovider", 'markers = ["slow: excluded"]\n')
    result, out = _run(tmp_path, pyproject)
    assert result.returncode == 0, result.stdout + result.stderr

    def pytest_with(markexpr: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [
                sys.executable,
                "-m",
                "pytest",
                "-n",
                "0",
                "-p",
                "no:randomly",
                "-m",
                markexpr,
                "tests",
            ],
            cwd=tmp_path,
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )

    chosen = pytest_with(out["markexpr"])
    assert chosen.returncode == 0, chosen.stdout + chosen.stderr
    # The control: the bare exclusion, which the job passed before, runs the project's slow test.
    assert pytest_with(_CI_EXCLUDES).returncode == 1


def test_pytest_receives_the_chosen_marker_expression_through_the_environment() -> None:
    # Through the environment rather than an inline ${{ }} expression, so a quote in a project's
    # own expression cannot end the shell word early.
    step = _step("Run pytest (tests + coverage)")
    assert step.get("env", {}).get("PYTEST_MARKEXPR") == "${{ steps.workers.outputs.markexpr }}"
    assert '-m "$PYTEST_MARKEXPR"' in str(step["run"])
    # $PYTEST_MARKEXPR is the environment variable only in bash; PowerShell, the Windows default,
    # reads it as an unset PowerShell variable and passes an empty -m.
    assert step.get("shell") == "bash"


def test_the_workers_step_is_told_what_ci_excludes() -> None:
    env = _step(WORKERS_STEP).get("env", {})
    assert env.get("PYTEST_CI_EXCLUDES") == "${{ env.PYTEST_MARKER_EXPR }}"
