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
- `tgclone/cli.py`: `status [--json]`, `doctor`, `worker`, `start`, `stop`,
  `pause`, `resume`, `verify-topic`, `repair-topic`, `deep-verify`,
  `reset-topic`, `install`, `bootstrap`.

## Ainda não portado

- TUI.
- Troca do `ExecStart` para `python -m tgclone worker` e wrapper `tgclone.sh`.
- Validação com cópia do estado (dry-run + bloco em tópico de teste).
- O `start`/`stop` do pacote gerencia o unit atual (que ainda roda o worker
  antigo `scripts/forward_blocks.py`).

## Testes

```bash
cd ~/Projects/tg-clone-refactor
~/Projects/tg-clone/.venv/bin/python -m pytest -q
```

50 testes: worker (done/timeout/dry-run/lock), verify/report, repair payload,
deep select, reset, service pause, state, lock, parts, signatures, pairing,
config, CLI status, partition (scan/álbuns/max_bytes) e topics.

## Critérios para merge (não atendidos ainda)

- [ ] paridade total de comandos e exit codes
- [x] `status --json` com os mesmos campos
- [ ] worker real processando bloco sem duplicar
- [x] 50 testes passando
- [x] install/bootstrap portados
- [ ] TUI portada
- [ ] `ExecStart`/wrapper apontando para o pacote
- [ ] validação com cópia do estado + `--dry-run` + um bloco real

## Segurança

- Não rodar o worker desta branch contra o estado real enquanto o systemd
  estiver ativo (o lock impede, mas evite).
- Não fazer merge sem validação e aprovação.

## Histórico

- `0270cdd` pacote + worker + status/doctor.
- `f9cb282` verify/repair/deep/service.
- `2c3e3ee` merge da main (inclui fix do peer de destino no repair).
