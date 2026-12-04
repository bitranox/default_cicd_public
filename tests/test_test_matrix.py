"""The test matrix runs macOS on the newest declared Python only, every other OS on all of them.

GitHub's macOS runners are slow, so a repository that lists `macos-latest` in `[tool.ci].os` gets
one macOS test job (the newest Python from its classifiers) instead of one per version. ubuntu and
windows keep the whole version list, plus an "X.Yt" cell for each version in `[tool.ci]
free-threaded` on every OS that `[tool.ci] free-threaded-exclude-os` does not match. The matrix
is computed by a Python script inside the workflow's `setup` job, so these tests run that exact
script against a sample pyproject.toml and read what it writes to GITHUB_OUTPUT: a copy of the
logic would pass while the workflow drifted.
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


# [tool.ci] free-threaded-exclude-os drops the free-threaded cells on the OSes its patterns match,
# for a dependency with no free-threaded build there (pywin32 publishes none for Windows). A
# consumer that does not set the key must keep exactly the matrix it had before the key existed,
# so that case is pinned byte for byte against the output the setup job wrote before the change.
FT_TOOL_CI = f'os = {ALL_OS}\nfree-threaded = ["3.14", "3.15"]'
MATRIX_BEFORE_THE_EXCLUDE_KEY = (
    '[{"os": "ubuntu-latest", "python": "3.14"}, {"os": "ubuntu-latest", "python": "3.14t"}, '
    '{"os": "ubuntu-latest", "python": "3.15"}, {"os": "ubuntu-latest", "python": "3.15t"}, '
    '{"os": "windows-latest", "python": "3.14"}, {"os": "windows-latest", "python": "3.14t"}, '
    '{"os": "windows-latest", "python": "3.15"}, {"os": "windows-latest", "python": "3.15t"}, '
    '{"os": "macos-latest", "python": "3.15"}]'
)


def _run_free_threaded(
    tmp_path: Path, tool_ci: str
) -> tuple[subprocess.CompletedProcess[str], dict[str, str]]:
    return _run_setup_raw(
        tmp_path, versions=["3.14", "3.15"], tool_ci=tool_ci, extra_classifiers=(FREE_THREADING,)
    )


def test_without_the_exclude_key_the_matrix_is_byte_identical_to_before(tmp_path: Path) -> None:
    proc, outputs = _run_free_threaded(tmp_path, FT_TOOL_CI)

    assert proc.returncode == 0, proc.stderr
    assert outputs["matrix-include"] == MATRIX_BEFORE_THE_EXCLUDE_KEY


def test_excluding_windows_removes_exactly_its_free_threaded_cells(tmp_path: Path) -> None:
    (tmp_path / "with").mkdir()
    (tmp_path / "without").mkdir()
    _, without = _run_free_threaded(tmp_path / "without", FT_TOOL_CI)
    proc, with_key = _run_free_threaded(
        tmp_path / "with", FT_TOOL_CI + '\nfree-threaded-exclude-os = ["windows-*"]'
    )

    assert proc.returncode == 0, proc.stderr
    assert set(_include(without)) - set(_include(with_key)) == {
        ("windows-latest", "3.14t"),
        ("windows-latest", "3.15t"),
    }
    assert set(_include(with_key)) < set(_include(without))
    assert ("windows-latest", "3.15") in _include(with_key)
    assert ("ubuntu-latest", "3.15t") in _include(with_key)


def test_an_exact_runner_name_is_a_pattern_too(tmp_path: Path) -> None:
    proc, outputs = _run_free_threaded(
        tmp_path, FT_TOOL_CI + '\nfree-threaded-exclude-os = ["ubuntu-latest", "windows-*"]'
    )

    assert proc.returncode == 0, proc.stderr
    assert [python for _, python in _include(outputs) if python.endswith("t")] == []


# Each invalid value must be refused by ITS OWN guard. Every guard's message names the key, so a
# check on the key alone passes when a later guard fires instead: with the type guard gone, a bare
# string is iterated character by character and the empty pattern reaches the match check, and
# both still fail - on "matches no OS". The expected text therefore names the guard's wording.
TYPE_GUARD = "free-threaded-exclude-os: must be a list of OS name patterns"
NO_FREE_THREADED_GUARD = "free-threaded-exclude-os is set, but free-threaded lists no version"


@pytest.mark.parametrize(
    ("value", "message"),
    [
        ('"windows-*"', TYPE_GUARD),
        ("[1]", TYPE_GUARD),
        ('[""]', TYPE_GUARD),
        ('["Windows-*"]', "free-threaded-exclude-os: 'Windows-*' matches no OS in"),
        ('["linux-*"]', "free-threaded-exclude-os: 'linux-*' matches no OS in"),
    ],
    ids=["not-a-list", "not-a-string", "empty-pattern", "wrong-case", "matches-no-os"],
)
def test_an_invalid_exclude_value_fails_the_setup_job(
    tmp_path: Path, value: str, message: str
) -> None:
    proc, outputs = _run_free_threaded(
        tmp_path, FT_TOOL_CI + f"\nfree-threaded-exclude-os = {value}"
    )

    assert proc.returncode != 0
    assert message in proc.stdout + proc.stderr
    assert "matrix-include" not in outputs


def test_the_exclude_key_without_a_free_threaded_list_fails(tmp_path: Path) -> None:
    proc, outputs = _run_free_threaded(
        tmp_path, f'os = {ALL_OS}\nfree-threaded-exclude-os = ["windows-*"]'
    )

    assert proc.returncode != 0
    assert NO_FREE_THREADED_GUARD in proc.stdout + proc.stderr
    assert "matrix-include" not in outputs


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
