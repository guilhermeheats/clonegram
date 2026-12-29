# Release and versioning

CloneGram follows Semantic Versioning (`MAJOR.MINOR.PATCH`) and bumps the version
per release/tag, not on every PR.

## Cadence

- Normal PRs enter `main` without changing `__version__`; relevant changes
  are recorded under `[Unreleased]` in `CHANGELOG.md`.
- The version lives in a single source: `clonegram/__init__.py:__version__` (TUI,
  backup and CLI consume this value; `pyproject.toml` uses dynamic version via
  `attr`, without a second bump).
- On release, the commit `chore(release): vX.Y.Z` updates `__version__`, moves the
  `CHANGELOG.md` section and only then receives the tag `vX.Y.Z`.

## Release checklist

1. Choose the SemVer version (breaking = `MAJOR`, feature = `MINOR`, fix = `PATCH`).
2. Update `clonegram/__init__.py` (`__version__`).
3. Finalize the `CHANGELOG.md` section: `## [X.Y.Z] - YYYY-MM-DD` and keep
   `## [Unreleased]` empty at the top.
4. Update docs/help/man if they mention the version; run `pytest -q`,
   `ruff check clonegram tests`, `compileall` and `git diff --check`; the CI
   `package` job validates the wheel/sdist build and console script smoke test.
5. Create the commit `chore(release): vX.Y.Z` and tag `vX.Y.Z`; push both.
6. Follow `.github/workflows/release.yml`: tests, a single unprivileged `build`
   job (validates `__version__` against the tag, builds wheel/sdist, smoke-tests
   the installed wheel, writes `SHA256SUMS` and uploads the package artifact),
   GHCR image publication (`vX.Y.Z` and `latest`), and GitHub Release creation
   with the same `*.whl`, `*.tar.gz` and `SHA256SUMS` attached.
7. **On every release/bump, update the release:** the workflow automatically
   extracts the `[X.Y.Z]` section from `CHANGELOG.md` and sends it as the body of
   GitHub Release `vX.Y.Z`. Check that the tag, notes, wheel/sdist/checksums and
   GHCR image match the published version. Assets use `overwrite_files: false`;
   for a corrected release, prefer a new patch version/tag instead of mutating
   an existing one, and use `gh release edit vX.Y.Z --notes-file <file>` only to
   sync notes.
8. Optional PyPI publication uses Trusted Publishing (no token): on PyPI,
   configure the trusted publisher for the repository, workflow `release.yml`
   and environment name `pypi` exactly; on GitHub, protect the `pypi`
   environment with required reviewers and deployment tag rules, then set the
   repository variable `PYPI_PUBLISH=true`. The `pypi` job consumes the same
   `build` artifact (no rebuild/token) and is skipped unless that variable is
   set.
9. Validate `clonegram -v`/`clonegram --version`, `status --json` (`version`), `CloneGram vX.Y.Z`
   in the TUI and `"version": "X.Y.Z"` in the backup. After PyPI publication,
   validate `pipx install clonegram` and `uv tool install clonegram`.

## Permanent rule

**On every release/bump, update the release** (notes, tag and artifacts/image)
before considering the release complete.
