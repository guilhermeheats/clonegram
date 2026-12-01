# Refactor Python — branch `refactor/python`

Status: **em andamento**. `main` intacta; sem merge para a principal.

## Portado para o pacote

- `tgclone/`: `config`, `paths`, `state`, `lock`, `parts`, `signatures`, `pairing`.
- `tgclone/telegram/`: `tdl` (forward/export/download/chat ls) e `bot` (getMe,
  getChat, getChatMember, tópicos, delete).
- `tgclone/worker.py`: fila, lock, pause, SIGTERM, timeout, híbrido RAM/disco,
  `--once` e `--dry-run`.
- `tgclone/service.py`: running, pause/resume, start/stop (systemd), stop gracioso.
- `tgclone/verify.py`: export do destino, pairing, relatório e exit codes 0/2/3.
- `tgclone/repair.py`: apaga duplicadas via bot e reenvia faltantes via tdl.
- `tgclone/deep.py`: download origem+destino e SHA-256.
- `tgclone/reset.py`: apaga/recria o tópico e zera o estado do sid.
- `tgclone/partition.py`: scan do export, partição com álbuns, max_bytes e manifesto de tópicos.
- `tgclone/topics.py`: normalização de título e criação de tópicos com retry 429.
- `tgclone/install.py`: env/token 600, validação do bot, unit, enable e linger.
- `tgclone/bootstrap.py`: export, source-topics, assinaturas, blocos, max_bytes,
  manifesto de tópicos e criação no destino.
- `tgclone/tui.py`: TUI curses sobre o status/CLI do pacote.
- `tgclone.sh`: wrapper fino (`python -m tgclone`) e template do unit com
  `ExecStart=python -u -m tgclone worker`.
- `tgclone/cli.py`: `status [--json]`, `doctor`, `worker`, `start`, `stop`,
  `pause`, `resume`, `verify-topic`, `repair-topic`, `deep-verify`,
  `reset-topic`, `install`, `bootstrap`, `tui`.

## Ainda não portado

- Merge para a `main` (aguardando aprovação).
- Cutover do unit instalado para `python -m tgclone worker`.
- Remoção dos scripts antigos após o fallback.
- O `start`/`stop` do pacote gerencia o unit atual (que ainda roda o worker
  antigo `scripts/forward_blocks.py`).

## Container (validado)

- `Dockerfile` multi-stage (tdl v0.20.4 com checksum), `docker-compose.yml`,
  `.dockerignore` e `docs/container.md`.
- Partes resolvidas a partir de `TGCLONE_DIR` (`paths.part_path`), permitindo
  montar o estado em `/data` sem depender dos caminhos absolutos do manifesto.
- Validação: build ok; `status`/`doctor` ok; `worker --dry-run` ok (estado vazio);
  bloco real em tópico de teste **100/100**, `exit=0`, 158s; scratch apagado e
  produção retomada.

## Runtime e modo de temp

- `TGCLONE_TMP_MODE=auto|tmpfs|disk`:
  - `auto`: híbrido (RAM quando o maior arquivo ≤100 MiB, RAM ≥1,5 GiB e espaço);
  - `tmpfs`: sempre RAM; bloco falha com `exit=126` se não couber;
  - `disk`: sempre disco.
- `tgclone deploy` pergunta runtime (systemd/Docker/Podman/LXC) e modo de temp;
  Docker/Podman executam build+run; LXC exibe o guia; `--dry-run` mostra os comandos.
- `./tgclone.sh` **sem argumentos** abre o seletor de runtime/temp; a TUI tem
  "Escolher runtime / deploy" e "Bootstrap / blocos".
- Bootstrap configurável: `--split --block-gb N --block-mb N` ou `--no-split`
  (um bloco por tópico); interativo quando sem flags.
- Docker validado nos três modos (`auto`→disco com RAM baixa, `tmpfs`→RAM,
  `disk`→disco) e e2e `tmpfs` **100/100** (`tmp=ram`, 147s).
- Podman **5.4.2 rootless** validado: build, status, doctor, dry-run e e2e
  **100/100** (`tmp=ram`, 155s) com `--userns=keep-id`.
- LXC: container rootless criado (Debian trixie) com idmap; `lxc-start`
  bloqueado por AppArmor/permissão do home (`/home` 700) para o root mapeado.
  Validação completa exige root/ACL; `deploy --runtime lxc` exibe o guia.

## Testes

```bash
cd ~/Projects/tg-clone-refactor
~/Projects/tg-clone/.venv/bin/python -m pytest -q
```

61 testes: worker (done/timeout/dry-run/lock/tmp-modes), verify/report, repair
payload, deep select, reset, service pause, state, lock, paths, parts,
signatures, pairing, config, CLI status, partition (scan/álbuns/max_bytes),
topics, choose_tmp e deploy.
TUI/doctor: render em tmux e doctor do pacote validados manualmente.

Validação isolada (2026-11-30):
- produção pausada em 169/5814 (2,31%);
- status do pacote sobre a cópia: `done_parts=169`, `percent=2.31`, 0 falhas;
- `worker --dry-run` na cópia: simulou `sid=43812 part=2`, sem gravar estado;
- bloco real em tópico de teste (scratch 2772): `sid=31698 part=1`, 100 msgs,
  worker do pacote `exit=0`, `err=0`, 160s; tópico com **100/100** mensagens;
  tópico apagado e produção retomada;
- produção retomada em 170/5814.

## Critérios para merge (não atendidos ainda)

- [ ] paridade total de comandos e exit codes
- [x] `status --json` com os mesmos campos (paridade na cópia)
- [ ] worker real processando bloco em tópico de teste
- [x] 50 testes passando
- [x] install/bootstrap portados
- [x] TUI portada (render validado)
- [x] wrapper e template do unit apontando para o pacote
- [x] dry-run na cópia do estado, sem gravar
- [x] bloco real em tópico de teste (100/100)
- [x] container Docker validado (build, status, doctor, dry-run e e2e)
- [x] modos de temp no Docker (`auto`, `tmpfs`, `disk`)
- [ ] Podman instalado e validado
- [ ] LXC instalado e validado
- [ ] aprovação para merge

## Segurança

- Não rodar o worker desta branch contra o estado real enquanto o systemd
  estiver ativo (o lock impede, mas evite).
- Não fazer merge sem validação e aprovação.

## Histórico

- `0270cdd` pacote + worker + status/doctor.
- `f9cb282` verify/repair/deep/service.
- `2c3e3ee` merge da main (inclui fix do peer de destino no repair).
