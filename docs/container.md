# Container (Docker/Podman/LXC)

The image runs the package worker (`python -m clonegram worker`) without systemd.
State, tdl session and secrets stay **outside** the image, via bind mount.

## Build

```bash
docker build -t clonegram:local .
```

The image downloads `tdl` v0.20.4 (checksum verified) in a separate stage and
copies only the binary. The `clonegram/` package is copied to `/app`.

## Run

Required mounts:

| Host | Container | Mode |
|---|---|---|
| `$XDG_DATA_HOME/clonegram` (default `~/.local/share/clonegram`; legacy `~/Projects/clonegram` until `migrate-xdg`) | `/data` | rw |
| `~/.tdl` | `/home/clonegram/.tdl` | rw |
| `$XDG_CONFIG_HOME/clonegram/env` (default `~/.config/clonegram/env`) | `/config/env` | ro |
| `$XDG_CONFIG_HOME/clonegram/bot.token` (default `~/.config/clonegram/bot.token`) | `/config/bot.token` | ro |

```bash
docker run -d --name clonegram \
  --restart on-failure:5 \
  --stop-timeout 120 \
  --health-cmd "python -m clonegram status --json" \
  --health-interval 60s --health-timeout 20s --health-retries 3 \
  --user "$(id -u):$(id -g)" \
  -e CLONEGRAM_DIR=/data \
  -e CLONEGRAM_ENV_FILE=/config/env \
  -e CLONEGRAM_BOT_TOKEN_FILE=/config/bot.token \
  -e HOME=/home/clonegram \
  -v "${XDG_DATA_HOME:-$HOME/.local/share}/clonegram:/data" \
  -v "$HOME/.tdl:/home/clonegram/.tdl" \
  -v "${XDG_CONFIG_HOME:-$HOME/.config}/clonegram/env:/config/env:ro" \
  -v "${XDG_CONFIG_HOME:-$HOME/.config}/clonegram/bot.token:/config/bot.token:ro" \
  --tmpfs /dev/shm:size=512m \
  clonegram:local worker
```

`--user` prevents files created in `/data` from becoming root on the host.
`/dev/shm` of 512 MB keeps the RAM/disk hybrid working (Docker's default is
64 MB; without it the worker falls back to disk). `--stop-timeout 120` gives the worker time
to cancel the active `tdl` and exit; without it Docker kills the worker in 10s.
Adjust `CLONEGRAM_TMP_RAM_MAX` to the size of `/dev/shm` (e.g.: `480MiB` with
`--tmpfs /dev/shm:size=512m`, leaving the 32 MiB margin) to allow
larger files in RAM.
The healthcheck uses `status --json` (exit 1 when stopped).

## Compose

```bash
docker compose up -d --build
docker compose logs -f
docker compose exec clonegram python -m clonegram status --json
```

Compose uses `${HOME}`/`XDG_*` and the host groups; adjust
`CLONEGRAM_UID`/`CLONEGRAM_GID` if needed (default 1000/1000). It also sets
`stop_grace_period: 120s` and the 60s healthcheck. Existing installations
still storing data in `~/Projects/clonegram` must run `clonegram migrate-xdg`
on the host or mount that legacy directory explicitly.

## Standalone commands

```bash
docker run --rm --user "$(id -u):$(id -g)" \
  -e CLONEGRAM_DIR=/data \
  -e CLONEGRAM_ENV_FILE=/config/env \
  -e CLONEGRAM_BOT_TOKEN_FILE=/config/bot.token \
  -v "${XDG_DATA_HOME:-$HOME/.local/share}/clonegram:/data" \
  -v "$HOME/.tdl:/home/clonegram/.tdl" \
  -v "${XDG_CONFIG_HOME:-$HOME/.config}/clonegram/env:/config/env:ro" \
  -v "${XDG_CONFIG_HOME:-$HOME/.config}/clonegram/bot.token:/config/bot.token:ro" \
  clonegram:local status --json

docker run --rm ... clonegram:local doctor
```

## Healthcheck

Compose uses `python -m clonegram status --json`: it returns 0 only when the worker
is running (pid in `/data/worker.pid`). `restart: on-failure:5` restarts the
container if the worker fails (exit ≠ 0), with at most 5 attempts, but not on
clean completion (exit 0). Unlike systemd (which does not restart on exit 75),
a busy `worker.lock` may consume a few attempts before the container
stops.

## Runtime and temp selection

`./clonegram.sh` **with no arguments** opens the runtime and temp mode selector.
In the TUI (System tab), use the **"Deploy (runtime/temp)"** action (or `Enter`).

```bash
python -m clonegram deploy      # or ./clonegram.sh
```

Interactive prompt:

1. **Runtime**: systemd (host), Docker, Podman, LXC.
2. **Temp**: hybrid, tmpfs (RAM), disk.

It also accepts flags (`--runtime docker --tmp-mode tmpfs -y`).

| `CLONEGRAM_TMP_MODE` | Behavior |
|---|---|
| `auto` (default) | hybrid: RAM if the largest file fits in `CLONEGRAM_TMP_RAM_MAX` (default 1 GiB), `MemAvailable >= max_bytes + 1.5 GiB` and there is space in `/dev/shm` (with a 32 MiB margin); otherwise disk |
| `tmpfs` | always RAM; if it does not fit in `/dev/shm`, the block fails with `exit=126` |
| `disk` | always disk |

In Docker/Podman, mount `/dev/shm` with 512 MB+ for `auto`/`tmpfs`
(`--tmpfs /dev/shm:size=512m`) and adjust `CLONEGRAM_TMP_RAM_MAX` to the
mounted size (e.g.: `480MiB`, leaving the 32 MiB margin). In systemd, the mode goes in the
unit's `Environment`. LXC uses the systemd model inside the container.

## Cautions

- **One tdl session at a time**: stop the host worker before starting the container;
  both cannot use the same `~/.tdl` simultaneously.
- Do not copy `.tdl`, env or token into the image; use a 600 bind mount.
- No systemd in the container; `restart` + healthcheck replace it.
- For LXC, use the current model (systemd + linger) with the data volume.
- Recommended validation: mount a **copy** of state as `/data`, run
  `worker --dry-run`, then a real block in a test topic.

## Validation performed (2026-12-01)

- `clonegram:local` build ok (tdl v0.20.4 with checksum).
- `status --json` with real data: 191/5814, 2.61%, 0 failures.
- `doctor`: ok (expected warnings: systemd/linger/worker/RAM).
- `worker --dry-run` in the container: `sid=31698/1`, 100 simulated msgs, empty state.
- Real block in test topic (scratch 3091): 100/100 messages, `exit=0`,
  `err=0`, 158s; topic deleted and production resumed.
- Post P0/P1 fixes (2026-12-02): new build + e2e 100/100 (`exit=0`, 155s),
  topic deleted and production resumed.

## Podman

Validated with rootless Podman **5.4.2**:
- `podman build` ok; `--userns=keep-id` + `--user 1000:1001`.
- `status`/`doctor` ok; `worker --dry-run` (`tmp=ram`); e2e 100/100, 155s.
- Post P0/P1 fixes (2026-12-02): new build, doctor ok, e2e **100/100**, 167s.
- Use `./clonegram.sh deploy --runtime podman --tmp-mode tmpfs -y`.

## LXC

Validated with a **privileged** Debian trixie container. Rootless does not come up
on this host: the kernel blocks `sysfs`/netns and AppArmor blocks the `700` home for the
mapped root. For production, use privileged LXC or prepare the host (idmap,
ACL on the home and AppArmor).

Creation:

```bash
sudo lxc-create -n clonegram-lxc -t download -- -d debian -r trixie -a amd64
sudo lxc-start -n clonegram-lxc -d
```

In `/var/lib/lxc/clonegram-lxc/config`, mount repo, `tdl`, data, session and config:

```
lxc.mount.entry = /home/guilherme-heats/Projects/clonegram opt/clonegram none bind,ro,create=dir 0 0
lxc.mount.entry = /home/guilherme-heats/.local/bin/tdl usr/local/bin/tdl none bind,ro,create=file 0 0
lxc.mount.entry = /path/to/xdg-data/clonegram data none bind,create=dir 0 0
lxc.mount.entry = /home/guilherme-heats/.tdl home/clonegram/.tdl none bind,create=dir 0 0
lxc.mount.entry = /path/to/xdg-config/clonegram config none bind,ro,create=dir 0 0
```

Docker leaves the `FORWARD` policy in `DROP`. Besides the default `lxc-net` NAT,
allow the bridge:

```bash
sudo iptables -t nat -A POSTROUTING -s 10.0.3.0/24 ! -d 10.0.3.0/24 -j MASQUERADE
sudo iptables -I FORWARD -i lxcbr0 -j ACCEPT
sudo iptables -I FORWARD -o lxcbr0 -m conntrack --ctstate RELATED,ESTABLISHED -j ACCEPT
```

These rules do not persist across reboot; save them with `iptables-persistent`, ufw
rules or a dedicated unit.

Inside the container, install `python3`; `jq`/`curl` are optional. `tdl` comes
via bind mount. Run the worker as uid 1000 to avoid creating root files on the
host:

```bash
sudo lxc-attach -n clonegram-lxc -u 1000 -g 1000 -- env \
  HOME=/home/clonegram CLONEGRAM_DIR=/data CLONEGRAM_ENV_FILE=/config/env \
  CLONEGRAM_BOT_TOKEN_FILE=/config/bot.token PYTHONPATH=/opt/clonegram \
  python3 -m clonegram status --json
```

Validation performed:
- `status --json` ok (1 test part);
- `doctor` ok (expected systemd/linger/worker warnings);
- `worker --dry-run` ok, `tmp=disk`;
- e2e in scratch topic: **100/100**, `exit=0`, `err=0`, 156s;
- topic deleted, data restored and production resumed.

Post P0/P1 fixes (2026-12-02): `status`, `doctor`, `dry-run` and e2e
**100/100** (`exit=0`, `err=0`, 944s) in LXC. The e2e used 100 text-only
messages; stickers/media-only return `MESSAGE_EMPTY` in `tdl` and remain a
limitation of the account, not the runtime.

The validation used standalone CPython 3.13.18 in `/data/python313` because the
base container did not have `python3` and `apt` still had no network; in production,
install `python3` normally.
