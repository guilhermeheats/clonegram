# Checklist de merge — refactor/python -> main

Épico: https://github.com/guilhermeheats/tg-clone/issues/15
Milestone: Pre-merge hardening

**Status:** merge concluído em 2026-12-02 no commit `2a8955f`; CI da `main`
verde no run `46995882488`. Cutover do systemd concluído em 2026-12-02:
`ExecStart=/usr/bin/python3 -u -m tgclone worker`, primeiro bloco novo
(`sid=2447/1`) com `exit=0`/`errors=0`; retry validado com 0 falhas e janela de
rollback encerrada.

## P0 — bloqueadores

- [x] #1 env file carregado antes dos imports; `TMP_MODE` após o load
- [x] #2 re-split não reutiliza estado `done` incompatível
- [x] #3 paridade CLI/TUI (`deep -y`, `start --dry-run`, `restart`, `logs`, `--no-restart`)
- [x] #4 bootstrap explícito sem `--force`; falha de tópico != 0
- [x] #5 deploy build-first + rollback

## P1 — alta prioridade

- [x] #6 repair não apaga extras sem `--force-extras`
- [x] #7 reset atômico (delete/create/mapping)
- [x] #8 fotos no sizing/tmpfs
- [x] #9 status filtra manifesto, expõe `paused`, log no container
- [x] #10 pause/stop/start robustos
- [x] #11 timeouts/erros de tdl e JSON
- [x] #12 install unit-name/systemctl/deps
- [x] #13 docs alinhadas
- [x] #14 CI/CD e testes

## Código

- [x] `git diff main...refactor/python` revisado
- [x] sem segredos, tokens, `full-raw.json`, `parts2/`, logs ou estado
- [x] commits pequenos e Conventional Commits
- [x] sem mudanças não relacionadas
- [x] versão/licença/README coerentes
- [ ] fallback tmux e `worker --tmp-mode` (paridade restante; não bloqueante)

## Testes

- [x] `python -m pytest -q` verde (118+)
- [x] `python -m compileall -q tgclone tests scripts`
- [x] `python -m ruff check tgclone tests`
- [x] `bash -n tgclone.sh` e shellcheck
- [x] smoke `python -m tgclone --help`, `start --help`, `deep-verify --help`
- [x] testes de env file, re-split, bootstrap, deploy, TUI args, status, tdl timeout, repair/reset
- [x] CI matrix 3.10–3.13 verde
- [x] Docker build no CI verde

## Runtimes

- [x] Docker: build, status, doctor, dry-run, e2e 100/100 (pós-correções)
- [x] Podman rootless: build, doctor, e2e 100/100 (pós-correções)
- [x] LXC privilegiado: status/doctor/dry-run/e2e 100/100 (pós-correções, text-only)
- [x] `docs/container.md` com evidências atualizadas

## Merge

- [x] aprovação explícita do usuário
- [x] merge `refactor/python` -> `main` sem force (`2a8955f`)
- [x] push da `main`
- [x] tag/release `v1.0.0` (CI publica GHCR)

## Cutover (pós-merge)

- [x] instalar/atualizar unit novo (`./tgclone.sh install`)
- [x] parar worker antigo com segurança
- [x] iniciar worker novo e confirmar `status`
- [x] `doctor` no host
- [x] acompanhar primeiro bloco real (`sid=2447/1`, exit=0, errors=0)
- [x] rollback testado, mantido por uma janela e removido após retry com 0 falhas
- [x] remover os scripts Python legados do repo (mantido apenas `scripts/tgclone.service`)

## Validação rápida

```bash
cd ~/Projects/tg-clone
~/Projects/tg-clone/.venv/bin/python -m pytest -q
~/Projects/tg-clone/.venv/bin/python -m ruff check tgclone tests
python3 -m compileall -q tgclone tests scripts
bash -n tgclone.sh
python3 -m tgclone --help
```

E2E Docker/Podman/LXC: pausar produção, usar `~/.tdl` exclusivo, rodar um bloco
em tópico scratch, conferir 100/100, apagar o tópico e retomar.
