# CloneGram

CloneGram clones a Telegram group/channel (including forums with topics) to
another group of yours, using [tdl](https://github.com/iyear/tdl) as the
transfer engine and a resumable worker, with integrity verification and repair.

> Only use content that is yours or that you have authorization to copy. Using
> a user account is subject to Telegram API limits and terms.

## What it does

- Exports the source history (messages, media, topics) to JSON.
- Splits into configurable blocks per topic (default: 2 GiB, preserving albums).
- Copies in `clone` mode (no forwarding header).
- Creates topics on the destination via Bot API and routes each block to the right topic.
- Uses disk or tmpfs (`/dev/shm`) per block, according to size and available RAM.
- Verifies integrity by text + name + document size.
- Repairs missing items and, with `--force-extras`, removes duplicates.
- Optional `deep-verify`: downloads source and destination and compares SHA-256.
- Resumable worker, with pause, lock, timeout, systemd and auto-start on boot.
- TUI with live status and action menu.
- Deploy on systemd, Docker, Podman and LXC.

## Requirements

- Linux (tested on Debian 13), Python 3.10+.
- [`tdl`](https://github.com/iyear/tdl) on `PATH` (`~/.local/bin/tdl`).
- Telegram account (`tdl` session via QR/code).
- A Telegram bot with **Manage Topics** and **Delete Messages** permission
  in the destination group.
- User systemd for service mode; without systemd, run
  `python -m clonegram worker` manually.
- `jq`/`curl` are optional (diagnostics convenience only).

## Installation

### Repository checkout (local wrapper + systemd)

```bash
./clonegram.sh install     # tdl/python, 600 env/token, local wrapper, systemd unit, enable, linger
./clonegram.sh bootstrap   # export, signatures, blocks and topics (idempotent)
./clonegram.sh start
./clonegram.sh doctor      # pre-flight
```

`install` also creates/updates the `~/.local/bin/clonegram` wrapper pointing to
`clonegram.sh`; if `~/.local/bin` is not in `PATH`, add it to your shell.
`install --start` starts right away. `install --force` recreates env/token.
`bootstrap --force` redoes the export and all artifacts.

### Via pipx/Python package

The package uses Python >=3.10 and adds no runtime dependencies; `tdl` remains
external on `PATH`.

```bash
pipx install .             # from the checkout
pipx ensurepath
clonegram --version
clonegram install          # env/token, systemd unit, enable and linger
```

When PyPI publication is enabled (`PYPI_PUBLISH=true` with Trusted
Publishing), `pipx install clonegram`; `uv tool install .` also works from the
checkout. In a package installation, the `clonegram` command is the pipx/pip
console script and `clonegram install` does not create/overwrite the local
wrapper `~/.local/bin/clonegram` (the wrapper is only installed in a checkout
with `clonegram.sh`). Unit templates live in `clonegram/templates/` inside the
package; `clonegram.sh` remains available in the checkout. Docker/Podman deploy
and `man ./docs/clonegram.1` still require the repository checkout.

### Manual configuration

Paths follow XDG: config in `$XDG_CONFIG_HOME/clonegram` (default
`~/.config/clonegram`), data in `$XDG_DATA_HOME/clonegram` (default
`~/.local/share/clonegram`) and cache in `$XDG_CACHE_HOME/clonegram`; explicit
`CLONEGRAM_*` overrides still win. Existing installations with data in
`~/Projects/clonegram` keep using that legacy directory until migrated with
`clonegram migrate-xdg` (`--dry-run` first, worker stopped). New installations
never create `~/Projects`. The examples below show the default config path.

1. Log in to tdl:

   ```bash
   tdl login -T qr
   ```

2. Create the env outside the repository:

   ```bash
   mkdir -p ~/.config/clonegram
   cat > ~/.config/clonegram/env <<'EOF'
   CLONEGRAM_SOURCE_ID=1234567890
   CLONEGRAM_DEST_ID=9876543210
   CLONEGRAM_RAW_CHAT_ID=9876543210
   CLONEGRAM_CHAT_ID=-1009876543210
   EOF
   chmod 600 ~/.config/clonegram/env
   ```

   - `SOURCE_ID`: numeric source id (without `-100`).
   - `DEST_ID`: numeric destination id (without `-100`).
   - `RAW_CHAT_ID`: destination id for tdl (without `-100`).
   - `CHAT_ID`: destination id for Bot API (`-100...`).

3. Bot token:

   ```bash
   printf '%s' 'TOKEN' > ~/.config/clonegram/bot.token
   chmod 600 ~/.config/clonegram/bot.token
   ```

4. systemd unit (`install` does this automatically):

   ```bash
   ./clonegram.sh install
   loginctl enable-linger "$USER"
   ```

The unit uses `ExecStart=python -u -m clonegram worker`; the env file is loaded
by the Python entrypoint (`clonegram.__main__`), without `EnvironmentFile` in systemd.

## Usage

```bash
./clonegram.sh tui              # full interface
./clonegram.sh                  # no args: chooses runtime and temp mode
./clonegram.sh status           # summary state
./clonegram.sh status --json    # monitoring (exit 1 when stopped)
./clonegram.sh doctor           # deps, bot, disk, systemd and lock
./clonegram.sh start            # start the systemd unit
./clonegram.sh start --dry-run  # simulate one block, without writing state
./clonegram.sh stop             # stop quickly; interrupts the current block (it will be redone)
./clonegram.sh restart          # stop + start
./clonegram.sh service          # unit, active, boot and linger
./clonegram.sh service on --now # enable at boot and start
./clonegram.sh service off --now# disable and stop
./clonegram.sh pause            # async pause at end of block
./clonegram.sh pause --wait     # wait for the worker to pause (graceful stop)
./clonegram.sh resume
./clonegram.sh login            # tdl login (menu: default QR, code or desktop)
./clonegram.sh logs 100         # last lines of forward-run.log
./clonegram.sh logs --errors --last 50
./clonegram.sh logs --grep auth --level warn -f
```

`stop` cancels the active `tdl` and does not wait for the block to finish; the
interrupted block remains pending and is redone on the next start. To wait for
the current block to finish, use `pause --wait` (up to `CLONEGRAM_PART_TIMEOUT` + 5 min)
and then `stop`.

CLI help (in English):

```bash
./clonegram.sh --help
./clonegram.sh --version   # or -v
./clonegram.sh help
./clonegram.sh help bootstrap
./clonegram.sh bootstrap --help
man ./docs/clonegram.1
```

### TUI

The TUI has six tabs: Dashboard, Worker, System, Settings, Maintenance and Logs.
The TUI interface (tabs, actions, prompts, footers, toasts and help) is in
English. `Tab`/`Shift+Tab` or `1..6` switch; `q` quits and `?` opens the
contextual help for the active tab (closed with `?`, `Esc` or `q`). `d` toggles
density in any main tab: `full` shows full diagnostics, borders and tail;
`essential` removes borders/secondary diagnostics and frees more useful lines
in actions, System, Logs and modals. `t` (on the Dashboard) toggles the
theme (`dark`/`light`/`mono`); density and theme are stored in
`$XDG_CONFIG_HOME/clonegram/tui.json` (default `~/.config/clonegram/tui.json`;
defaults via `CLONEGRAM_TUI_DENSITY`, `CLONEGRAM_TUI_THEME` and file via
`CLONEGRAM_TUI_FILE`). `l` opens the log.

In Logs, `/` searches (case-insensitive), `n`/`N` go to the next/previous one and
`Esc` clears the search; `e`/`w` filter errors/warnings, `f` toggles follow, `r`
refreshes, `g`/`G` go to top/bottom and `PgUp`/`PgDn` scroll pages. ANSI codes
and `\r` are stripped only on display (the original log is preserved); without
`forward-run.log`, it uses the most recent `forward-logs/*.log` or
`forward-logs/*.log.gz` (gzip-compressed block logs are read transparently).
In the gutter, `!`
marks an error and `~` a warning (including in the `mono` theme). The mouse selects tabs and
action items, and the wheel scrolls the log.

Status is cached by `mtime_ns`/size/inode of the state and manifest, so
the TUI does not reread the whole JSON on every update. Invalid state/manifest
appears as an error on the Dashboard without crashing the TUI. In the bootstrap
preview, stale answers are discarded; cancelling an action that pauses the worker removes the
pending pause created by it, preserving a pre-existing manual pause.

While a block is being processed, the Dashboard and `clonegram status`
show a bar with the **block** progress (estimated by item count:
`(completed items + % of current item/100) / total items`), with `item x/y`,
ETA and current item speed, read from the end of
`forward-logs/<sid>-<part>.log`. `status --json` exposes `version`,
`block_percent` (current item), `block_overall_percent` (block),
`block_items_done`, `block_items_total`, `block_current_item`, `block_eta`,
`block_speed`, `block_bytes` and `block_elapsed`. Without `count` in the manifest, the bar uses
the current item percentage as fallback. `tdl` resets the percentage for each
message/file, so the raw percentage is always for the item in progress.

### Upload performance

```bash
./clonegram.sh tune                        # effective values, origin and limits
./clonegram.sh tune --threads 8 --pool 16  # write to env (merge)
./clonegram.sh tune --threads 8 --restart  # write and restart (applies after the block)
./clonegram.sh tune --reset                # remove the keys (back to defaults)
./clonegram.sh bench --last 30             # MB/s, p10/p90 and ETA per configuration
```

Keys in `~/.config/clonegram/env`: `CLONEGRAM_TDL_THREADS` (1..16),
`CLONEGRAM_TDL_POOL` (1..64), `CLONEGRAM_TDL_DELAY` (`0`, `200ms`, `1s`, `2m`) and
`CLONEGRAM_TDL_LIMIT` (1..8). The current default is `16/16/200ms/2`, measured with
`tdl upload` in a disposable group; `clonegram bench` compares blocks by
configuration and projects the ETA. The TUI exposes the same screen under
**Performance (upload)**.

### Temporary files, I/O and shutdown

The worker accepts `CLONEGRAM_TMP_MODE=auto|tmpfs|disk` (default `auto`) and
`CLONEGRAM_TMP_RAM_MAX` (default `1GiB`). In `auto` mode, a block uses
`/dev/shm` when the largest file fits in `CLONEGRAM_TMP_RAM_MAX`, there is at least
`max_bytes + 1.5 GiB` of available RAM and enough space in `/dev/shm`; otherwise
it uses `CLONEGRAM_TMP_DISK` (default `<CLONEGRAM_DIR>/tmp`). Larger blocks can be
directed to another disk, for example:
`CLONEGRAM_TMP_DISK=/mnt/secondary_repository/clonegram-tmp`.

In systemd, the unit uses `TimeoutStopSec=120`, `KillMode=mixed`, `CPUWeight=20`,
`IOWeight=10` and `Nice=10`. On receiving `SIGTERM`, the worker cancels the active
`tdl` process (process group) within `CLONEGRAM_STOP_GRACE` seconds
(default 15) and does not mark the block as `failed`; it is redone on the next start.

### Alerts

The bot already used for topics also sends alerts to your DM. On first use,
open the bot on Telegram and send `/start`.

```bash
clonegram alert setup      # capture the DM (or --forum for a topic)
clonegram alert install    # systemd timer every 5 min
clonegram alert test       # delivery test
clonegram alert status
clonegram alert check --dry-run
```

Rules: worker stopped, `tdl` unauthorized, new failures (≥5 since the last
check), no block completed for more than 4h and low disk space
(<10 GiB free or <10%). `install` enables the timer by default; use
`--no-alerts` to skip. When the clone finishes (`worker-state.json` with
`state=complete` and the current manifest stamp), `down` and
`stalled` alerts are suppressed; failures with exhausted attempts (`failed_exhausted`)
keep alerting. If the manifest changes later (e.g., `bootstrap`), the old state
no longer applies.

If `tdl` loses authorization in the middle of a pass, the worker pauses on the first
auth failure, does not record `failed` or increment attempts, and writes the
`auth-paused` marker. Run `./clonegram.sh login` (asks for the type: default QR, code
or desktop; `--type qr|code|desktop` skips the menu): the wrapper validates with
`tdl chat ls` and resumes the worker automatically (validation usually ~1 min; timeout 2 min). If you prefer to run
`tdl login -T qr` directly, send `/resume` in the chat `CLONEGRAM_ALERT_CHAT_ID`; the
alerts timer validates and resumes (up to ~7 min: 5 min from the timer + up to 2 min of
validation). Manual pause is not resumed automatically.

### Backup

Backup is opt-in (disabled until configured) and never includes secrets
(`bot.token`, `env`, `.env`, keys/credentials), logs, `tmp` or `.git`.

```bash
clonegram backup setup              # destination, enable?, retention, full-raw
clonegram backup run [--dry-run]
clonegram backup status
clonegram backup list
clonegram backup verify [name]
clonegram backup enable|disable          # enable/disable automatic + timer
clonegram backup install|uninstall       # aliases for enable/disable
```

The default destination is `$XDG_DATA_HOME/clonegram-backups`
(`~/.local/share/clonegram-backups` when unset), and can be changed with
`backup setup --dir`/`backup.json`. Legacy installs still using legacy data
keep the legacy backup destination until `backup setup` or `migrate-xdg`;
`migrate-xdg` moves legacy backups (and rewrites an explicit legacy `dir` in
`backup.json` to the XDG destination). Backup generates
`clonegram-backup-YYYYMMDD-HHMMSS.tar.gz` + `.sha256` with state, manifest,
`parts2/`, metadata and `full-raw.json` (optional). Default retention keeps the
14 most recent. The daily systemd timer (`clonegram-backup.timer`, 03:00) is only
enabled when automatic backup is on. `verify` checks `.sha256`,
opens the tar and validates state/manifest, the existence of each manifest part in
`parts2/` and the consistency of `done` blocks with the manifest. Creation also
rejects the source if these checks fail. If the timer fails to save the
configuration, `setup` and the TUI restore the full previous set of
destination/retention/full-raw (staying disabled when timer removal
fails).

In the TUI, **Settings → Backup** lets you edit destination, automatic, retention and
`full-raw`, save (`s`), run now (`r`) and see the last backup/timer.

### Bootstrap and blocks

```bash
./clonegram.sh bootstrap --dry-run --size 2GiB     # exact preview, does not pause
./clonegram.sh bootstrap --dry-run --size 2GiB --content-aware
./clonegram.sh bootstrap --split --size 2GiB       # apply
./clonegram.sh bootstrap --split --size 2GiB --content-aware
./clonegram.sh bootstrap --split --size 512MiB
./clonegram.sh bootstrap --split --size 1.5GiB
./clonegram.sh bootstrap --no-split                # rejected if topic > 4GiB
./clonegram.sh bootstrap --block-gb 1 --block-mb 500   # legacy
```

`--size` accepts `G/GiB` and `M/MiB` (binary). Default **2 GiB**; above 2 GiB
requires `-y`, above 4 GiB is rejected. Topics larger than the target are split
into more blocks; albums remain whole and may exceed the target.

`--dry-run` shows blocks, min/median/max, largest blocks and how many `done`
would be redone; it does not change manifest/parts/state.
Migration: `clonegram migrate-xdg --dry-run` lists legacy data/config/backup
and unit changes; run `clonegram migrate-xdg -y` with the worker stopped (or
`--keep-legacy` to copy instead of move). Conflicts abort before writing. Without `--content-aware`,
re-splitting with progress requires `-y` and resends what was already sent. With
`--content-aware`, old `done` blocks are preserved (payloads and state) and
only pending content is repacked into new blocks; the preview shows
`done_preserved` and `new_blocks`. The TUI uses `--content-aware` by default.
Preservation is by message ID: content edits in already-completed messages are not
resent. `--no-split` is rejected when any topic exceeds 4 GiB. Exports (`full-raw.json`/`chats.json`) are written to a temporary file and
atomically replaced only after success; failure preserves the previous ones. A
`done` block is only reused when `count`/`bytes`/`sha256` are compatible
when present (legacy fields are accepted).

If the worker is running, `bootstrap` pauses it at the end of the block; on resume,
the worker detects that `parts2-manifest.json` changed, reloads the manifest and
recalculates the queue without needing a restart. If the manifest changes during a block,
the current block finishes and is saved before reload.

### Maintenance

```bash
./clonegram.sh verify-topic <sid>              # missing/duplicates
./clonegram.sh repair-topic <sid> -y           # resend missing
./clonegram.sh repair-topic <sid> -y --force-extras  # delete extras too
./clonegram.sh deep-verify <sid> -y            # SHA-256 of 5 files up to 200 MB
./clonegram.sh deep-verify <sid> --max-mb 100 --limit 10 --all
./clonegram.sh reset-topic <sid>               # recreate the topic and reset state
./clonegram.sh reset-topic <sid> --force --no-restart
./clonegram.sh retry --auth --dry-run          # list auth failures
./clonegram.sh retry --auth -y                 # reset attempts of those failures
./clonegram.sh prune-logs --dry-run            # list compress/remove actions
./clonegram.sh prune-logs --days 3 --max-bytes 512MiB -y
./clonegram.sh prune-logs --compress-after-days 1 --max-bytes 1GiB
./clonegram.sh prune-logs --install --days 3   # daily systemd timer (03:30)
./clonegram.sh prune-logs --uninstall
```

`repair-topic` **does not delete extras by default**; it lists the IDs and keeps
the messages. Use `--force-extras` only when you are sure the extras are
from the clone and not user conversations.

`retry --auth` pauses the worker at the end of the block, resets `attempts` only for
parts whose last log has an auth error and resumes. Generic failures are not
touched; use `--dry-run` to check the list first.

`prune-logs` removes block logs older than `--days` (default 3), always keeps
the most recent log and the active block log, and compresses older logs to
`.log.gz` after `--compress-after-days` (default 1). A total size cap
`--max-bytes` (default `512MiB`; `0` disables) compresses and then removes the
oldest unprotected logs until the directory fits; `CLONEGRAM_LOGS_MAX_BYTES` and
`CLONEGRAM_LOGS_COMPRESS_AFTER_DAYS` provide the same defaults. `--dry-run`
lists would-compress/would-remove without changing files; `-y` confirms without
a prompt. `--install [--days N]` installs/enables the daily systemd timer
(`clonegram-prune.timer`, 03:30, `Persistent=true`); `--uninstall` removes it.
`forward-run.log` is rotated automatically by the worker (5 MiB, up to 3
copies `.1..3`) so it does not grow indefinitely; `prune-logs` uses a lock so it
does not run twice.

## How it works

- `clonegram/worker.py`: queue, lock, pause, SIGTERM, timeout, RAM/disk hybrid,
  retry, `worker-state.json` (complete/blocked), `--once` and `--dry-run`.
- `clonegram/partition.py`: export scan, albums, photo/document size,
  blocks and `max_bytes`.
- `clonegram/progress.py`: parser of the `tdl` current block/item progress
  in block logs (`block_overall_percent`, `block_percent`, ETA/speed).
- `clonegram/topics.py`: normalizes titles and creates topics with 429 retry.
- `clonegram/verify.py` / `pairing.py`: comparison by signature.
- `clonegram/repair.py`: resends missing items and, with the flag, deletes extras.
- `clonegram/deep.py`: download source+destination and SHA-256.
- `clonegram/reset.py`: recreates topic and clears state for the sid.
- `clonegram/tui.py`: curses interface.
- `clonegram/cli.py`: commands, status and doctor.
- `clonegram/service.py`: systemd, pause/stop/start.
- `clonegram/deploy.py`: systemd/Docker/Podman/LXC.
- `clonegram.sh`: thin wrapper (`python -m clonegram`).

The Python scripts from the previous shell version were removed; the current flow uses
the package. Unit templates live in `clonegram/templates/` (package data).

## Development

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m pytest -q
.venv/bin/python -m ruff check clonegram tests
.venv/bin/python -m compileall -q clonegram tests
```

Optionally, to build wheel/sdist locally: `python -m build` (the `build`
package is a development tool, not a runtime dependency).

CI in `.github/workflows/ci.yml`: Python 3.10–3.13 matrix, `compileall`,
shellcheck, ruff, pytest with minimum 70% coverage, Docker image build
(base image `python:3.13-slim`) and `package` job with wheel/sdist build,
console script smoke test and artifact inspection.
Release on tag `v*` builds wheel/sdist once, attaches them with `SHA256SUMS`
to the GitHub Release, publishes the image to GHCR, creates the release and can
optionally publish to PyPI via Trusted Publishing (`PYPI_PUBLISH=true`). The
standard release policy (SemVer + Conventional Commits + Keep a Changelog +
protected Release PR workflow) and mandatory checklist (**on every
release/bump, update the release**) are in
[docs/release.md](docs/release.md); history is in
[CHANGELOG.md](CHANGELOG.md).

## Documentation

- [Architecture and state](docs/architecture.md)
- [Troubleshooting](docs/troubleshooting.md)
- [Container (Docker/Podman/LXC)](docs/container.md)
- [Merge checklist](docs/merge-checklist.md)
- [Release and versioning](docs/release.md)
- [Changelog](CHANGELOG.md)
- [Manual (English man page)](docs/clonegram.1)

## Limitations

- The **General** topic (sid 1) is not cloned; messages without a topic are ignored.
- Polls, invoices and locations are not copied.
- Views, reactions, comments and forwards are not copied.
- Messages resent in repair go to the end of the topic.
- `deep-verify` validates bytes, but costs 2x the file size in traffic.
- An interrupted block can duplicate up to the block size; use verify/repair.
- Photos use the largest known size for block sizing, but
  verification ignores size (Telegram recompresses).
- The account may experience rate limiting/flood wait on large volumes.

## License

MIT — see [LICENSE](LICENSE).

[`tdl`](https://github.com/iyear/tdl) is a separate program, distributed under
AGPL-3.0, and is **not** included in this repository. If you distribute an image
or package that includes tdl, comply with its license separately.
