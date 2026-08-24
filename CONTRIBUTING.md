# Contributing

Smart File Organizer is conservative by design. Changes should preserve its fail-closed behavior
and must not depend on personal files or mounted external drives.

## Development setup

```bash
python3.11 -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[dev]'
```

## Required checks

```bash
pytest
ruff check .
python -m compileall -q src tests
```

Tests must use `tmp_path`, `/tmp`, or other synthetic fixtures. Never reference or modify a real
home-directory collection or external volume in a test.

## Safety expectations

- Preserve exact duplicate verification with size and full SHA256.
- Never overwrite a destination.
- Keep dry-run as the default for mutating workflows.
- Require explicit execution flags for copies, moves, and deletions.
- Preserve sources whenever validation, publication, or movement fails.
- Treat archives, symlinks, bundles, and uncertain classifications conservatively.
- Add regression tests for every safety-related change.

Keep commits focused and update `CHANGELOG.md` when user-visible behavior changes.

## Release checklist

1. Confirm `pyproject.toml` and `smart_file_organizer.__version__` agree.
2. Run all required checks above.
3. Build a wheel and inspect it for local configuration, databases, and reports.
4. Review `git status --ignored` before committing.
5. Tag the reviewed commit with `v<version>` and publish from that immutable tag.
