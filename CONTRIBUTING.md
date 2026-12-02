# Development

## API Documentation

References for developing new features:

- [`markdown-it-py` documentation](https://markdown-it-py.readthedocs.io/en/latest/using.html)
- [`markdown-it` (JS) documentation](https://markdown-it.github.io/markdown-it)
- [`mdformat` documentation](https://mdformat.readthedocs.io/en/stable)

## Local Development

This package uses [mise](https://mise.jdx.dev) ([installation guide](https://github.com/jdx/mise/blob/79367a4d382d8ab4cb76afef357d0db4afa33866/docs/installing-mise.md)) for dependency management, [prek](https://github.com/j178/prek) for fast pre-commit hooks, [uv](https://docs.astral.sh/uv) as the build engine, and [tox](https://tox.readthedocs.io) for test automation.

To install the development dependencies:

```bash
brew install mise  # or see the installation alternatives above

# Install dependencies from mise.toml
mise trust
mise install

# Configure prek
prek install -f
```

To run all tox environments:

```bash
tox
```

or to run specific commands:

```bash
tox -e test
tox -e prek
tox -e hook-min

tox list
```

To run all pre-commit steps:

```sh
prek run --all
```

`pytest-watcher` (`[tool.pytest-watcher]` in `pyproject.toml`) reruns tests on file changes

```sh
ptw .
```

## Local uv/pipx integration testing

Run the local code with `uv tool` (requires `uv` installed globally and first in `$PATH`, e.g. `brew install uv` or `mise use uv --global`)

```sh
uv tool install --force --with=. 'mdformat>=0.7.19'

# Then navigate to a different directory and check that the editable version was installed
cd ~
mdformat --version
which mdformat
```

Or with pipx:

```sh
pipx install . --include-deps --force --editable
```

## Publish to PyPI

This project publishes from GitHub Actions with [PyPI Trusted Publishers](https://docs.pypi.org/trusted-publishers) (no API tokens) and builds with [uv](https://docs.astral.sh/uv).

### Initial Setup (One-time)

Before publishing for the first time, configure Trusted Publishing on PyPI:

1. Go to your project's page on PyPI: `https://pypi.org/manage/project/mdformat_mkdocs/settings/publishing/`
    - If the project doesn't exist yet, go to [PyPI's publishing page](https://pypi.org/manage/account/publishing) to add a "pending" publisher
1. Add a new Trusted Publisher with these settings:
    - **PyPI Project Name**: `mdformat_mkdocs`
    - **Owner**: `kyleking`
    - **Repository name**: `mdformat-mkdocs`
    - **Workflow name**: `tests.yml` (`.github/workflows/tests.yml`)
    - **Environment name**: `pypi`
1. Configure the GitHub Environment:
    - Go to your repository's `Settings` → `Environments`
    - Create an environment named `pypi`
    - (Recommended) Enable "Required reviewers"

### Publishing a Release

The `Bump Version` workflow runs on every push to `main`. When commits since the last tag include a `feat`, `fix`, or breaking change, it runs `commitizen` to bump the version (in `pyproject.toml` and `mdformat_mkdocs/__init__.py`), pushes the `bump:` commit and `v<version>` tag, and dispatches `tests.yml` on that tag, which builds and publishes to PyPI.

To preview or bump by hand, run `tox -e cz -- --dry-run` or `tox -e cz -- --increment PATCH` (or `MINOR`, `MAJOR`), then `git push origin main --follow-tags`. The tag push triggers the same publish.
