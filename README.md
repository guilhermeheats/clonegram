# CloneGram

CloneGram clona um grupo/canal do Telegram (incluindo fóruns com tópicos) para
outro grupo seu, usando [tdl](https://github.com/iyear/tdl) como motor de
transferência e um worker retomável, com verificação e reparo de integridade.

> Use apenas conteúdo seu ou que você tenha autorização para copiar. O uso de
> conta de usuário está sujeito aos limites e termos da API do Telegram.

## O que faz

- Exporta o histórico da origem (mensagens, mídia, tópicos) para JSON.
- Divide em blocos configuráveis por tópico (padrão: 2 GiB, preservando álbuns).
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
  `python -m clonegram worker` manualmente.
- `jq`/`curl` são opcionais (apenas conveniência de diagnóstico).

## Instalação

### Checkout do repositório (wrapper local + systemd)

```bash
./clonegram.sh install     # tdl/python, env/token 600, wrapper local, unit systemd, enable, linger
./clonegram.sh bootstrap   # export, assinaturas, blocos e tópicos (idempotente)
./clonegram.sh start
./clonegram.sh doctor      # pré-flight
```

`install` também cria/atualiza o wrapper `~/.local/bin/clonegram` apontando para
`clonegram.sh`; se `~/.local/bin` não estiver no `PATH`, adicione-o ao shell.
`install --start` já inicia. `install --force` recria env/token.
`bootstrap --force` refaz o export e todos os artefatos.

### Via pipx/pacote Python

O pacote usa Python >=3.10 e não adiciona dependências de runtime; `tdl` continua
externo no `PATH`.

```bash
pipx install .             # a partir do checkout
pipx ensurepath
clonegram --version
clonegram install          # env/token, unit systemd, enable e linger
```

Após publicação no PyPI, `pipx install clonegram`; `uv tool install .` também
funciona. Em instalação de pacote, o comando `clonegram` é o console script do
pipx/pip e `clonegram install` não cria/sobrescreve o wrapper local
`~/.local/bin/clonegram` (o wrapper só é instalado em checkout com
`clonegram.sh`). Os templates das units ficam em `clonegram/templates/` dentro do
pacote; `clonegram.sh` continua disponível no checkout. Deploy Docker/Podman e
`man ./docs/clonegram.1` continuam exigindo o checkout do repositório.

### Configuração manual

1. Faça login no tdl:

   ```bash
   tdl login -T qr
   ```

2. Crie o env fora do repositório:

   ```bash
   mkdir -p ~/.config/clonegram
   cat > ~/.config/clonegram/env <<'EOF'
   CLONEGRAM_SOURCE_ID=1234567890
   CLONEGRAM_DEST_ID=9876543210
   CLONEGRAM_RAW_CHAT_ID=9876543210
   CLONEGRAM_CHAT_ID=-1009876543210
   EOF
   chmod 600 ~/.config/clonegram/env
   ```

   - `SOURCE_ID`: id numérico da origem (sem `-100`).
   - `DEST_ID`: id numérico do destino (sem `-100`).
   - `RAW_CHAT_ID`: id do destino para o tdl (sem `-100`).
   - `CHAT_ID`: id do destino para o Bot API (`-100...`).

3. Token do bot:

   ```bash
   printf '%s' 'TOKEN' > ~/.config/clonegram/bot.token
   chmod 600 ~/.config/clonegram/bot.token
   ```

4. Unit systemd (o `install` faz isto automaticamente):

   ```bash
   ./clonegram.sh install
   loginctl enable-linger "$USER"
   ```

O unit usa `ExecStart=python -u -m clonegram worker`; o env file é carregado
pelo entrypoint Python (`clonegram.__main__`), sem `EnvironmentFile` no systemd.

## Uso

```bash
./clonegram.sh tui              # interface completa
./clonegram.sh                  # sem args: escolhe runtime e modo de temp
./clonegram.sh status           # estado resumido
./clonegram.sh status --json    # monitoramento (exit 1 quando parado)
./clonegram.sh doctor           # deps, bot, disco, systemd e lock
./clonegram.sh start            # inicia o unit systemd
./clonegram.sh start --dry-run  # simula um bloco, sem gravar estado
./clonegram.sh stop             # encerra rápido; interrompe o bloco atual (será refeito)
./clonegram.sh restart          # stop + start
./clonegram.sh service          # unit, ativo, boot e linger
./clonegram.sh service on --now # habilita no boot e inicia
./clonegram.sh service off --now# desabilita e para
./clonegram.sh pause            # pausa assíncrona ao fim do bloco
./clonegram.sh pause --wait     # espera o worker pausar (parada graciosa)
./clonegram.sh resume
./clonegram.sh login            # login tdl (menu: QR padrão, código ou desktop)
./clonegram.sh logs 100         # últimas linhas de forward-run.log
./clonegram.sh logs --errors --last 50
./clonegram.sh logs --grep auth --level warn -f
```

`stop` cancela o `tdl` ativo e não espera o bloco terminar; o bloco
interrompido permanece pendente e é refeito no próximo start. Para aguardar o
fim do bloco atual, use `pause --wait` (até `CLONEGRAM_PART_TIMEOUT` + 5 min)
e depois `stop`.

Ajuda do CLI (em inglês):

```bash
./clonegram.sh --help
./clonegram.sh --version   # ou -v
./clonegram.sh help
./clonegram.sh help bootstrap
./clonegram.sh bootstrap --help
man ./docs/clonegram.1
```

### TUI

A TUI tem seis abas: Dashboard, Worker, System, Settings, Maintenance e Logs.
A interface da TUI (abas, ações, prompts, footers, toasts e help) está em
inglês. `Tab`/`Shift+Tab` ou `1..6` alternam; `q` sai e `?` abre a ajuda
contextual da aba ativa (fechada com `?`, `Esc` ou `q`). `d` alterna a
densidade em qualquer aba principal: `full` mostra diagnóstico completo,
molduras e tail; `essential` remove molduras/diagnósticos secundários e libera
mais linhas úteis em ações, System, Logs e modais. `t` (no Dashboard) alterna o
tema (`dark`/`light`/`mono`); densidade e tema ficam em
`~/.config/clonegram/tui.json` (defaults via `CLONEGRAM_TUI_DENSITY`,
`CLONEGRAM_TUI_THEME` e arquivo via `CLONEGRAM_TUI_FILE`). `l` abre o log.

Nos Logs, `/` busca (case-insensitive), `n`/`N` vão para a próxima/anterior e
`Esc` limpa a busca; `e`/`w` filtram erros/avisos, `f` ativa o follow, `r`
atualiza, `g`/`G` vão ao topo/fim e `PgUp`/`PgDn` rolam páginas. Códigos ANSI
e `\r` são limpos só na exibição (o log original é preservado); sem
`forward-run.log`, usa o `forward-logs/*.log` mais recente. Na gutter, `!`
marca erro e `~` aviso (inclusive no tema `mono`). O mouse seleciona abas e
itens de ação, e a roda rola o log.

O status é cacheado por `mtime_ns`/tamanho/inode do estado e do manifesto, então
a TUI não relê o JSON inteiro a cada atualização. Estado/manifesto inválido
aparece como erro no Dashboard sem derrubar a TUI. Na prévia de bootstrap,
respostas antigas são descartadas; cancelar uma ação que pausa o worker remove a
pausa pendente criada por ela, preservando uma pausa manual pré-existente.

Enquanto um bloco está sendo processado, o Dashboard e `clonegram status`
mostram uma barra com o progresso do **bloco** (estimado por contagem de itens:
`(itens concluídos + % do item atual/100) / total de itens`), com `item x/y`,
ETA e velocidade do item atual, lidos do final de
`forward-logs/<sid>-<part>.log`. `status --json` expõe `version`,
`block_percent` (item atual), `block_overall_percent` (bloco),
`block_items_done`, `block_items_total`, `block_current_item`, `block_eta`,
`block_speed`, `block_bytes` e `block_elapsed`. Sem `count` no manifesto, a barra usa o
percentual do item atual como fallback. O `tdl` reinicia o percentual a cada
mensagem/arquivo, então o percentual bruto é sempre do item em andamento.

### Performance do upload

```bash
./clonegram.sh tune                        # valores efetivos, origem e limites
./clonegram.sh tune --threads 8 --pool 16  # grava no env (merge)
./clonegram.sh tune --threads 8 --restart  # grava e reinicia (aplica após o bloco)
./clonegram.sh tune --reset                # remove as chaves (volta aos defaults)
./clonegram.sh bench --last 30             # MB/s, p10/p90 e ETA por configuração
```

Chaves em `~/.config/clonegram/env`: `CLONEGRAM_TDL_THREADS` (1..16),
`CLONEGRAM_TDL_POOL` (1..64), `CLONEGRAM_TDL_DELAY` (`0`, `200ms`, `1s`, `2m`) e
`CLONEGRAM_TDL_LIMIT` (1..8). O default atual é `16/16/200ms/2`, medido com
`tdl upload` em um grupo descartável; `clonegram bench` compara os blocos por
configuração e projeta o ETA. A TUI expõe a mesma tela em
**Performance (upload)**.

### Temporários, I/O e parada

O worker aceita `CLONEGRAM_TMP_MODE=auto|tmpfs|disk` (default `auto`) e
`CLONEGRAM_TMP_RAM_MAX` (default `1GiB`). No modo `auto`, um bloco usa
`/dev/shm` quando o maior arquivo cabe em `CLONEGRAM_TMP_RAM_MAX`, há pelo menos
`max_bytes + 1,5 GiB` de RAM disponível e espaço suficiente em `/dev/shm`; caso
contrário usa `CLONEGRAM_TMP_DISK` (default `<CLONEGRAM_DIR>/tmp`). Blocos
maiores podem ser direcionados para outro disco, por exemplo:
`CLONEGRAM_TMP_DISK=/mnt/repositorio_secundario/clonegram-tmp`.

No systemd, o unit usa `TimeoutStopSec=120`, `KillMode=mixed`, `CPUWeight=20`,
`IOWeight=10` e `Nice=10`. Ao receber `SIGTERM`, o worker cancela o processo
`tdl` ativo (grupo de processos) em até `CLONEGRAM_STOP_GRACE` segundos
(default 15) e não marca o bloco como `failed`; ele é refeito no próximo start.

### Alertas

O bot já usado nos tópicos também envia alertas para o seu DM. Na primeira vez,
abra o bot no Telegram e envie `/start`.

```bash
clonegram alert setup      # captura o DM (ou --forum para um tópico)
clonegram alert install    # timer systemd a cada 5 min
clonegram alert test       # teste de entrega
clonegram alert status
clonegram alert check --dry-run
```

Regras: worker parado, `tdl` sem autorização, novas falhas (≥5 desde o último
check), ausência de bloco concluído por mais de 4h e pouco espaço em disco
(<10 GiB livres ou <10%). O `install` habilita o timer por padrão; use
`--no-alerts` para pular. Quando o clone termina (`worker-state.json` com
`state=complete` e o stamp do manifesto atual), os alertas de `down` e
`stalled` são suprimidos; falhas com tentativas esgotadas (`failed_exhausted`)
continuam alertando. Se o manifesto mudar depois (ex.: `bootstrap`), o estado
antigo deixa de valer.

Se o `tdl` perder a autorização no meio de um passe, o worker pausa na primeira
falha de auth, não grava `failed` nem incrementa tentativas e grava o marcador
`auth-paused`. Rode `./clonegram.sh login` (pergunta o tipo: QR padrão, código
ou desktop; `--type qr|code|desktop` pula o menu): o wrapper valida com
`tdl chat ls` e retoma o worker automaticamente (validação normalmente ~1 min; timeout 2 min). Se preferir rodar
`tdl login -T qr` direto, envie `/resume` no chat `CLONEGRAM_ALERT_CHAT_ID`; o
timer de alertas valida e retoma (até ~7 min: 5 min do timer + até 2 min de
validação). Pausa manual não é retomada automaticamente.

### Backup

O backup é opt-in (desabilitado até configurar) e nunca inclui segredos
(`bot.token`, `env`, `.env`, chaves/credenciais), logs, `tmp` ou `.git`.

```bash
clonegram backup setup              # destino, ativar?, retenção, full-raw
clonegram backup run [--dry-run]
clonegram backup status
clonegram backup list
clonegram backup verify [nome]
clonegram backup enable|disable          # liga/desliga automático + timer
clonegram backup install|uninstall       # aliases de enable/disable
```

O destino default é `~/Projects/Backups/clonegram-backup`. O backup gera
`clonegram-backup-YYYYMMDD-HHMMSS.tar.gz` + `.sha256` com estado, manifesto,
`parts2/`, metadados e `full-raw.json` (opcional). A retenção default mantém os
14 mais recentes. O timer systemd diário (`clonegram-backup.timer`, 03:00) só é
habilitado quando o backup automático está ligado. `verify` confere `.sha256`,
abre o tar e valida estado/manifesto, a existência de cada parte do manifesto em
`parts2/` e a coerência dos blocos `done` com o manifesto. A criação também
rejeita a origem se essas checagens falharem. Se o timer falhar ao salvar a
configuração, `setup` e a TUI restauram o conjunto completo anterior de
destino/retenção/full-raw (mantendo desabilitado quando a remoção do timer
falha).

Na TUI, **Settings → Backup** permite editar destino, automático, retenção e
`full-raw`, salvar (`s`), executar agora (`r`) e ver o último backup/timer.

### Bootstrap e blocos

```bash
./clonegram.sh bootstrap --dry-run --size 2GiB     # prévia exata, não pausa
./clonegram.sh bootstrap --dry-run --size 2GiB --content-aware
./clonegram.sh bootstrap --split --size 2GiB       # aplica
./clonegram.sh bootstrap --split --size 2GiB --content-aware
./clonegram.sh bootstrap --split --size 512MiB
./clonegram.sh bootstrap --split --size 1.5GiB
./clonegram.sh bootstrap --no-split                # recusado se tópico > 4GiB
./clonegram.sh bootstrap --block-gb 1 --block-mb 500   # legado
```

`--size` aceita `G/GiB` e `M/MiB` (binário). Default **2 GiB**; acima de 2 GiB
exige `-y`, acima de 4 GiB é recusado. Tópicos maiores que o alvo são divididos
em mais blocos; álbuns permanecem inteiros e podem passar do alvo.

`--dry-run` mostra blocos, min/mediana/máx, maiores blocos e quantos `done`
seriam refeitos; não altera manifesto/partes/estado. Sem `--content-aware`,
re-dividir com progresso exige `-y` e reenvia o que já foi enviado. Com
`--content-aware`, blocos `done` antigos são preservados (payloads e estado) e
somente o conteúdo pendente é reempacotado em blocos novos; a prévia mostra
`done_preserved` e `new_blocks`. A TUI usa `--content-aware` por padrão.
A preservação é por ID de mensagem: edições de conteúdo em mensagens já
concluídas não são reenviadas. `--no-split` é recusado quando algum tópico passa
de 4 GiB. Exports (`full-raw.json`/`chats.json`) são gravados em temporário e
substituídos atomicamente só após sucesso; falha preserva os anteriores. Um
bloco `done` só é reutilizado quando `count`/`bytes`/`sha256` são compatíveis
quando presentes (campos legados são aceitos).

Se o worker estiver rodando, o `bootstrap` o pausa ao fim do bloco; ao retomar,
o worker detecta que `parts2-manifest.json` mudou, recarrega o manifesto e
recalcula a fila sem precisar de restart. Se o manifesto mudar durante um bloco,
o bloco atual termina e é gravado antes do reload.

### Manutenção

```bash
./clonegram.sh verify-topic <sid>              # faltando/duplicadas
./clonegram.sh repair-topic <sid> -y           # reenvia faltantes
./clonegram.sh repair-topic <sid> -y --force-extras  # apaga extras também
./clonegram.sh deep-verify <sid> -y            # SHA-256 de 5 arquivos até 200 MB
./clonegram.sh deep-verify <sid> --max-mb 100 --limit 10 --all
./clonegram.sh reset-topic <sid>               # recria o tópico e zera o estado
./clonegram.sh reset-topic <sid> --force --no-restart
./clonegram.sh retry --auth --dry-run          # lista falhas de auth
./clonegram.sh retry --auth -y                 # reseta attempts dessas falhas
./clonegram.sh prune-logs --dry-run            # logs com mais de 3 dias
./clonegram.sh prune-logs --days 3 -y          # remove logs antigos
./clonegram.sh prune-logs --install --days 3   # timer systemd diário (03:30)
./clonegram.sh prune-logs --uninstall
```

`repair-topic` **não apaga extras por padrão**; ele lista os IDs e mantém as
mensagens. Use `--force-extras` apenas quando tiver certeza de que as extras são
do clone e não conversas de usuários.

`retry --auth` pausa o worker no fim do bloco, zera `attempts` somente das
partes cujo último log tem erro de auth e retoma. Falhas genéricas não são
tocadas; use `--dry-run` para conferir a lista antes.

`prune-logs` remove logs de bloco mais antigos que `--days` (default 3) e mantém
sempre o mais recente. `--dry-run` lista sem apagar; `-y` confirma sem prompt.
`--install [--days N]` instala/habilita o timer systemd diário
(`clonegram-prune.timer`, 03:30, `Persistent=true`); `--uninstall` remove.
O `forward-run.log` é rotacionado automaticamente pelo worker (5 MiB, até 3
cópias `.1..3`) para não crescer indefinidamente; `prune-logs` usa lock para
não rodar em duplicidade.

## Funcionamento

- `clonegram/worker.py`: fila, lock, pause, SIGTERM, timeout, híbrido RAM/disco,
  retry, `worker-state.json` (concluído/bloqueado), `--once` e `--dry-run`.
- `clonegram/partition.py`: scan do export, álbuns, tamanho de fotos/documentos,
  blocos e `max_bytes`.
- `clonegram/progress.py`: parser do progresso do bloco/item atual do `tdl`
  nos logs de bloco (`block_overall_percent`, `block_percent`, ETA/velocidade).
- `clonegram/topics.py`: normaliza títulos e cria tópicos com retry 429.
- `clonegram/verify.py` / `pairing.py`: comparação por assinatura.
- `clonegram/repair.py`: reenvia faltantes e, com flag, apaga extras.
- `clonegram/deep.py`: download origem+destino e SHA-256.
- `clonegram/reset.py`: recria tópico e limpa estado do sid.
- `clonegram/tui.py`: interface curses.
- `clonegram/cli.py`: comandos, status e doctor.
- `clonegram/service.py`: systemd, pause/stop/start.
- `clonegram/deploy.py`: systemd/Docker/Podman/LXC.
- `clonegram.sh`: wrapper fino (`python -m clonegram`).

Os scripts Python da versão shell anterior foram removidos; o fluxo atual usa
o pacote. Os templates das units ficam em `clonegram/templates/` (package data).

## Desenvolvimento

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m pytest -q
.venv/bin/python -m ruff check clonegram tests
.venv/bin/python -m compileall -q clonegram tests
```

Opcionalmente, para gerar wheel/sdist localmente: `python -m build` (o pacote
`build` é ferramenta de desenvolvimento, não dependência de runtime).

CI em `.github/workflows/ci.yml`: matriz Python 3.10–3.13, `compileall`,
shellcheck, ruff, pytest com coverage mínimo de 70%, build da imagem Docker
(imagem base `python:3.13-slim`) e job `package` com build de wheel/sdist,
smoke do console script e inspeção dos artefatos.
Release em tag `v*` publica a imagem no GHCR e cria a release. Versionamento,
bump por release/tag e o checklist obrigatório (**a cada release/bump, atualizar
a release**) estão em [docs/release.md](docs/release.md); o histórico fica em
[CHANGELOG.md](CHANGELOG.md).

## Documentação

- [Arquitetura e estado](docs/architecture.md)
- [Troubleshooting](docs/troubleshooting.md)
- [Container (Docker/Podman/LXC)](docs/container.md)
- [Checklist de merge](docs/merge-checklist.md)
- [Release e versionamento](docs/release.md)
- [Changelog](CHANGELOG.md)
- [Manual (man page em inglês)](docs/clonegram.1)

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
