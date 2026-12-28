# Python Refactor — main

Status: **merge and cutover completed** on `main`. The retry patch landed in
`fdd24f0` (`patch/retry`), CI green; the first real retry finished with 0 failures.
Current release: `v1.0.1`.
Unit with `ExecStart=/usr/bin/python3 -u -m clonegram worker`. The rollback
window was closed and the old artifacts removed; historical recovery remains in
git/tag `v1.0.0`.

## Ported to the package

- `clonegram/`: `config`, `paths`, `state`, `lock`, `parts`, `signatures`, `pairing`.
- `clonegram/telegram/`: `tdl` (forward/export/download/chat ls) and `bot` (getMe,
  getChat, getChatMember, topics, delete).
- `clonegram/worker.py`: queue, lock, pause, SIGTERM, timeout, RAM/disk hybrid,
  `--once` and `--dry-run`.
- `clonegram/service.py`: running, pause/resume, start/stop (systemd), fast stop.
- `clonegram/verify.py`: destination export, pairing, report and exit codes 0/2/3.
- `clonegram/repair.py`: deletes duplicates via bot and resends missing via tdl.
- `clonegram/deep.py`: source+destination download and SHA-256.
- `clonegram/reset.py`: deletes/recreates the topic and resets state for the sid.
- `clonegram/partition.py`: export scan, partition with albums, max_bytes and topics manifest.
- `clonegram/topics.py`: title normalization and topic creation with 429 retry.
- `clonegram/install.py`: 600 env/token, bot validation, unit, enable and linger.
- `clonegram/bootstrap.py`: export, source-topics, signatures, blocks, max_bytes,
  topics manifest and creation on destination.
- `clonegram/tui.py`: curses TUI over the package's status/CLI.
- `clonegram.sh`: thin wrapper (`python -m clonegram`) and unit template with
  `ExecStart=python -u -m clonegram worker`.
- `clonegram/cli.py`: `status [--json]`, `doctor`, `worker`, `start`, `stop`,
  `pause`, `resume`, `verify-topic`, `repair-topic`, `deep-verify`,
  `reset-topic`, `install`, `bootstrap`, `tui`.

## Post-merge

- Cutover completed to `python -m clonegram worker`; rollback tested and
  removed after the retry finished with 0 failures.
- Old Python scripts removed from repo; historical recovery via git/tag
  `v1.0.0`.
- Package `start`/`stop` already manage the new unit.
- Tag/release `v1.0.0` published; CI publishes image to GHCR.

## Container (validated)

- Multi-stage `Dockerfile` (tdl v0.20.4 with checksum), `docker-compose.yml`,
  `.dockerignore` and `docs/container.md`.
- Parts resolved from `CLONEGRAM_DIR` (`paths.part_path`), allowing
  mounting state in `/data` without relying on absolute manifest paths.
- Validation: build ok; `status`/`doctor` ok; `worker --dry-run` ok (empty state);
  real block in test topic **100/100**, `exit=0`, 158s; scratch deleted and
  production resumed.

## Runtime and temp mode

- `CLONEGRAM_TMP_MODE=auto|tmpfs|disk`:
  - `auto`: hybrid (RAM when the largest file fits in `CLONEGRAM_TMP_RAM_MAX`
    (default 1 GiB), `MemAvailable >= max_bytes + 1.5 GiB` and there is space in
    `/dev/shm`);
  - `tmpfs`: always RAM; block fails with `exit=126` if it does not fit;
  - `disk`: always disk.
- `clonegram deploy` asks runtime (systemd/Docker/Podman/LXC) and temp mode;
  Docker/Podman run build+run; LXC displays the guide; `--dry-run` shows the commands.
- `./clonegram.sh` **with no arguments** opens the runtime/temp selector; the TUI has
  "Choose runtime / deploy" and "Bootstrap / blocks".
- Configurable bootstrap: `--split --block-gb N --block-mb N` or `--no-split`
  (one block per topic); interactive when no flags.
- Docker validated in all three modes (`auto`→disk with low RAM, `tmpfs`→RAM,
  `disk`→disk) and `tmpfs` e2e **100/100** (`tmp=ram`, 147s).
- **5.4.2 rootless** Podman validated: build, status, doctor, dry-run and e2e
  **100/100** (`tmp=ram`, 155s) with `--userns=keep-id`.
- Privileged LXC validated (Debian trixie): `status`, `doctor`, `dry-run` and
  e2e **100/100** (`tmp=disk`, 156s). Docker leaves `FORWARD` in `DROP`;
  besides `lxc-net` NAT, forward rules for `lxcbr0` are needed
  (documented in `docs/container.md`). Rootless remains blocked on this
  host by AppArmor/sysfs/netns.

## Tests

```bash
cd ~/Projects/clonegram
~/Projects/clonegram/.venv/bin/python -m pytest -q
```

118 tests: worker (done/timeout/dry-run/lock/tmp-modes, tdl failure/timeout,
env file, stale state, missing thread), verify/report, repair payload and
extras, atomic reset, service (PAUSED/PID, stop/kill, start active), state,
lock, paths, parts, signatures, pairing, config, CLI (status, pause, logs,
deep -y, start --dry-run, restart), partition (scan/albums/photos/max_bytes),
topics (failure), choose_tmp, deploy (build-first/rollback), install and TUI args.
TUI/doctor: tmux render and package doctor validated manually.
Plan: `docs/merge-checklist.md`; issues: milestone "Pre-merge hardening".

Isolated validation (2026-11-30):
- production paused at 169/5814 (2.31%);
- package status on the copy: `done_parts=169`, `percent=2.31`, 0 failures;
- `worker --dry-run` on the copy: simulated `sid=43812 part=2`, without writing state;
- real block in test topic (scratch 2772): `sid=31698 part=1`, 100 msgs,
  package worker `exit=0`, `err=0`, 160s; topic with **100/100** messages;
  topic deleted and production resumed;
- production resumed at 170/5814.

## Merge criteria

- [ ] full command and exit code parity
  (still need to decide tmux fallback and `worker --tmp-mode`)
- [x] `status --json` with the same fields + `paused`
- [x] real worker processing a block in a test topic
- [x] 118 tests passing
- [x] install/bootstrap ported
- [x] TUI ported (render validated)
- [x] wrapper and unit template pointing to the package
- [x] dry-run on a state copy, without writing
- [x] real block in test topic (100/100)
- [x] Docker container validated (build, status, doctor, dry-run and e2e)
- [x] temp modes in Docker (`auto`, `tmpfs`, `disk`)
- [x] Podman installed and validated (rootless, e2e 100/100)
- [x] privileged LXC validated (status/doctor/dry-run/e2e 100/100)
- [x] CI/CD: 3.10–3.13 matrix, ruff, coverage, Docker build, GHCR release
- [ ] approval to merge

## Security

- Do not run the worker from this branch against real state while systemd
  is active (the lock prevents it, but avoid it).
- Do not merge without validation and approval.

## History

- `0270cdd` package + worker + status/doctor.
- `f9cb282` verify/repair/deep/service.
- `2c3e3ee` main merge (includes destination peer fix in repair).
