# Changelog

All notable changes to CloneGram are documented in this file.

The format is based on Keep a Changelog and this project follows Semantic
Versioning.

## [Unreleased]

## [3.2.0] - 2026-12-31

### Added

- XDG Base Directory support: config in `$XDG_CONFIG_HOME/clonegram`, data in
  `$XDG_DATA_HOME/clonegram`, cache in `$XDG_CACHE_HOME/clonegram`; explicit
  `CLONEGRAM_*` overrides still win. New installations never create
  `~/Projects/clonegram`; legacy data remains a writable fallback when legacy
  markers exist until migration.
- `clonegram migrate-xdg [--dry-run] [-y] [--keep-legacy]` migrates known
  legacy data/config/cache/backups and updates env/units while preserving the
  source checkout, code files and `.git`; rejects symlink roots/env and
  incomplete migration artifacts, rewrites legacy `backup.json` destinations,
  moves custom-XDG units, and rolls back cross-filesystem copies safely.
  Backup default is `$XDG_DATA_HOME/clonegram-backups` (configurable; legacy
  installs using legacy data keep the legacy destination until migration/setup).

## [3.1.0] - 2026-12-29

### Added

- `prune-logs` now compresses older block logs to `.log.gz`
  (`--compress-after-days`/`CLONEGRAM_LOGS_COMPRESS_AFTER_DAYS`), enforces a
  total size cap (`--max-bytes`/`CLONEGRAM_LOGS_MAX_BYTES`, default 512MiB,
  `0` disables), protects the latest and active block logs, and lists
  would-compress/would-remove separately in `--dry-run`.
- `logs`, the TUI Logs tab, `status`, alerts and `retry --auth` read
  gzip-compressed block logs transparently.

## [3.0.0] - 2026-12-28

### Added

- Release workflow now builds wheel/sdist once in an unprivileged `build` job,
  validates the tag/version, attaches the packages with `SHA256SUMS` to the
  GitHub Release, and supports opt-in PyPI Trusted Publishing
  (`PYPI_PUBLISH=true`) using the same artifact.

### Changed

- Adopted the standard release flow: SemVer + Conventional Commits + Keep a
  Changelog + protected Release PR (merge of the Release PR authorizes the
  release); qualifying `feat`/`fix`/breaking changes are released promptly.
- Translated the project documentation, CLI/core messages, bot alerts, prompts,
  workflow input description and internal docstrings/comments to English.
- Translated machine-readable labels (`missing=`, `extra=`, `pending_blocks=`,
  `expected=`, `found=`, `intact=`, `deleted=`, `resent=`, `failures=`,
  `files=`, `summary=`, `removed=`, `freed=`, deep report statuses
  `ok`/`different`/`error`) and `tune --json` origins
  (`file`/`environment`/`default`).

### Removed

- Legacy prompt aliases (`s`/`sim`/`não`) — prompt answers now accept only
  `y`/`yes`/`n`/`no` (case-insensitive) — and the `erro:` error prefix; errors
  now use only `error:`.

## [2.6.0] - 2026-12-28

### Added

- `-v` short alias for `--version`.
- `clonegram logs` filters: `--grep`, `--level` (`error`/`warn`/`info`),
  `--errors`, `--last N`, and follow support for filtered lines.
- TUI Logs filters/follow: `e` (errors), `w` (warnings), `f` (follow), plus
  error/warning line highlighting and clearer position/missing-log states.
- Shared log viewer strips ANSI/control escapes and normalizes carriage
  returns for display while keeping log files untouched; CLI/TUI fall back to
  the latest `forward-logs/*.log` when `forward-run.log` is absent.
- TUI contextual help (`?`, closed with `?`/`Esc`/`q`) with per-tab key
  reference, severity gutter markers (`!`/`~`) for Logs, ASCII fallbacks for
  separators/dash/ellipsis, and block bytes/elapsed in the Dashboard.
- Real TUI density levels: `full` keeps complete diagnostics/frames/tail,
  while `essential` is borderless and compact across the header, Dashboard,
  action tabs, System, Logs and modals; `d` toggles it from any main tab.
- Python packaging (`pyproject.toml` + `MANIFEST.in`) with dynamic version,
  Console script `clonegram = "clonegram.__main__:main"`, no runtime Python
  dependencies, and embedded systemd templates in `clonegram/templates/` for
  wheel/pipx installs.

### Changed

- TUI tabs, actions, prompts, footers, toasts, help and status labels are now
  in English (shared CLI/core messages remain unchanged until i18n-en).
- `clonegram install` preserves the pipx/pip launcher when running from an
  installed package and only creates the local wrapper in a source checkout;
  Docker/Podman deploy explains that it requires a checkout (`Dockerfile`).

### Fixed

- TUI Logs clamps scroll position after resizes and on small screens.
- TUI search counter shows match ordinal, follow preserves user scrolling and
  search, and status/dashboard tail lines are sanitized for display.
- TUI Dashboard keeps status and percentage readable below 70 columns and
  reserves the error line without overlapping content.
- TUI modals (Performance, Backup, Bootstrap, action output) stay within small
  screens with consistent legends; save failures and invalid maintenance SIDs
  report clear errors, and Logs distinguishes missing/empty/filter-empty
  states.

### Security

- Env file loading only accepts `CLONEGRAM_*` keys and systemd units no longer
  use `EnvironmentFile`, preventing arbitrary environment injection; under
  systemd (`CLONEGRAM_UNIT_ENV=1`), env file values override unit defaults,
  while explicit runtime env vars (container `-e`, CLI) keep precedence.
- `clonegram install` validates `--unit-name` and writes units atomically;
  systemd template rendering rejects control characters and escapes `%`.
- Release workflow validates tags via environment variables (no shell
  interpolation), checks out the tag ref and scopes job permissions; Docker
  build context excludes secrets/runtime files.

## [2.5.0] - 2026-12-23

### Added

- `clonegram help [COMMAND...]` subcommand with nested command resolution.
- Local `~/.local/bin/clonegram` wrapper created/updated by `clonegram install`.
- English CLI help/man page coverage and examples (including man page
  `docs/clonegram.1`).
- Live block progress in status/TUI: current item, overall block percent,
  items, ETA and speed (plus bytes/elapsed in status JSON).
- Automatic worker resume after tdl reauthentication.
- Worker completion state and graceful shutdown/timeout handling.
- `clonegram --version` and `version` in `status --json`.

### Changed

- Git-style usage/help layout (`<command> [<args>]`) without generated
  `{choice,list}` placeholders in root/alert/backup help.
- Centralized atomic writes, shared systemd timer helpers, streamed signature
  scanning and cached status/TUI reads.
- Hardened TUI error/resize handling and backup verification consistency.
- Release/versioning workflow documented in `docs/release.md`.

### Fixed

- Unknown commands now print concise git/docker-style errors on stderr with
  exit 1 and up to three suggestions; other argparse errors keep usage/exit 2.
- `clonegram help` rejects extra tokens and option-like invalid targets.
- Auth pause/resume handling and tdl validation timeout increased to 120s.
- Worker manifest reload after pause/pass changes and PID/timeout validation.
- Worker completion state prevents restart loops on empty/finished queues.
- Log rotation only after worker lock, preserving backups on failure.
- Colored and carriage-return `done!` marker detection and small-screen TUI
  layout issues.
- State/manifest validation hardened for malformed JSON and invalid field
  types.

### Security

- `.gitignore` now ignores `.env`, `.env.*`, `env`, `bot.token`, `*.pem` and
  `*.key`.
- Hardened bot error handling and maintenance locks.
