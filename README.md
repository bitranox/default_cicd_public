# Default CI/CD Public

CLI tool to distribute CI/CD templates to projects.

## Installation

It is not published on PyPI; install it from the repository:

```bash
uv tool install git+https://github.com/bitranox/default_cicd_public.git
```

### Why we recommend uv: supply-chain protection

This repository commits a `uv.lock`. It pins every package the project needs, transitive
dependencies included, to an exact version and to the hashes of that version's files. The
`exclude-newer` setting under `[tool.uv]` in `pyproject.toml` adds a cooldown: uv leaves any
release younger than that out of the lock. CI installs from the lock, so a hijacked release that
gets pulled again within the cooldown never reaches our builds, and a file whose hash does not
match is refused.

That protection stays in this repository. The installable package declares only lower bounds
(`>=`) for its dependencies, so a plain `pip install` takes the newest release of every transitive
dependency at the moment you run it. If one of them was hijacked an hour earlier, you get the
hijacked version. `pipx install` and `uv tool install` without options do the same.

To install the command line tool with a cooldown of your own (uv then skips any release younger
than 7 days, transitive ones included), or to run the exact tree our CI tests:

```bash
uv tool install --exclude-newer "7 days" git+https://github.com/bitranox/default_cicd_public.git
git clone https://github.com/bitranox/default_cicd_public.git && cd default_cicd_public && uv sync --locked && uv run default-cicd-public --help
```

## Usage

```bash
# Show help
default-cicd-public --help
default-cicd-public distribute --help

# Dry run to see what would be copied
default-cicd-public distribute --dry-run --verbose

# Actual distribution (use with caution)
default-cicd-public distribute --verbose

# Search from a specific root
default-cicd-public distribute --search-root /path/to/projects --dry-run
```

## How it works

The `distribute` command:
1. Searches from filesystem root (or specified `--search-root`) for projects containing `.github/workflows/default_cicd_public.yml`
2. Copies all files from this project's `.github/` to each target project's `.github/`
3. Skips its own project to avoid self-modification

## Test matrix (read from the consumer's pyproject.toml)

The CI `setup` job builds the test matrix from the consumer's `pyproject.toml`:

- Python versions: every `Programming Language :: Python :: X.Y` classifier.
- Operating systems: `[tool.ci] os` (default `["ubuntu-latest"]`). macOS runs only the newest
  declared version, because GitHub's macOS runners are slow.
- Free-threaded builds: `[tool.ci] free-threaded`, a list of `"X.Y"` versions that are also
  declared as classifiers. Each adds an `X.Yt` cell on every OS except macOS.
- Free-threaded exclusions: `[tool.ci] free-threaded-exclude-os`, a list of shell-style patterns
  (`fnmatch`, case-sensitive) matched against the runner names in `os`. The free-threaded cells are
  left out on every OS a pattern matches; the regular cells stay. Without the key nothing is left
  out.
- The jobs that run on one Python (pipx/uv verification, notebooks) use 3.14 when the classifiers
  declare it, otherwise the newest declared version. The notebooks job's name shows which.

```toml
[project]
classifiers = [
  "Programming Language :: Python :: 3.15",
  "Programming Language :: Python :: Free Threading :: 2 - Beta",
]

[tool.ci]
os = ["ubuntu-latest", "windows-latest", "macos-latest"]
free-threaded = ["3.15"]
```

`3.15t` cannot go into the classifiers: it is not a trove classifier, and hatchling refuses to
build a package with an unknown one. The version-less `Free Threading :: <level>` classifier is
what PyPI shows; the setup job warns when `free-threaded` is set without it. A free-threaded cell
installs the dev dependencies like any other, so a dependency without a free-threaded build (or a
source build that refuses one) has to be kept out of the dev install for that interpreter.

When such a dependency is missing on one OS only, leave that OS's free-threaded cells out instead
(here a dependency that publishes no free-threaded wheels for Windows):

```toml
[tool.ci]
os = ["ubuntu-latest", "windows-latest", "macos-latest"]
free-threaded = ["3.14", "3.15"]
free-threaded-exclude-os = ["windows-*"]   # drops 3.14t and 3.15t on windows-latest only
```

The setup job fails when `free-threaded-exclude-os` is not a list of non-empty strings, when a
pattern matches no OS in `os` (a typo would otherwise exclude nothing), or when the key is set
without a `free-threaded` list.

## Parallel tests

The test job runs pytest across processes exactly when bmk's `make test` does. The suite runs in
parallel only when the project's configured pytest loads both pytest-xdist and pytest-cov, which a
project gets by listing `pytest-xdist` in its dev extra. The worker count comes from
`[tool.scripts.test] workers`, bmk's own setting (default `"auto"`, one worker per CPU). A run
passes `--dist loadgroup`, so tests marked `@pytest.mark.xdist_group("<name>")` share one worker.
A `-n` or `--dist` in the project's own `addopts` is kept.

```toml
[tool.scripts.test]
workers = 1   # a suite that is not safe to run in parallel stays in one process
```

The suite also stays in one process when the installed pytest drops pytest-xdist's `xdist_group`
marks, which pytest 9.2.0 does with pytest-xdist 3.8.0 (pytest-xdist issue #1386): grouped tests
would otherwise run on every worker while the run stays green. The step asks the installed code,
not its version, so a fixed pytest-xdist release turns parallel runs back on by itself.

The `Choose pytest workers` step prints the runner's CPU model and count, because a cell's runtime
depends on the machine GitHub assigns as much as on the code.

## PyPI publishing (Trusted Publisher only)

The release workflow (`default_release_public.yml`) publishes only through an OIDC
Trusted Publisher: the publish job has `id-token: write` and is pinned to the `pypi`
environment. There is no API-token path, and the job fails before uploading anything when:

- a `PYPI_API_TOKEN` secret still exists, in the repository or in its `pypi` environment
  (`Refuse a PyPI API token`): delete it;
- PyPI does not accept this run's OIDC token (`Require a PyPI Trusted Publisher`), because no
  Trusted Publisher matches. The error names the values to enter on PyPI (project > Settings >
  Publishing, or a pending publisher for a project's first release): owner `<github-owner>`,
  repository `<repo>`, workflow `default_release_public.yml`, environment `pypi`.

After adding the Trusted Publisher, re-run the failed workflow; nothing was uploaded.

## Development

```bash
# Install dev dependencies
pip install -e .[dev]

# Run tests
pytest -v --cov=default_cicd_public -m "not local_only"

# Run all tests including local integration tests
pytest -v --cov=default_cicd_public

# Lint and format
ruff check . && ruff format --check .

# Type check
pyright
```

## License

MIT
