# Troubleshooting

Always start with:

```bash
./clonegram.sh doctor
./clonegram.sh status
./clonegram.sh status --json | jq .   # exit 1 when stopped
```

## XDG paths and legacy migration

New installs use `$XDG_CONFIG_HOME/clonegram` (default `~/.config/clonegram`),
`$XDG_DATA_HOME/clonegram` (default `~/.local/share/clonegram`) and
`$XDG_CACHE_HOME/clonegram`. Existing data in `~/Projects/clonegram` keeps
working until migrated. To migrate:

```bash
./clonegram.sh stop
./clonegram.sh backup run --dry-run
./clonegram.sh migrate-xdg --dry-run
./clonegram.sh migrate-xdg -y            # or -y --keep-legacy to copy
```

Stop the worker first; conflicts (including both legacy and XDG data
directories) abort without overwriting. `migrate-xdg` moves known
data/config/legacy backups, rewrites legacy `backup.json` destinations, updates
`CLONEGRAM_*` path overrides and systemd units (moving units from
`~/.config/systemd/user` to `$XDG_CONFIG_HOME/systemd/user` when customized),
and reloads the user manager. Symlinks in legacy roots/env or leftover
`.migrate-*` artifacts abort with a clear error. Keep `WorkingDirectory` and
the repository checkout untouched. `doctor` warns when both legacy and XDG
data/config exist; resolve the conflict before proceeding.

## Worker does not start

```bash
systemctl --user status clonegram.service --no-pager -n 30
```

- `FileNotFoundError: tdl` → `~/.local/bin` outside the unit's `PATH`. Run
  `./clonegram.sh install` to rewrite the unit.
- `error: set CLONEGRAM_DEST_ID` → missing/incomplete env. Run `install`.
- `error: another worker is already running (worker.lock)` → there is another worker. Stop with
  `./clonegram.sh stop` before starting again.
- Service in `activating (auto-restart)` → see `journalctl --user -u clonegram`.

## "Current database is used by another process"

The tdl bolt (`~/.tdl/data`) is exclusive. Stop the worker before running any
manual tdl command:

```bash
./clonegram.sh stop
tdl chat ls
./clonegram.sh start
```

## tdl not authenticated

```bash
./clonegram.sh login          # choose QR (default), code or desktop; validates and resumes
# or:
tdl login -T qr               # direct login
```

If the session was corrupted after a power outage, log in again (`tdl login -T qr`).
If the worker paused due to loss of auth, the `auth-paused` marker is written and the
worker can be resumed in three ways:

- `./clonegram.sh login` (recommended; resumes immediately after validating `tdl chat ls`, usually ~1 min, timeout 2 min);
- `tdl login -T qr` followed by `/resume` in the chat `CLONEGRAM_ALERT_CHAT_ID`
  (`alert check` validates with `tdl chat ls` and resumes in up to ~7 min: 5 min from the
  timer + up to 2 min of validation);
- `./clonegram.sh resume` manually.

Manual pause (without `auth-paused`) is not resumed automatically. `Restart=on-failure`
covers failures with exit ≠ 0 (except 75), not intentional pause due to auth.

## Per-message errors in the log

| Error | Cause | Action |
|---|---|---|
| `MESSAGE_EMPTY` | empty text/only invisible characters | ignored (spacers) |
| `MEDIA_CAPTION_TOO_LONG` | caption > 1024 (non-premium) | 61 messages were left out; handle with reset/repair |
| `CHAT_WRITE_FORBIDDEN` | account without permission on destination | admin in the group |
| `FLOOD_WAIT_X` | Telegram limit | automatic; increase `--delay` if it persists |
| `FILE_REFERENCE_EXPIRED` | old reference | block retry resolves it |
| `TOPIC_ID_INVALID` | wrong thread | `./clonegram.sh reset-topic <sid>` |

## Missing or duplicate blocks

```bash
./clonegram.sh verify-topic <sid>
```

- `missing=0 extra=0` → intact.
- `missing=N` → `./clonegram.sh repair-topic <sid> -y`.
- `pending_blocks=N` → the topic has not finished yet; wait.
- `extra=N` → `repair-topic` lists the IDs and **does not delete** by default. Use
  `--force-extras` only if you are sure they are clone messages; extras
  may be user replies.

## Power outage

- systemd restarts on boot (linger + `Restart=on-failure`; clean completion
  does not restart).
- The block in progress is redone; it can duplicate up to the block size.
- Run `verify-topic`/`repair-topic` on the affected topic.
- State is atomic; it should not corrupt.

## Stop and shutdown

`./clonegram.sh stop` stops quickly: the worker cancels the active `tdl` process
(with up to `CLONEGRAM_STOP_GRACE`, default 15s, before `SIGKILL`) and exits without
marking the block as `failed`; the block remains pending and is redone on the
next start. The unit uses `TimeoutStopSec=120`, so shutdown does not wait for
the current block to finish.

To wait for the current block to finish before stopping, use `pause --wait` and then
`stop`. To inspect state without stopping, use `pause` (async).
`pause --wait` waits up to `CLONEGRAM_PART_TIMEOUT` (default 3h) + 5 min.

If shutdown still takes long, check the journal to see if `clonegram.service`
stayed in `Stopping` and confirm whether the `clonegram`/`tdl` processes responded to
`SIGTERM` (`systemctl --user status clonegram.service`).

## Disk / RAM

- `doctor` shows disk, `/dev/shm` and RAM.
- The worker uses RAM in `auto` mode when the largest file in the block fits in
  `CLONEGRAM_TMP_RAM_MAX` (default 1 GiB), there is at least `max_bytes + 1.5 GiB`
  of available RAM and space in `/dev/shm`; otherwise it uses `CLONEGRAM_TMP_DISK`.
- For large blocks on disk, the temporary file and page cache show up in
  `MemoryCurrent`/`memory.stat` of the cgroup; to spare the system SSD, point
  `CLONEGRAM_TMP_DISK` to another disk (e.g.:
  `/mnt/secondary_repository/clonegram-tmp`).
- In a container, default `/dev/shm` is 64 MB; mount `--tmpfs /dev/shm:size=512m` and
  adjust `CLONEGRAM_TMP_RAM_MAX` to the mounted size (e.g.: `480MiB`, leaving the
  32 MiB margin).

## Topic reset

```bash
./clonegram.sh reset-topic <sid> -y
```

Deletes and recreates the topic and redoes all blocks. Use when the damage is too
large for repair.

## Deep-verify

```bash
./clonegram.sh deep-verify <sid> --max-mb 100 --limit 5 -y
```

Downloads source and destination and compares SHA-256. Costs 2x the size of the
analyzed files. Report in `deep-verify-<sid>.json`.

## Logs

```bash
./clonegram.sh logs 100
./clonegram.sh logs --errors --last 50
./clonegram.sh logs --grep timeout --level warn 100
./clonegram.sh logs --errors -f
journalctl --user -u clonegram.service -f   # systemd
docker logs -f clonegram                    # container
```

`logs` strips ANSI/CR only on display (the original file stays intact) and uses
the most recent `forward-logs/*.log` or `forward-logs/*.log.gz` if
`forward-run.log` does not exist (compressed logs are read transparently;
`-f` follow requires a plain `.log`).

## Paused status

`status --json` exposes `paused`. The systemd service stays `active` during
pause; use `paused`/`pause` to know whether the worker is paused at the block.

## Reset with delete failure

`reset-topic` aborts if the delete fails. Use `--force` only if you accept
recreating even with the old topic possibly present. If create fails
after a delete, the sid's mapping/state is removed; run `bootstrap` to
recreate and reprocess.
