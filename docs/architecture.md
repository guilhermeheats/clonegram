# Architecture

## Overview

```
                    ┌──────────────────────────────┐
                    │  tdl (MTProto, user account) │
                    └───────────┬──────────────────┘
                                │ export / forward / download
┌───────────────────────────────▼───────────────────────────────┐
│ worker (clonegram/worker.py)                                   │
│ lock → queue → tdl forward → atomic state                     │
└───────────────┬───────────────────────────────┬───────────────┘
                │                               │
     forward-state.json                 Bot API (topics/delete)
                │                               │
     parts2-manifest.json               dest-topics.json
                │
     signatures.json / full-raw.json
```

## Components

| File | Role |
|---|---|
| `clonegram.sh` | thin wrapper: `python -m clonegram` |
| `clonegram/cli.py` | commands, status, doctor, parser |
| `clonegram/worker.py` | queue, lock, pause, SIGTERM, timeout, tmpfs/disk, retry |
| `clonegram/partition.py` | export scan, albums, photos/documents, blocks, `max_bytes` |
| `clonegram/topics.py` | topic normalization and creation with 429 retry |
| `clonegram/signatures.py` | signature (text, name, size) for verification |
| `clonegram/pairing.py` | pairs source/destination; missing/extras |
| `clonegram/verify.py` | destination export and integrity report |
| `clonegram/repair.py` | resends missing; extras only with `--force-extras` |
| `clonegram/deep.py` | source+destination download and SHA-256 |
| `clonegram/reset.py` | deletes/recreates topic and clears state for the sid |
| `clonegram/deploy.py` | systemd/Docker/Podman/LXC |
| `clonegram/install.py` | 600 env/token, unit, enable, linger |
| `clonegram/service.py` | systemd, pause/stop/start |
| `clonegram/progress.py` | parser of the `tdl` current block/item progress (block logs) |
| `clonegram/logview.py` | log reading/filtering/ANSI stripping and incremental follow |
| `clonegram/systemd_units.py` | render/write/enable/remove timer units (alert/backup/prune) |
| `clonegram/tui.py` | curses interface |
| `clonegram/templates/` | systemd unit templates (package data) |

The Python scripts from the shell version were removed; the new flow uses the package.
The `clonegram.service`, `alert`, `backup` and `prune` templates live in
`clonegram/templates/` and are read via `importlib.resources` (work in the
checkout and in the wheel).

## Preparation flow (bootstrap)

1. `tdl chat export --all --raw` → `full-raw.json` (or reuses existing one).
2. `tdl chat ls -o json` → `chats.json` → `source-topics.json`.
3. `signatures.build` → `signatures.json` (streaming the raw).
4. `partition.scan` + `partition.build_parts`/`write_built_parts` →
   `parts2/` + `parts2-manifest.json` (each block already gets `max_bytes`).
5. `partition.topics_manifest` → `topics-manifest.json`.
6. `topics.create` → `dest-topics.json` (thread_id per topic).
7. `worker` starts.

Exports write to a temporary file in the same directory (mode preserved or
`0600` for new) and only replace `full-raw.json`/`chats.json` after
success/validation (`full-raw` is validated in streaming); failure keeps the
previous file.

`signatures.build` also reads the raw in streaming; when signatures and manifest
need to be generated together, `bootstrap` does a single streaming `scan` that
produces both.

With `--split`, the manifest is rebuilt from the existing `full-raw.json`
and the `done` state of sids whose blocks changed is invalidated. `--force` also
redoes the export.

## State

`forward-state.json` — map `"<sid>:<part>"`:

```json
{
  "16347:001.json": {
    "status": "done",
    "exit": 0,
    "errors": 0,
    "timeout": false,
    "attempts": 1,
    "sid": 16347,
    "part": 1,
    "thread_id": 669,
    "count": 6,
    "bytes": 594303843,
    "tmp": "ram",
    "seconds": 593.4,
    "ts": 1796058799,
    "sha256": "..."
  }
}
```

- `status`: `done` or `failed`.
- `attempts`: attempts; failures are reprocessed until `CLONEGRAM_MAX_ATTEMPTS`.
- `tmp`: `ram` (`/dev/shm`) or `disk`.
- `tune`: `threads/pool/delay/limit` used in the block (`16/16/200ms/2`); blocks
  before this telemetry appear as `legacy` in `clonegram bench`.
- `worker-state.json`: written when the queue becomes empty, with the stamp
  (`mtime_ns`/size/inode) of the manifest used — `{"state":"complete"}` when
  all blocks are complete, or `{"state":"failed_exhausted", ...}`
  when only failures with exhausted attempts remain. It is cleared on startup
  (except `--dry-run`); `complete` suppresses `down`/`stalled` alerts only
  if the current manifest stamp matches; `failed_exhausted` keeps alerting
  as `down`.
- `sha256`: hash of the block file; if the manifest changes, the `done` state is
  not reused.
- `done` validity: `state.is_done(record, part)` requires `status=done` and
  compatible `count`/`bytes`/`sha256` when present (legacy fields are
  accepted); used by the worker, `collect_status`/`bench`, `verify` and
  `bootstrap`.
- Atomic write: `clonegram/atomic.py` (tempfile in the same directory,
  `fsync` of file and directory, `os.replace`); new files and `env`,
  token and `backup.json` use mode `0600`.

`parts2-manifest.json` — array of blocks:

```json
{"sid": 16347, "part": 1, "name": "001.json", "path": "...",
 "count": 6, "bytes": 594303843, "max_bytes": 283775994,
 "sha256": "...", "title": "..."}
```

- `bytes`: sum of the sizes of the block files.
- `max_bytes`: largest file in the block (used in `auto` mode).
- `sha256`: identity of the block content.

`parts2-units.json` — local cache of units (album/message) per topic, used
for exact split previews without rereading `full-raw.json`. Invalidated by
`mtime_ns`/`size` of the raw; it is not a source of truth (apply always rescans).

`dest-topics.json` — map `sid` → `{source_topic, title, thread_id, count}`.

`signatures.json` — map `message_id` → `[text, name, size]`.
Photos have empty name/size in the signature (Telegram recompresses), but the
known size is used in block packing.

## Worker

- **Env**: the `clonegram/__main__.py` entrypoint loads the env file before
  importing the modules; the package console script uses
  `clonegram = "clonegram.__main__:main"` to preserve that order.
  In systemd units, the marker `CLONEGRAM_UNIT_ENV=1` makes `CLONEGRAM_*` keys
  from the env file override the unit defaults
  (`Environment=CLONEGRAM_DIR`/`CLONEGRAM_TMP_MODE`); outside them, the env file
  uses `setdefault`, preserving explicit process variables (such as `-e`
  in container/LXC).
  `CLONEGRAM_TMP_MODE`, `CLONEGRAM_TMP_RAM_MAX`,
  `CLONEGRAM_STOP_GRACE` and `CLONEGRAM_PART_TIMEOUT` are read after the load
  (`part_timeout` is recalculated inside `worker.run()` and in
  `service.pause_timeout()`).
- **Lock**: `worker.lock` with non-blocking `flock`; a second worker exits 75.
- **Pause**: `pause` file; the worker finishes the block and writes the PID to
  `paused`. `pause --wait` waits; the default is async. `pause_and_wait`
  waits up to `CLONEGRAM_PART_TIMEOUT` (default 3h) + 5 min margin. Pause
  due to loss of auth also writes `auth-paused` (`{"pid", "ts"}`); `resume()`
  removes `pause`, `paused` and `auth-paused`. Manual pause never creates the marker
  and is never resumed automatically.
- **PID**: the worker is only considered active if the PID in `worker.pid` has
  `clonegram`/`worker` in its `cmdline` (accepts `python -m clonegram worker`,
  console script or `__main__.py`). `tdl_running` queries the worker's children
  (`pgrep -P`) when the PID is known; without a validated PID, it uses global
  `pgrep -x tdl` as fallback. In process-mode `stop()`, child `tdl` PIDs
  are captured before the worker's `SIGTERM` and killed by verified PID; there
  is no global `pkill -x tdl` in the tmux fallback.
- **Manifest reload**: the worker watches `parts2-manifest.json`
  (`mtime_ns`/size/inode). If the manifest changes during a pause
  (e.g., `bootstrap`) or in the middle of a pass, the running block finishes and
  its state is saved; only then does the worker discard the remaining queue, reload
  `parts`/`topic_bytes` and recalculate the queue without needing a restart.
- **Fast stop**: SIGTERM sets `STOP` and cancels the active `tdl` process group
  (`SIGTERM`, wait `CLONEGRAM_STOP_GRACE`, then `SIGKILL`). The interrupted block
  is not marked `failed` nor increments `attempts`; it remains
  pending and is redone on the next start. `KillMode=mixed` +
  `TimeoutStopSec=120`.
- **Timeout**: `Popen` with timeout `CLONEGRAM_PART_TIMEOUT` (3h); `exit=124`.
- **Retry**: `failed` with `attempts < MAX` returns on the next pass, after 5 min.
- **Hybrid**: block with `max_bytes <= CLONEGRAM_TMP_RAM_MAX` (default 1 GiB),
  `MemAvailable >= max_bytes + 1.5 GiB` and space in `/dev/shm` → tmpfs; otherwise
  disk. Strict `tmpfs` also considers total block `bytes`.
- **Cleanup**: orphan `tdl_*` on startup and after block cancellation.
- **Log**: `forward-run.log` is rotated by the worker on startup and after each
  block when it reaches 5 MiB (copytruncate, preserving the systemd fd),
  keeping up to 3 backups `forward-run.log.1..3`.

## systemd

`clonegram.service` (user), `Restart=on-failure`, `RestartPreventExitStatus=75`,
`KillMode=mixed`, `TimeoutStopSec=120`, `CPUWeight=20`, `IOWeight=10`,
`Nice=10`; the env file is loaded by the Python entrypoint (`clonegram.__main__`),
without `EnvironmentFile` in systemd (avoids propagating arbitrary variables to the
process).
Clean completion (`worker-state.json` `complete`/`failed_exhausted`, exit 0) does
not restart; failures (exit ≠ 0, except 75) restart. `loginctl enable-linger`
ensures start on boot. The alert/backup/prune service units (triggered
by timers) use the repository/site-packages as `WorkingDirectory` and
`CLONEGRAM_DIR=paths.BASE` separately; in pipx, reinstalling/moving the venv
requires running `clonegram install` again.

## Security

- IDs and token stay outside the repo (`$XDG_CONFIG_HOME/clonegram`, default
  `~/.config/clonegram`, mode 600).
- The repo contains only code.
- The account only needs member access to the source and admin on the destination.
- The bot needs `can_manage_topics`; `can_delete_messages` for repair.
- `repair` only deletes extras with `--force-extras`.

## Observability

- `status --json` includes `version`, `running`, `paused`, `manager`, `sid/part`,
  progress, `failed_parts`, `worker_state`, `last` and, during an active block,
  `block_percent`/`block_overall_percent`/`block_items_done`/
  `block_items_total`/`block_current_item`/`block_eta`/`block_speed`/
  `block_bytes`/`block_elapsed`. The block percentage is estimated by counting
  completed items (`done!` in the log) weighted by the manifest `count`, with
  `items_done` capped at `items_total`; without `count`, it uses the current item.
  State/manifest with invalid JSON or format
  returns a friendly error (exit 1) and the TUI shows the error on the Dashboard instead of
  exiting.
- `collect_status` caches `forward-state.json`, `parts2-manifest.json` and
  `worker-state.json` by `mtime_ns`/size/inode; the TUI avoids rereading the
  manifest (~2 MB) on every iteration while the files do not change.
- `_with_pause` catches `TimeoutError` (clears the pending pause when there was no
  manual pause), and `KeyboardInterrupt`/TUI cancellation also remove pending
  pause from commands that pause the worker.
- Paths follow XDG defaults: config in `$XDG_CONFIG_HOME/clonegram`, data in
  `$XDG_DATA_HOME/clonegram`, cache in `$XDG_CACHE_HOME/clonegram`; explicit
  `CLONEGRAM_*` overrides win. Legacy `~/Projects/clonegram` data (and legacy
  `~/.config/clonegram` when `XDG_CONFIG_HOME` is customized) remains the
  writable fallback only when legacy markers exist and XDG data does not; new
  installs never create `~/Projects`. `clonegram migrate-xdg` moves known
  data/config/cache/legacy backups and updates env/units without touching code
  or `.git`, with dry-run, validation, rollback and `--keep-legacy`. Tests
  isolate `HOME`, `XDG_*`, `CLONEGRAM_*` and systemd unit dirs via
  `tests/conftest.py`.
- In systemd, stdout goes to `forward-run.log`; in a container, status uses the
  most recent `forward-logs/` log. `clonegram logs` and the TUI Logs tab
  use `logview` (fallback to the most recent `.log`/`.log.gz`, filters, ANSI
  stripping only on display and incremental follow; compressed logs are read
  transparently, while `-f` requires a plain `.log`). `prune-logs` protects the
  latest and active block logs, compresses old `.log` files to `.log.gz` after
  `--compress-after-days`, and enforces `--max-bytes`/`CLONEGRAM_LOGS_MAX_BYTES`
  (default 512MiB) with a lock; `--dry-run` separates would-compress and
  would-remove actions.
- `doctor` validates JSON, disk, `/dev/shm`, bot, unit and lock.
- `alert check` and `prune-logs` (when not `--dry-run`) use non-blocking
  `flock` (`alert-state.json.lock` and `forward-logs.lock`) to avoid
  concurrent executions; the second process returns a friendly error.
- `alert check` during `auth-paused` queries `getUpdates` and accepts `/resume`
  in `CLONEGRAM_ALERT_CHAT_ID` (message after the pause), validates with
  `tdl chat ls` and resumes the worker; the offset is in `alert-state.json`
  (`auth_offset`). `clonegram login` does the same path immediately after
  login, serialized by `tdl-auth.lock`.
- `Bot` errors redact the token (`***`/`bot***`) before exposing descriptions.

## Backup

- `backup run` validates before archiving and after generating the tar: `forward-state.json`
  (object), `parts2-manifest.json` (list of objects with `sid`/`name`), the
  presence of `parts2/<sid>/<name>` for each manifest block and the consistency
  of `done` records with the manifest (`state.part_matches`).
- `backup verify` redoes `.sha256`, tar reading and those same semantic
  checks, listing missing/divergent parts.
- `backup setup`, `set_enabled` and the TUI backup screen roll back the
  full previous snapshot (destination, retention, full-raw and automatic) when the
  timer fails; on disable failure the state remains disabled.
