# Release and versioning

CloneGram follows the standard release stack:

- **Semantic Versioning 2.0.0**: `MAJOR.MINOR.PATCH`; a published version is
  never rewritten (fixes get a new version).
- **Conventional Commits 1.0.0**: commit/PR types drive the SemVer bump.
- **Keep a Changelog**: human-readable `[Unreleased]` until a release PR closes
  `## [X.Y.Z] - YYYY-MM-DD`.
- **Release PR workflow**: compatible with the protected `main` branch (PR + 6
  required checks); the merge of the Release PR is the explicit release
  authorization, merging it still requires local confirmation (`ask`/Allow
  once), and creating/pushing the tag also requires `Allow once`.

## Version mapping

| Change | SemVer bump |
|---|---|
| `fix:` (backward-compatible correction) | `PATCH` |
| `feat:` (backward-compatible feature) | `MINOR` |
| `BREAKING CHANGE:` footer or `!` after type/scope | `MAJOR` |
| `perf:` (backward-compatible performance improvement) | `PATCH` |
| `revert:` | bump matching the reverted change |
| `docs`, `test`, `ci`, `style`, `refactor`, `build`, internal `chore` | no release by itself |
| `chore` with user-visible/package behavior | classify as `feat`/`fix` (or equivalent) before release |

Internal chores do not create empty release notes; if a chore changes behavior
that users or automation depend on, treat it as `feat`/`fix` (or document the
breaking change and use `MAJOR`). `chore(release)` commits themselves never
trigger another release.

## Cadence and source of truth

- Normal PRs use Conventional Commits and record user-relevant changes under
  `[Unreleased]` in `CHANGELOG.md` (`Added`/`Changed`/`Deprecated`/`Removed`/
  `Fixed`/`Security`). Do not bump `__version__` in normal PRs.
- After every qualifying `feat`/`fix`/breaking change merges, open a
  **Release PR** `chore(release): vX.Y.Z` from `main`.
- The version lives in a single source: `clonegram/__init__.py:__version__`
  (TUI, backup and CLI consume it; `pyproject.toml` uses dynamic version via
  `attr`, without a second bump).
- The Release PR follows the same protected-branch flow as any PR. Merge it
  with a **merge commit** (not squash) so the release commit remains in `main`
  history and the tag points to a commit contained in `main`.
- If another qualifying PR merges while a Release PR is open, update that same
  Release PR (recalculate the bump and consolidate `[Unreleased]`); never stack
  multiple release PRs/versions.
- A Release PR contains only release metadata (`__version__`, `CHANGELOG.md`,
  and version references in docs/help/man); feature/fix code must already be on
  `main`.

## Release PR checklist

1. Choose the SemVer version from commits since the previous tag using the
   mapping above (`feat`/`fix`/breaking; no release for docs/test/ci/internal
   chore alone).
2. Create branch `chore/release-vX.Y.Z` from `main`.
3. Update `clonegram/__init__.py` (`__version__`).
4. Finalize `CHANGELOG.md`: move `[Unreleased]` content into
   `## [X.Y.Z] - YYYY-MM-DD` and keep `[Unreleased]` empty at the top.
5. Update docs/help/man if they mention the version; run `pytest -q`,
   `ruff check clonegram tests`, `compileall -q clonegram tests` and
   `git diff --check`; the CI `package` job validates wheel/sdist build and the
   console script smoke test.
6. Commit `chore(release): vX.Y.Z`, open the Release PR, wait for CI/review and
   merge it with a merge commit (never direct push to protected `main`).
7. Create the annotated tag `vX.Y.Z` on the release commit and push it with
   `Allow once`; monitor `.github/workflows/release.yml`.
8. Follow `.github/workflows/release.yml`: tests, a single unprivileged `build`
   job (validates `__version__` against the tag, builds wheel/sdist, smoke-tests
   the installed wheel, writes `SHA256SUMS` and uploads the `packages` and
   `checksums` artifacts),
   GHCR image publication (`vX.Y.Z` and `latest`), and GitHub Release creation
   with the same `*.whl`, `*.tar.gz` and `SHA256SUMS` attached.
9. **On every release/bump, update/verify the release:** the workflow
   automatically extracts the `[X.Y.Z]` section from `CHANGELOG.md` and sends it
   as the body of GitHub Release `vX.Y.Z`. Check that the tag, notes,
   wheel/sdist/checksums and GHCR image match the published version. Assets use
   `overwrite_files: false`; for a corrected release, prefer a new patch
   version/tag instead of mutating an existing one, and use
   `gh release edit vX.Y.Z --notes-file <file>` only to sync notes.
10. Optional PyPI publication uses Trusted Publishing (no token): on PyPI,
    configure the trusted publisher for the repository, workflow `release.yml`
    and environment name `pypi` exactly; on GitHub, protect the `pypi`
    environment with required reviewers and deployment tag rules, then set the
    repository variable `PYPI_PUBLISH=true`. The `pypi` job consumes the same
    `packages` artifact produced by the `build` job (no rebuild/token) and is
    skipped unless `PYPI_PUBLISH=true`.
11. Validate `clonegram -v`/`clonegram --version`, `status --json` (`version`),
    `CloneGram vX.Y.Z` in the TUI and `"version": "X.Y.Z"` in the backup. After
    PyPI publication, validate `pipx install clonegram` and
    `uv tool install clonegram`.

## Release audit

Before merging a Release PR:

- SemVer bump matches commits since the previous tag (excluding merge commits
  and previous `chore(release): vX.Y.Z` release commits); changelog has the
  right section/date
  and `[Unreleased]` is empty; `__version__` matches the target tag.
- CI/required checks are green; reviewer plus release audit (and security audit
  when the release touches sensitive files/workflows) approved; Release PR has
  only release metadata.

After the tag/workflow completes:

- Tag `vX.Y.Z` points to the release commit contained in `main`; workflow run
  is green; GitHub Release body matches the changelog section and assets
  (`*.whl`, `*.tar.gz`, `SHA256SUMS`) are attached; GHCR `vX.Y.Z`/`latest` match.
- Version checks pass in a disposable sandbox (never production state); if
  PyPI is enabled, the same artifacts were published through the protected
  `pypi` environment/Trusted Publisher.

## References

- SemVer 2.0.0: <https://semver.org/spec/v2.0.0.html>
- Conventional Commits 1.0.0: <https://www.conventionalcommits.org/en/v1.0.0/>
- Keep a Changelog: <https://keepachangelog.com/en/1.1.0/>

## Permanent rule

**On every release/bump, update the release** (notes, tag, artifacts and
image) before considering the release complete.
