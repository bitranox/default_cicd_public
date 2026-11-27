"""The test matrix runs macOS on the newest declared Python only, every other OS on all of them.

GitHub's macOS runners are slow, so a repository that lists `macos-latest` in `[tool.ci].os` gets
one macOS test job (the newest Python from its classifiers) instead of one per version. ubuntu and
windows keep the whole version list, plus an "X.Yt" cell for each version in `[tool.ci]
free-threaded`. The matrix is computed by a Python script inside the
workflow's `setup` job, so these tests run that exact script against a sample pyproject.toml and
read what it writes to GITHUB_OUTPUT: a copy of the logic would pass while the workflow drifted.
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

# The setup job runs this script on python-version "3.x" (the newest release), and the script
# imports tomllib, which exists from Python 3.11. On an older test interpreter the test would
# exercise a run that never happens in CI.
pytestmark = pytest.mark.skipif(
    sys.version_info < (3, 11), reason="the setup job runs on Python 3.x; tomllib needs 3.11+"
)

WORKFLOW = Path(__file__).resolve().parents[1] / ".github" / "workflows" / "default_cicd_public.yml"

ALL_OS = '["ubuntu-latest", "windows-latest", "macos-latest"]'


def _workflow() -> dict[str, Any]:
    return cast("dict[str, Any]", yaml.safe_load(WORKFLOW.read_text(encoding="utf-8")))


def _metadata_script() -> str:
    steps = cast("list[dict[str, Any]]", _workflow()["jobs"]["setup"]["steps"])
    return next(str(step["run"]) for step in steps if step.get("id") == "metadata")


def _run_setup(tmp_path: Path, *, versions: list[str], os_list: str) -> dict[str, str]:
    """Run the setup job's metadata script against a pyproject and return its outputs."""
    classifiers = ", ".join(f'"Programming Language :: Python :: {v}"' for v in versions)
    (tmp_path / "pyproject.toml").write_text(
        f'[project]\nname = "x"\nclassifiers = [{classifiers}]\n\n[tool.ci]\nos = {os_list}\n',
        encoding="utf-8",
    )
    output = tmp_path / "github_output"
    output.write_text("", encoding="utf-8")
    subprocess.run(
        [sys.executable, "-c", _metadata_script()],
        cwd=tmp_path,
        env={**os.environ, "GITHUB_OUTPUT": str(output)},
        check=True,
    )
    lines = output.read_text(encoding="utf-8").splitlines()
    return dict(line.split("=", 1) for line in lines if line)


def _include(outputs: dict[str, str]) -> list[tuple[str, str]]:
    entries = cast("list[dict[str, str]]", json.loads(outputs["matrix-include"]))
    return sorted((entry["os"], entry["python"]) for entry in entries)


def test_macos_runs_only_the_newest_python(tmp_path: Path) -> None:
    outputs = _run_setup(
        tmp_path, versions=["3.10", "3.11", "3.12", "3.13", "3.14", "3.15"], os_list=ALL_OS
    )

    include = _include(outputs)

    assert [pair for pair in include if pair[0] == "macos-latest"] == [("macos-latest", "3.15")]
    for os_name in ("ubuntu-latest", "windows-latest"):
        assert [py for name, py in include if name == os_name] == [
            "3.10",
            "3.11",
            "3.12",
            "3.13",
            "3.14",
            "3.15",
        ]


def test_newest_is_chosen_by_version_not_by_classifier_order(tmp_path: Path) -> None:
    outputs = _run_setup(tmp_path, versions=["3.15", "3.9", "3.10"], os_list=ALL_OS)

    assert outputs["python-latest"] == "3.15"
    assert [pair for pair in _include(outputs) if pair[0] == "macos-latest"] == [
        ("macos-latest", "3.15")
    ]


def test_without_macos_every_os_gets_every_version(tmp_path: Path) -> None:
    outputs = _run_setup(
        tmp_path, versions=["3.12", "3.13"], os_list='["ubuntu-latest", "windows-latest"]'
    )

    assert _include(outputs) == [
        ("ubuntu-latest", "3.12"),
        ("ubuntu-latest", "3.13"),
        ("windows-latest", "3.12"),
        ("windows-latest", "3.13"),
    ]


def test_the_test_job_takes_its_matrix_from_the_setup_include() -> None:
    workflow = _workflow()

    assert workflow["jobs"]["test"]["strategy"]["matrix"] == {
        "include": "${{ fromJSON(needs.setup.outputs.matrix-include) }}",
    }
    assert "matrix-include" in workflow["jobs"]["setup"]["outputs"]


FREE_THREADING = "Programming Language :: Python :: Free Threading :: 2 - Beta"


def _run_setup_raw(
    tmp_path: Path, *, versions: list[str], tool_ci: str, extra_classifiers: tuple[str, ...] = ()
) -> tuple[subprocess.CompletedProcess[str], dict[str, str]]:
    """Run the setup script; return the finished process and whatever it wrote to GITHUB_OUTPUT."""
    classifiers = [f"Programming Language :: Python :: {v}" for v in versions] + list(
        extra_classifiers
    )
    quoted = ", ".join(f'"{c}"' for c in classifiers)
    (tmp_path / "pyproject.toml").write_text(
        f'[project]\nname = "x"\nclassifiers = [{quoted}]\n\n[tool.ci]\n{tool_ci}\n',
        encoding="utf-8",
    )
    output = tmp_path / "github_output"
    output.write_text("", encoding="utf-8")
    proc = subprocess.run(
        [sys.executable, "-c", _metadata_script()],
        cwd=tmp_path,
        env={**os.environ, "GITHUB_OUTPUT": str(output)},
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    lines = output.read_text(encoding="utf-8").splitlines()
    return proc, dict(line.split("=", 1) for line in lines if line)


def test_free_threaded_versions_add_t_cells_beside_the_regular_ones(tmp_path: Path) -> None:
    proc, outputs = _run_setup_raw(
        tmp_path,
        versions=["3.14", "3.15"],
        tool_ci=f'os = {ALL_OS}\nfree-threaded = ["3.15"]',
        extra_classifiers=(FREE_THREADING,),
    )

    assert proc.returncode == 0, proc.stderr
    assert _include(outputs) == [
        ("macos-latest", "3.15"),
        ("ubuntu-latest", "3.14"),
        ("ubuntu-latest", "3.15"),
        ("ubuntu-latest", "3.15t"),
        ("windows-latest", "3.14"),
        ("windows-latest", "3.15"),
        ("windows-latest", "3.15t"),
    ]


def test_the_newest_python_stays_the_regular_build(tmp_path: Path) -> None:
    _, outputs = _run_setup_raw(
        tmp_path,
        versions=["3.15"],
        tool_ci='os = ["ubuntu-latest"]\nfree-threaded = ["3.15"]',
        extra_classifiers=(FREE_THREADING,),
    )

    assert outputs["python-latest"] == "3.15"


def test_free_threaded_without_its_classifier_warns(tmp_path: Path) -> None:
    proc, outputs = _run_setup_raw(
        tmp_path, versions=["3.15"], tool_ci='os = ["ubuntu-latest"]\nfree-threaded = ["3.15"]'
    )

    assert proc.returncode == 0, proc.stderr
    assert "::warning::" in proc.stdout
    assert "Free Threading" in proc.stdout
    assert ("ubuntu-latest", "3.15t") in _include(outputs)


def test_free_threaded_with_its_classifier_does_not_warn(tmp_path: Path) -> None:
    proc, _ = _run_setup_raw(
        tmp_path,
        versions=["3.15"],
        tool_ci='os = ["ubuntu-latest"]\nfree-threaded = ["3.15"]',
        extra_classifiers=(FREE_THREADING,),
    )

    assert "::warning::" not in proc.stdout


def test_a_free_threaded_version_must_also_be_a_declared_version(tmp_path: Path) -> None:
    proc, outputs = _run_setup_raw(
        tmp_path,
        versions=["3.14"],
        tool_ci='os = ["ubuntu-latest"]\nfree-threaded = ["3.15"]',
        extra_classifiers=(FREE_THREADING,),
    )

    assert proc.returncode != 0
    assert "3.15" in proc.stdout + proc.stderr
    assert "free-threaded" in proc.stdout + proc.stderr
    assert "matrix-include" not in outputs


@pytest.mark.parametrize("entry", ['"3.15t"', "3.15", '"3"'])
def test_a_free_threaded_entry_must_be_an_x_y_string(tmp_path: Path, entry: str) -> None:
    proc, outputs = _run_setup_raw(
        tmp_path,
        versions=["3.15"],
        tool_ci=f'os = ["ubuntu-latest"]\nfree-threaded = [{entry}]',
        extra_classifiers=(FREE_THREADING,),
    )

    assert proc.returncode != 0
    assert "free-threaded" in proc.stdout + proc.stderr
    assert "matrix-include" not in outputs


def test_without_a_free_threaded_list_no_t_cell_appears(tmp_path: Path) -> None:
    proc, outputs = _run_setup_raw(
        tmp_path,
        versions=["3.15"],
        tool_ci='os = ["ubuntu-latest"]',
        extra_classifiers=(FREE_THREADING,),
    )

    assert proc.returncode == 0, proc.stderr
    assert _include(outputs) == [("ubuntu-latest", "3.15")]
    assert "::warning::" not in proc.stdout


# The single-interpreter jobs (pipx/uv verification, notebooks) run one Python. They take 3.14
# while a project still declares it, so they stay where they always ran; a project that has
# dropped 3.14 gets its newest declared version instead, because a fixed "3.14" cannot install a
# package whose requires-python excludes it.
SINGLE_OUTPUT = "python-single-jobs"


@pytest.mark.parametrize(
    ("versions", "expected"),
    [
        (["3.10", "3.11", "3.12", "3.13", "3.14", "3.15"], "3.14"),
        (["3.14"], "3.14"),
        (["3.15", "3.14"], "3.14"),
        (["3.15"], "3.15"),
        (["3.10", "3.11", "3.12", "3.13"], "3.13"),
        (["3.15", "3.16"], "3.16"),
    ],
)
def test_the_single_jobs_take_3_14_if_declared_else_the_newest(
    tmp_path: Path, versions: list[str], expected: str
) -> None:
    outputs = _run_setup(tmp_path, versions=versions, os_list='["ubuntu-latest"]')

    assert outputs[SINGLE_OUTPUT] == expected


@pytest.mark.parametrize("job", ["pipx-uv", "notebooks"])
def test_the_single_jobs_install_the_python_the_setup_job_chose(job: str) -> None:
    jobs = cast("dict[str, Any]", _workflow()["jobs"])
    expression = f"${{{{ needs.setup.outputs.{SINGLE_OUTPUT} }}}}"
    setup_python = [
        step
        for step in jobs[job]["steps"]
        if str(step.get("uses", "")).startswith("actions/setup-python@")
    ]

    assert jobs[job].get("needs") == "setup"
    assert (
        jobs["setup"]["outputs"][SINGLE_OUTPUT]
        == f"${{{{ steps.metadata.outputs.{SINGLE_OUTPUT} }}}}"
    )
    assert [step["with"]["python-version"] for step in setup_python] == [expression]


def test_the_notebooks_job_name_shows_the_chosen_python() -> None:
    jobs = cast("dict[str, Any]", _workflow()["jobs"])

    assert (
        jobs["notebooks"]["name"]
        == f"Execute notebooks (ubuntu, Python ${{{{ needs.setup.outputs.{SINGLE_OUTPUT} }}}})"
    )
