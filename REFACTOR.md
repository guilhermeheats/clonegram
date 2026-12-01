# Refactor Python — branch `refactor/python`

Status: **em andamento**. `main` intacta; sem merge.

## Portado para o pacote

- `tgclone/`: `config`, `paths`, `state`, `lock`, `parts`, `signatures`, `pairing`.
- `tgclone/telegram/tdl.py`: wrapper do `tdl` (forward/run) com timeout.
- `tgclone/telegram/bot.py`: Bot API (getMe/getChat/getChatMember, tópicos, delete).
- `tgclone/worker.py`: fila, lock, pause, SIGTERM, timeout, híbrido RAM/disco,
  `--once` e `--dry-run`.
- `tgclone/cli.py`: `status [--json]`, `doctor`, `worker`, `pause`, `resume`.

## Ainda no shell (não portado)

- `start`/`stop`/`restart` (systemd/tmux), `install`, `bootstrap`.
- `verify-topic`, `repair-topic`, `deep-verify`, `reset-topic`.
- TUI.
- Troca do `ExecStart`/wrapper `tgclone.sh`.

## Como testar

```bash
cd ~/Projects/tg-clone-refactor
python3 -m tgclone status --json
python3 -m tgclone doctor
python3 -m tgclone worker --dry-run    # requer worker parado
~/Projects/tg-clone/.venv/bin/python -m pytest -q
```

## Critérios para merge (não atendidos ainda)

- [ ] paridade de comandos e exit codes
- [x] `status --json` com os mesmos campos
- [ ] worker real processando bloco sem duplicar
- [x] 30 testes passando
- [ ] stop gracioso/systemd validados no pacote
- [ ] `tgclone.sh` como wrapper e unit apontando para `python -m tgclone worker`

## Segurança

- Não rodar o worker desta branch contra o estado real enquanto o systemd
  estiver ativo (o lock impede, mas evite).
- Não fazer merge sem validação e aprovação.
