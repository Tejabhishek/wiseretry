# Contributing

Thanks for helping improve wiseretry.

## Setup

```bash
python -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
```

## Checks

```bash
ruff check src tests examples
ruff format --check src tests examples
mypy src/wiseretry
pytest --cov=wiseretry --cov-report=term-missing
```

## Pull requests

1. Open an issue first for behavior changes.
2. Keep the public API small. Prefer a focused helper over a new policy family.
3. Add tests for the edge you changed: cancellation, deadlines, `Retry-After`, or budgets.
4. Update `CHANGELOG.md` under an unreleased heading.
5. Keep runtime dependencies at zero unless there is a strong reason.

## Release

Maintainers bump the version in `pyproject.toml` and `src/wiseretry/__init__.py`, update the changelog, then tag `vX.Y.Z`. GitHub Actions publishes that tag to PyPI.
