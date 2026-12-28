# Merge checklist — refactor -> main (historical)

Epic: https://github.com/guilhermeheats/clonegram/issues/15
Milestone: Pre-merge hardening

**Status:** merge completed on 2026-12-02 in commit `2a8955f`; `main` CI
green in run `46995882488`. systemd cutover completed on 2026-12-02:
`ExecStart=/usr/bin/python3 -u -m clonegram worker`, first new block
(`sid=2447/1`) with `exit=0`/`errors=0`; retry validated with 0 failures and rollback
window closed.

## P0 — blockers

- [x] #1 env file loaded before imports; `TMP_MODE` after load
- [x] #2 re-split does not reuse incompatible `done` state
- [x] #3 CLI/TUI parity (`deep -y`, `start --dry-run`, `restart`, `logs`, `--no-restart`)
- [x] #4 explicit bootstrap without `--force`; topic failure != 0
- [x] #5 deploy build-first + rollback

## P1 — high priority

- [x] #6 repair does not delete extras without `--force-extras`
- [x] #7 atomic reset (delete/create/mapping)
- [x] #8 photos in sizing/tmpfs
- [x] #9 status filters manifest, exposes `paused`, log in container
- [x] #10 robust pause/stop/start
- [x] #11 tdl and JSON timeouts/errors
- [x] #12 install unit-name/systemctl/deps
- [x] #13 aligned docs
- [x] #14 CI/CD and tests

## Code

- [x] merge diff reviewed
- [x] no secrets, tokens, `full-raw.json`, `parts2/`, logs or state
- [x] small commits and Conventional Commits
- [x] no unrelated changes
- [x] consistent version/license/README
- [ ] tmux fallback and `worker --tmp-mode` (remaining parity; non-blocking)

## Tests

- [x] `python -m pytest -q` green (118+)
- [x] `python -m compileall -q clonegram tests scripts`
- [x] `python -m ruff check clonegram tests`
- [x] `bash -n clonegram.sh` and shellcheck
- [x] smoke `python -m clonegram --help`, `start --help`, `deep-verify --help`
- [x] tests for env file, re-split, bootstrap, deploy, TUI args, status, tdl timeout, repair/reset
- [x] CI matrix 3.10–3.13 green
- [x] Docker build in CI green

## Runtimes

- [x] Docker: build, status, doctor, dry-run, e2e 100/100 (post-fixes)
- [x] rootless Podman: build, doctor, e2e 100/100 (post-fixes)
- [x] privileged LXC: status/doctor/dry-run/e2e 100/100 (post-fixes, text-only)
- [x] `docs/container.md` with updated evidence

## Merge

- [x] explicit user approval
- [x] merge `refactor/python` -> `main` without force (`2a8955f`)
- [x] push `main`
- [x] tag/release `v1.0.0` and `v1.0.1` (CI publishes GHCR)

## Cutover (post-merge)

- [x] install/update new unit (`./clonegram.sh install`)
- [x] safely stop old worker
- [x] start new worker and confirm `status`
- [x] `doctor` on the host
- [x] follow first real block (`sid=2447/1`, exit=0, errors=0)
- [x] rollback tested, kept for a window and removed after retry with 0 failures
- [x] remove legacy Python scripts from repo (only `scripts/clonegram.service` kept)

## Quick validation

```bash
cd ~/Projects/clonegram
~/Projects/clonegram/.venv/bin/python -m pytest -q
~/Projects/clonegram/.venv/bin/python -m ruff check clonegram tests
python3 -m compileall -q clonegram tests scripts
bash -n clonegram.sh
python3 -m clonegram --help
```

E2E Docker/Podman/LXC: pause production, use exclusive `~/.tdl`, run one block
in a scratch topic, check 100/100, delete the topic and resume.
