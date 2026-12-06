# tgclone

Ferramenta para clonar um grupo/canal do Telegram (incluindo fóruns com tópicos)
para outro grupo seu, usando [tdl](https://github.com/iyear/tdl) como motor de
transferência e um worker retomável, com verificação e reparo de integridade.

> Use apenas conteúdo seu ou que você tenha autorização para copiar. O uso de
> conta de usuário está sujeito aos limites e termos da API do Telegram.

## O que faz

- Exporta o histórico da origem (mensagens, mídia, tópicos) para JSON.
- Divide em blocos configuráveis (padrão: 100 mensagens / 1 GiB), preservando álbuns.
- Copia em modo `clone` (sem cabeçalho de encaminhamento).
- Cria os tópicos no destino via Bot API e roteia cada bloco para o tópico certo.
- Usa disco ou tmpfs (`/dev/shm`) por bloco, conforme o tamanho e a RAM disponível.
- Verifica integridade por texto + nome + tamanho do documento.
- Repara faltantes e, com `--force-extras`, remove duplicadas.
- `deep-verify` opcional: baixa origem e destino e compara SHA-256.
- Worker retomável, com pausa, lock, timeout, systemd e auto-start no boot.
- TUI com status ao vivo e menu de ações.
- Deploy em systemd, Docker, Podman e LXC.

## Requisitos

- Linux (testado em Debian 13), Python 3.10+.
- [`tdl`](https://github.com/iyear/tdl) no `PATH` (`~/.local/bin/tdl`).
- Conta do Telegram (sessão do `tdl` via QR/código).
- Um bot do Telegram com permissão de **Gerenciar tópicos** e **Apagar mensagens**
  no grupo de destino.
- systemd de usuário para o modo serviço; sem systemd, rode
  `python -m tgclone worker` manualmente.
- `jq`/`curl` são opcionais (apenas conveniência de diagnóstico).

## Instalação

```bash
./tgclone.sh install     # tdl/python, env/token 600, unit systemd, enable, linger
./tgclone.sh bootstrap   # export, assinaturas, blocos e tópicos (idempotente)
./tgclone.sh start
./tgclone.sh doctor      # pré-flight
```

`install --start` já inicia. `install --force` recria env/token.
`bootstrap --force` refaz o export e todos os artefatos.

### Configuração manual

1. Faça login no tdl:

   ```bash
   tdl login -T qr
   ```

2. Crie o env fora do repositório:

   ```bash
   mkdir -p ~/.config/tgclone
   cat > ~/.config/tgclone/env <<'EOF'
   TGCLONE_SOURCE_ID=1234567890
   TGCLONE_DEST_ID=9876543210
   TGCLONE_RAW_CHAT_ID=9876543210
   TGCLONE_CHAT_ID=-1009876543210
   EOF
   chmod 600 ~/.config/tgclone/env
   ```

   - `SOURCE_ID`: id numérico da origem (sem `-100`).
   - `DEST_ID`: id numérico do destino (sem `-100`).
   - `RAW_CHAT_ID`: id do destino para o tdl (sem `-100`).
   - `CHAT_ID`: id do destino para o Bot API (`-100...`).

3. Token do bot:

   ```bash
   printf '%s' 'TOKEN' > ~/.config/tgclone/bot.token
   chmod 600 ~/.config/tgclone/bot.token
   ```

4. Unit systemd (o `install` faz isto automaticamente):

   ```bash
   ./tgclone.sh install
   loginctl enable-linger "$USER"
   ```

O unit usa `EnvironmentFile=-~/.config/tgclone/env` e
`ExecStart=python -u -m tgclone worker`.

## Uso

```bash
./tgclone.sh tui              # interface completa
./tgclone.sh                  # sem args: escolhe runtime e modo de temp
./tgclone.sh status           # estado resumido
./tgclone.sh status --json    # monitoramento (exit 1 quando parado)
./tgclone.sh doctor           # deps, bot, disco, systemd e lock
./tgclone.sh start            # inicia o unit systemd
./tgclone.sh start --dry-run  # simula um bloco, sem gravar estado
./tgclone.sh stop             # gracioso: termina o bloco atual
./tgclone.sh restart          # stop + start
./tgclone.sh service          # unit, ativo, boot e linger
./tgclone.sh service on --now # habilita no boot e inicia
./tgclone.sh service off --now# desabilita e para
./tgclone.sh pause            # pausa assíncrona ao fim do bloco
./tgclone.sh pause --wait     # espera o worker pausar
./tgclone.sh resume
./tgclone.sh logs 100         # últimas linhas de forward-run.log
./tgclone.sh logs -f          # acompanha
```

### Performance do upload

```bash
./tgclone.sh tune                        # valores efetivos, origem e limites
./tgclone.sh tune --threads 8 --pool 16  # grava no env (merge)
./tgclone.sh tune --threads 8 --restart  # grava e reinicia (aplica após o bloco)
./tgclone.sh tune --reset                # remove as chaves (volta aos defaults)
./tgclone.sh bench --last 30             # MB/s, p10/p90 e ETA por configuração
```

Chaves em `~/.config/tgclone/env`: `TGCLONE_TDL_THREADS` (1..16),
`TGCLONE_TDL_POOL` (1..64), `TGCLONE_TDL_DELAY` (`0`, `200ms`, `1s`, `2m`) e
`TGCLONE_TDL_LIMIT` (1..8). O default atual é `16/16/200ms/2`, medido com
`tdl upload` em um grupo descartável; `tgclone bench` compara os blocos por
configuração e projeta o ETA. A TUI expõe a mesma tela em
**Performance (upload)**.

### Bootstrap e blocos

```bash
./tgclone.sh bootstrap --dry-run --size 2GiB     # prévia exata, não pausa
./tgclone.sh bootstrap --split --size 2GiB       # aplica
./tgclone.sh bootstrap --split --size 512MiB
./tgclone.sh bootstrap --split --size 1.5GiB
./tgclone.sh bootstrap --no-split                # recusado se tópico > 4GiB
./tgclone.sh bootstrap --block-gb 1 --block-mb 500   # legado
```

`--size` aceita `G/GiB` e `M/MiB` (binário). Default **2 GiB**; acima de 2 GiB
exige `-y`, acima de 4 GiB é recusado. Tópicos maiores que o alvo são divididos
em mais blocos; álbuns permanecem inteiros e podem passar do alvo.

`--dry-run` mostra blocos, min/mediana/máx, maiores blocos e quantos `done`
seriam refeitos; não altera manifesto/partes/estado. Re-dividir com progresso
exige `-y` e reenvia o que já foi enviado. `--no-split` é recusado quando algum
tópico passa de 4 GiB.

### Manutenção

```bash
./tgclone.sh verify-topic <sid>              # faltando/duplicadas
./tgclone.sh repair-topic <sid> -y           # reenvia faltantes
./tgclone.sh repair-topic <sid> -y --force-extras  # apaga extras também
./tgclone.sh deep-verify <sid> -y            # SHA-256 de 5 arquivos até 200 MB
./tgclone.sh deep-verify <sid> --max-mb 100 --limit 10 --all
./tgclone.sh reset-topic <sid>               # recria o tópico e zera o estado
./tgclone.sh reset-topic <sid> --force --no-restart
```

`repair-topic` **não apaga extras por padrão**; ele lista os IDs e mantém as
mensagens. Use `--force-extras` apenas quando tiver certeza de que as extras são
do clone e não conversas de usuários.

## Funcionamento

- `tgclone/worker.py`: fila, lock, pause, SIGTERM, timeout, híbrido RAM/disco,
  retry, `--once` e `--dry-run`.
- `tgclone/partition.py`: scan do export, álbuns, tamanho de fotos/documentos,
  blocos e `max_bytes`.
- `tgclone/topics.py`: normaliza títulos e cria tópicos com retry 429.
- `tgclone/verify.py` / `pairing.py`: comparação por assinatura.
- `tgclone/repair.py`: reenvia faltantes e, com flag, apaga extras.
- `tgclone/deep.py`: download origem+destino e SHA-256.
- `tgclone/reset.py`: recria tópico e limpa estado do sid.
- `tgclone/tui.py`: interface curses.
- `tgclone/cli.py`: comandos, status e doctor.
- `tgclone/service.py`: systemd, pause/stop/start.
- `tgclone/deploy.py`: systemd/Docker/Podman/LXC.
- `tgclone.sh`: wrapper fino (`python -m tgclone`).

Os scripts Python da versão shell anterior foram removidos; o fluxo atual usa
o pacote. O template do unit fica em `scripts/tgclone.service`.

## Desenvolvimento

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m pytest -q
.venv/bin/python -m ruff check tgclone tests
.venv/bin/python -m compileall -q tgclone tests scripts
```

CI em `.github/workflows/ci.yml`: matriz Python 3.10–3.13, `compileall`,
shellcheck, ruff, pytest com coverage e build da imagem Docker.
Release em tag `v*` publica a imagem no GHCR e cria a release.

## Documentação

- [Arquitetura e estado](docs/architecture.md)
- [Troubleshooting](docs/troubleshooting.md)
- [Container (Docker/Podman/LXC)](docs/container.md)
- [Checklist de merge](docs/merge-checklist.md)

## Limitações

- O tópico **General** (sid 1) não é clonado; mensagens sem tópico são ignoradas.
- Enquetes, invoices e localizações não são copiados.
- Views, reações, comentários e forwards não são copiados.
- Mensagens reenviadas no reparo vão para o fim do tópico.
- `deep-verify` valida bytes, mas custa 2x o tamanho do arquivo em tráfego.
- Um bloco interrompido pode duplicar até o tamanho do bloco; use verify/repair.
- Fotos usam o maior tamanho conhecido para dimensionar o bloco, mas a
  verificação ignora tamanho (Telegram recomprime).
- A conta pode sofrer limitação/flood wait em volumes grandes.

## Licença

MIT — veja [LICENSE](LICENSE).

O [`tdl`](https://github.com/iyear/tdl) é um programa separado, distribuído sob
AGPL-3.0, e **não** é incluído neste repositório. Se você distribuir uma imagem
ou pacote que inclua o tdl, cumpra a licença dele separadamente.
