# Checklist de merge — refactor/python -> main

Épico: https://github.com/guilhermeheats/tg-clone/issues/15
Milestone: Pre-merge hardening

Não mergear na `main` com P0 aberto. O cutover do systemd é um passo separado,
depois do merge e da aprovação.

## P0 — bloqueadores

- [ ] #1 env file carregado antes dos imports; `TMP_MODE` após o load
- [ ] #2 re-split não reutiliza estado `done` incompatível
- [ ] #3 paridade CLI/TUI (`deep -y`, `start --dry-run`, `restart`, `logs`, `--no-restart`)
- [ ] #4 bootstrap explícito sem `--force`; falha de tópico != 0
- [ ] #5 deploy build-first + rollback

## P1 — alta prioridade

- [ ] #6 repair não apaga extras sem `--force-extras`
- [ ] #7 reset atômico (delete/create/mapping)
- [ ] #8 fotos no sizing/tmpfs
- [ ] #9 status filtra manifesto, expõe `paused`, log no container
- [ ] #10 pause/stop/start robustos
- [ ] #11 timeouts/erros de tdl e JSON
- [ ] #12 install unit-name/systemctl/deps
- [ ] #13 docs alinhadas
- [ ] #14 CI/CD e testes

## Código

- [ ] `git diff main...refactor/python` revisado
- [ ] sem segredos, tokens, `full-raw.json`, `parts2/`, logs ou estado
- [ ] commits pequenos e Conventional Commits
- [ ] sem mudanças não relacionadas
- [ ] versão/licença/README coerentes
- [ ] decidir fallback tmux e `worker --tmp-mode` (paridade restante)

## Testes

- [ ] `python -m pytest -q` verde (118+)
- [ ] `python -m compileall -q tgclone tests scripts`
- [ ] `python -m ruff check tgclone tests`
- [ ] `bash -n tgclone.sh` e shellcheck
- [ ] smoke `python -m tgclone --help`, `start --help`, `deep-verify --help`
- [ ] testes de env file, re-split, bootstrap, deploy, TUI args, status, tdl timeout, repair/reset
- [ ] CI matrix 3.10–3.13 verde
- [ ] Docker build no CI verde

## Runtimes

- [x] Docker: build, status, doctor, dry-run, e2e 100/100 (pós-correções)
- [x] Podman rootless: build, doctor, e2e 100/100 (pós-correções)
- [ ] LXC privilegiado: status/doctor/dry-run/e2e 100/100 (script `lxc-run-all.sh` pronto)
- [ ] `docs/container.md` com evidências atualizadas

## Merge

- [ ] aprovação explícita do usuário
- [ ] merge `refactor/python` -> `main` sem force
- [ ] push da `main`
- [ ] tag/release se aplicável (CI publica GHCR)

## Cutover (pós-merge)

- [ ] instalar/atualizar unit novo (`./tgclone.sh install --force`)
- [ ] parar worker antigo com segurança
- [ ] iniciar worker novo e confirmar `status`
- [ ] `doctor` no host
- [ ] acompanhar primeiro bloco real
- [ ] manter rollback (unit/scripts antigos) por uma janela

## Validação rápida

```bash
cd ~/Projects/tg-clone-refactor
~/Projects/tg-clone/.venv/bin/python -m pytest -q
~/Projects/tg-clone/.venv/bin/python -m ruff check tgclone tests
python3 -m compileall -q tgclone tests scripts
bash -n tgclone.sh
python3 -m tgclone --help
```

E2E Docker/Podman/LXC: pausar produção, usar `~/.tdl` exclusivo, rodar um bloco
em tópico scratch, conferir 100/100, apagar o tópico e retomar.
