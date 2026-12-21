# Refactor Python — main

Status: **merge e cutover concluídos** na `main`. O retry patch entrou em
`fdd24f0` (`patch/retry`), CI verde; o primeiro retry real fechou com 0 falhas.
Release atual: `v1.0.1`.
Unit em `ExecStart=/usr/bin/python3 -u -m clonegram worker`. A janela de rollback
foi encerrada e os artefatos antigos removidos; recuperação histórica fica no
git/tag `v1.0.0`.

## Portado para o pacote

- `clonegram/`: `config`, `paths`, `state`, `lock`, `parts`, `signatures`, `pairing`.
- `clonegram/telegram/`: `tdl` (forward/export/download/chat ls) e `bot` (getMe,
  getChat, getChatMember, tópicos, delete).
- `clonegram/worker.py`: fila, lock, pause, SIGTERM, timeout, híbrido RAM/disco,
  `--once` e `--dry-run`.
- `clonegram/service.py`: running, pause/resume, start/stop (systemd), stop gracioso.
- `clonegram/verify.py`: export do destino, pairing, relatório e exit codes 0/2/3.
- `clonegram/repair.py`: apaga duplicadas via bot e reenvia faltantes via tdl.
- `clonegram/deep.py`: download origem+destino e SHA-256.
- `clonegram/reset.py`: apaga/recria o tópico e zera o estado do sid.
- `clonegram/partition.py`: scan do export, partição com álbuns, max_bytes e manifesto de tópicos.
- `clonegram/topics.py`: normalização de título e criação de tópicos com retry 429.
- `clonegram/install.py`: env/token 600, validação do bot, unit, enable e linger.
- `clonegram/bootstrap.py`: export, source-topics, assinaturas, blocos, max_bytes,
  manifesto de tópicos e criação no destino.
- `clonegram/tui.py`: TUI curses sobre o status/CLI do pacote.
- `clonegram.sh`: wrapper fino (`python -m clonegram`) e template do unit com
  `ExecStart=python -u -m clonegram worker`.
- `clonegram/cli.py`: `status [--json]`, `doctor`, `worker`, `start`, `stop`,
  `pause`, `resume`, `verify-topic`, `repair-topic`, `deep-verify`,
  `reset-topic`, `install`, `bootstrap`, `tui`.

## Pós-merge

- Cutover concluído para `python -m clonegram worker`; rollback testado e
  removido após o retry fechar com 0 falhas.
- Scripts Python antigos removidos do repo; recuperação histórica pelo git/tag
  `v1.0.0`.
- `start`/`stop` do pacote já gerenciam o unit novo.
- Tag/release `v1.0.0` publicada; CI publica imagem no GHCR.

## Container (validado)

- `Dockerfile` multi-stage (tdl v0.20.4 com checksum), `docker-compose.yml`,
  `.dockerignore` e `docs/container.md`.
- Partes resolvidas a partir de `CLONEGRAM_DIR` (`paths.part_path`), permitindo
  montar o estado em `/data` sem depender dos caminhos absolutos do manifesto.
- Validação: build ok; `status`/`doctor` ok; `worker --dry-run` ok (estado vazio);
  bloco real em tópico de teste **100/100**, `exit=0`, 158s; scratch apagado e
  produção retomada.

## Runtime e modo de temp

- `CLONEGRAM_TMP_MODE=auto|tmpfs|disk`:
  - `auto`: híbrido (RAM quando o maior arquivo cabe em `CLONEGRAM_TMP_RAM_MAX`
    (default 1 GiB), `MemAvailable >= max_bytes + 1,5 GiB` e há espaço em
    `/dev/shm`);
  - `tmpfs`: sempre RAM; bloco falha com `exit=126` se não couber;
  - `disk`: sempre disco.
- `clonegram deploy` pergunta runtime (systemd/Docker/Podman/LXC) e modo de temp;
  Docker/Podman executam build+run; LXC exibe o guia; `--dry-run` mostra os comandos.
- `./clonegram.sh` **sem argumentos** abre o seletor de runtime/temp; a TUI tem
  "Escolher runtime / deploy" e "Bootstrap / blocos".
- Bootstrap configurável: `--split --block-gb N --block-mb N` ou `--no-split`
  (um bloco por tópico); interativo quando sem flags.
- Docker validado nos três modos (`auto`→disco com RAM baixa, `tmpfs`→RAM,
  `disk`→disco) e e2e `tmpfs` **100/100** (`tmp=ram`, 147s).
- Podman **5.4.2 rootless** validado: build, status, doctor, dry-run e e2e
  **100/100** (`tmp=ram`, 155s) com `--userns=keep-id`.
- LXC privilegiado validado (Debian trixie): `status`, `doctor`, `dry-run` e
  e2e **100/100** (`tmp=disk`, 156s). O Docker deixa `FORWARD` em `DROP`;
  além do NAT do `lxc-net`, são necessárias regras de forward para `lxcbr0`
  (documentadas em `docs/container.md`). O rootless continua bloqueado neste
  host por AppArmor/sysfs/netns.

## Testes

```bash
cd ~/Projects/clonegram-refactor
~/Projects/clonegram/.venv/bin/python -m pytest -q
```

118 testes: worker (done/timeout/dry-run/lock/tmp-modes, falha/timeout do tdl,
env file, estado obsoleto, missing thread), verify/report, repair payload e
extras, reset atômico, service (PAUSED/PID, stop/kill, start active), state,
lock, paths, parts, signatures, pairing, config, CLI (status, pause, logs,
deep -y, start --dry-run, restart), partition (scan/álbuns/fotos/max_bytes),
topics (falha), choose_tmp, deploy (build-first/rollback), install e TUI args.
TUI/doctor: render em tmux e doctor do pacote validados manualmente.
Plano: `docs/merge-checklist.md`; issues: milestone "Pre-merge hardening".

Validação isolada (2026-11-30):
- produção pausada em 169/5814 (2,31%);
- status do pacote sobre a cópia: `done_parts=169`, `percent=2.31`, 0 falhas;
- `worker --dry-run` na cópia: simulou `sid=43812 part=2`, sem gravar estado;
- bloco real em tópico de teste (scratch 2772): `sid=31698 part=1`, 100 msgs,
  worker do pacote `exit=0`, `err=0`, 160s; tópico com **100/100** mensagens;
  tópico apagado e produção retomada;
- produção retomada em 170/5814.

## Critérios para merge

- [ ] paridade total de comandos e exit codes
  (resta decidir fallback tmux e `worker --tmp-mode`)
- [x] `status --json` com os mesmos campos + `paused`
- [x] worker real processando bloco em tópico de teste
- [x] 118 testes passando
- [x] install/bootstrap portados
- [x] TUI portada (render validado)
- [x] wrapper e template do unit apontando para o pacote
- [x] dry-run na cópia do estado, sem gravar
- [x] bloco real em tópico de teste (100/100)
- [x] container Docker validado (build, status, doctor, dry-run e e2e)
- [x] modos de temp no Docker (`auto`, `tmpfs`, `disk`)
- [x] Podman instalado e validado (rootless, e2e 100/100)
- [x] LXC privilegiado validado (status/doctor/dry-run/e2e 100/100)
- [x] CI/CD: matriz 3.10–3.13, ruff, coverage, Docker build, release GHCR
- [ ] aprovação para merge

## Segurança

- Não rodar o worker desta branch contra o estado real enquanto o systemd
  estiver ativo (o lock impede, mas evite).
- Não fazer merge sem validação e aprovação.

## Histórico

- `0270cdd` pacote + worker + status/doctor.
- `f9cb282` verify/repair/deep/service.
- `2c3e3ee` merge da main (inclui fix do peer de destino no repair).
