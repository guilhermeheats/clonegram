# Arquitetura

## Visão geral

```
                    ┌──────────────────────────────┐
                    │  tdl (MTProto, conta usuário)│
                    └───────────┬──────────────────┘
                                │ export / forward / download
┌───────────────────────────────▼───────────────────────────────┐
│ worker (clonegram/worker.py)                                    │
│ lock → fila → tdl forward → estado atômico                    │
└───────────────┬───────────────────────────────┬───────────────┘
                │                               │
     forward-state.json                 Bot API (tópicos/delete)
                │                               │
     parts2-manifest.json               dest-topics.json
                │
     signatures.json / full-raw.json
```

## Componentes

| Arquivo | Papel |
|---|---|
| `clonegram.sh` | wrapper fino: `python -m clonegram` |
| `clonegram/cli.py` | comandos, status, doctor, parser |
| `clonegram/worker.py` | fila, lock, pause, SIGTERM, timeout, tmpfs/disco, retry |
| `clonegram/partition.py` | scan do export, álbuns, fotos/documentos, blocos, `max_bytes` |
| `clonegram/topics.py` | normalização e criação de tópicos com retry 429 |
| `clonegram/signatures.py` | assinatura (texto, nome, tamanho) para verificação |
| `clonegram/pairing.py` | pareia origem/destino; faltantes/extras |
| `clonegram/verify.py` | export do destino e relatório de integridade |
| `clonegram/repair.py` | reenvia faltantes; extras só com `--force-extras` |
| `clonegram/deep.py` | download origem+destino e SHA-256 |
| `clonegram/reset.py` | apaga/recria tópico e limpa estado do sid |
| `clonegram/deploy.py` | systemd/Docker/Podman/LXC |
| `clonegram/install.py` | env/token 600, unit, enable, linger |
| `clonegram/service.py` | systemd, pause/stop/start |
| `clonegram/progress.py` | parser do progresso do bloco/item atual do `tdl` (logs de bloco) |
| `clonegram/logview.py` | leitura/filtro/limpeza ANSI de logs e follow incremental |
| `clonegram/systemd_units.py` | render/write/enable/remove de units de timer (alert/backup/prune) |
| `clonegram/tui.py` | interface curses |
| `clonegram/templates/` | templates de units systemd (package data) |

Os scripts Python da versão shell foram removidos; o fluxo novo usa o pacote.
Os templates de `clonegram.service`, `alert`, `backup` e `prune` ficam em
`clonegram/templates/` e são lidos via `importlib.resources` (funcionam no
checkout e no wheel).

## Fluxo de preparação (bootstrap)

1. `tdl chat export --all --raw` → `full-raw.json` (ou reaproveita existente).
2. `tdl chat ls -o json` → `chats.json` → `source-topics.json`.
3. `signatures.build` → `signatures.json` (streaming do raw).
4. `partition.scan` + `partition.build_parts`/`write_built_parts` →
   `parts2/` + `parts2-manifest.json` (cada bloco já recebe `max_bytes`).
5. `partition.topics_manifest` → `topics-manifest.json`.
6. `topics.create` → `dest-topics.json` (thread_id por tópico).
7. `worker` inicia.

Os exports gravam em arquivo temporário no mesmo diretório (modo preservado ou
`0600` para novo) e só substituem `full-raw.json`/`chats.json` após
sucesso/validação (`full-raw` é validado em streaming); falha mantém o arquivo
anterior.

`signatures.build` também lê o raw em streaming; quando assinaturas e manifesto
precisam ser gerados juntos, `bootstrap` faz um único `scan` streaming que
produz ambos.

Com `--split`, o manifesto é reconstruído a partir do `full-raw.json` existente
e o estado `done` dos sids cujos blocos mudaram é invalidado. `--force` refaz
também o export.

## Estado

`forward-state.json` — mapa `"<sid>:<part>"`:

```json
{
  "16347:001.json": {
    "status": "done",
    "exit": 0,
    "errors": 0,
    "timeout": false,
    "attempts": 1,
    "sid": 16347,
    "part": 1,
    "thread_id": 669,
    "count": 6,
    "bytes": 594303843,
    "tmp": "ram",
    "seconds": 593.4,
    "ts": 1796058799,
    "sha256": "..."
  }
}
```

- `status`: `done` ou `failed`.
- `attempts`: tentativas; falhas são reprocessadas até `CLONEGRAM_MAX_ATTEMPTS`.
- `tmp`: `ram` (`/dev/shm`) ou `disk`.
- `tune`: `threads/pool/delay/limit` usados no bloco (`16/16/200ms/2`); blocos
  anteriores a essa telemetria aparecem como `legacy` no `clonegram bench`.
- `worker-state.json`: escrito quando a fila fica vazia, com o stamp
  (`mtime_ns`/tamanho/inode) do manifesto usado — `{"state":"complete"}` quando
  todos os blocos estão concluídos, ou `{"state":"failed_exhausted", ...}`
  quando restam apenas falhas com tentativas esgotadas. É limpo no startup
  (exceto `--dry-run`); `complete` suprime alertas de `down`/`stalled` somente
  se o stamp do manifesto atual casar; `failed_exhausted` continua alertando
  como `down`.
- `sha256`: hash do arquivo do bloco; se o manifesto mudar, o estado `done` não
  é reutilizado.
- Validade de `done`: `state.is_done(record, part)` exige `status=done` e
  `count`/`bytes`/`sha256` compatíveis quando presentes (campos legados são
  aceitos); usado pelo worker, `collect_status`/`bench`, `verify` e
  `bootstrap`.
- Gravação atômica: `clonegram/atomic.py` (tempfile no mesmo diretório,
  `fsync` do arquivo e do diretório, `os.replace`); arquivos novos e `env`,
  token e `backup.json` usam modo `0600`.

`parts2-manifest.json` — array de blocos:

```json
{"sid": 16347, "part": 1, "name": "001.json", "path": "...",
 "count": 6, "bytes": 594303843, "max_bytes": 283775994,
 "sha256": "...", "title": "..."}
```

- `bytes`: soma dos tamanhos dos arquivos do bloco.
- `max_bytes`: maior arquivo do bloco (usado no modo `auto`).
- `sha256`: identidade do conteúdo do bloco.

`parts2-units.json` — cache local de unidades (álbum/mensagem) por tópico, usado
para prévias exatas de split sem reler `full-raw.json`. Invalidado por
`mtime_ns`/`size` do raw; não é fonte de verdade (o apply sempre reescaneia).

`dest-topics.json` — mapa `sid` → `{source_topic, title, thread_id, count}`.

`signatures.json` — mapa `message_id` → `[texto, nome, tamanho]`.
Fotos ficam com nome/tamanho vazios na assinatura (Telegram recomprime), mas o
tamanho conhecido é usado no packing do bloco.

## Worker

- **Env**: o entrypoint `clonegram/__main__.py` carrega o env file antes de
  importar os módulos; o console script do pacote usa
  `clonegram = "clonegram.__main__:main"` para preservar essa ordem.
  Nos units systemd, o marcador `CLONEGRAM_UNIT_ENV=1` faz chaves
  `CLONEGRAM_*` do env file sobrescreverem os defaults do unit
  (`Environment=CLONEGRAM_DIR`/`CLONEGRAM_TMP_MODE`); fora deles, o env file
  usa `setdefault`, preservando variáveis explícitas do processo (como `-e`
  em container/LXC).
  `CLONEGRAM_TMP_MODE`, `CLONEGRAM_TMP_RAM_MAX`,
  `CLONEGRAM_STOP_GRACE` e `CLONEGRAM_PART_TIMEOUT` são lidos depois do load
  (`part_timeout` é recalculado dentro de `worker.run()` e em
  `service.pause_timeout()`).
- **Lock**: `worker.lock` com `flock` não bloqueante; segundo worker sai 75.
- **Pausa**: arquivo `pause`; o worker termina o bloco e grava o PID em
  `paused`. `pause --wait` espera; o default é assíncrono. `pause_and_wait`
  aguarda até `CLONEGRAM_PART_TIMEOUT` (default 3h) + 5 min de margem. Pausa
  por perda de auth também grava `auth-paused` (`{"pid", "ts"}`); `resume()`
  remove `pause`, `paused` e `auth-paused`. Pausa manual nunca cria o marcador
  e nunca é retomada automaticamente.
- **PID**: o worker só é considerado ativo se o PID em `worker.pid` tiver
  `clonegram`/`worker` no `cmdline` (aceita `python -m clonegram worker`,
  console script ou `__main__.py`). `tdl_running` consulta filhos do worker
  (`pgrep -P`) quando o PID é conhecido; sem PID validado, usa `pgrep -x tdl`
  global como fallback. No `stop()` em modo processo, os PIDs de `tdl` filhos
  são capturados antes do `SIGTERM` do worker e mortos por PID verificado; não
  há `pkill -x tdl` global no fallback tmux.
- **Reload de manifesto**: o worker acompanha `parts2-manifest.json`
  (`mtime_ns`/tamanho/inode). Se o manifesto mudar durante uma pausa
  (ex.: `bootstrap`) ou no meio de uma passada, o bloco em execução termina e
  seu estado é gravado; só então o worker descarta a fila restante, recarrega
  `parts`/`topic_bytes` e recalcula a fila sem precisar de restart.
- **Stop rápido**: SIGTERM marca `STOP` e cancela o grupo de processos do `tdl`
  ativo (`SIGTERM`, espera `CLONEGRAM_STOP_GRACE`, depois `SIGKILL`). O bloco
  interrompido não é marcado `failed` nem incrementa `attempts`; ele permanece
  pendente e é refeito no próximo start. `KillMode=mixed` +
  `TimeoutStopSec=120`.
- **Timeout**: `Popen` com timeout `CLONEGRAM_PART_TIMEOUT` (3h); `exit=124`.
- **Retry**: `failed` com `attempts < MAX` volta na próxima passada, após 5 min.
- **Híbrido**: bloco com `max_bytes <= CLONEGRAM_TMP_RAM_MAX` (default 1 GiB),
  `MemAvailable >= max_bytes + 1,5 GiB` e espaço em `/dev/shm` → tmpfs; senão
  disco. `tmpfs` estrito considera também `bytes` total do bloco.
- **Limpeza**: `tdl_*` órfãos no startup e após cancelamento de bloco.
- **Log**: `forward-run.log` é rotacionado pelo worker no startup e após cada
  bloco quando atinge 5 MiB (copytruncate, preservando o fd do systemd),
  mantendo até 3 backups `forward-run.log.1..3`.

## systemd

`clonegram.service` (usuário), `Restart=on-failure`, `RestartPreventExitStatus=75`,
`KillMode=mixed`, `TimeoutStopSec=120`, `CPUWeight=20`, `IOWeight=10`,
`Nice=10`; o env file é carregado pelo entrypoint Python (`clonegram.__main__`),
sem `EnvironmentFile` no systemd (evita propagar variáveis arbitrárias ao
processo).
Conclusão limpa (`worker-state.json` `complete`/`failed_exhausted`, exit 0) não
reinicia; falhas (exit ≠ 0, exceto 75) reiniciam. `loginctl enable-linger`
garante start no boot. As units de serviço de alert/backup/prune (disparadas
pelos timers) usam o repositório/site-packages como `WorkingDirectory` e
`CLONEGRAM_DIR=paths.BASE` separadamente; no pipx, reinstalar/mover o venv
exige rodar `clonegram install` novamente.

## Segurança

- IDs e token ficam fora do repo (`~/.config/clonegram`, modo 600).
- O repo contém apenas código.
- A conta precisa apenas de acesso de membro à origem e admin no destino.
- O bot precisa de `can_manage_topics`; `can_delete_messages` para reparo.
- `repair` só apaga extras com `--force-extras`.

## Observabilidade

- `status --json` inclui `version`, `running`, `paused`, `manager`, `sid/part`,
  progresso, `failed_parts`, `worker_state`, `last` e, durante um bloco ativo,
  `block_percent`/`block_overall_percent`/`block_items_done`/
  `block_items_total`/`block_current_item`/`block_eta`/`block_speed`/
  `block_bytes`/`block_elapsed`. O percentual do bloco é estimado por contagem
  de itens concluídos (`done!` no log) ponderado pelo `count` do manifesto, com
  `items_done` limitado a `items_total`; sem `count`, usa o item atual.
  Estado/manifesto com JSON ou formato inválido
  retorna erro amigável (exit 1) e a TUI mostra o erro no Dashboard em vez de
  encerrar.
- `collect_status` cacheia `forward-state.json`, `parts2-manifest.json` e
  `worker-state.json` por `mtime_ns`/tamanho/inode; a TUI evita reler o
  manifesto (~2 MB) a cada iteração enquanto os arquivos não mudam.
- `_with_pause` captura `TimeoutError` (limpa a pausa pendente quando não havia
  pausa manual), e `KeyboardInterrupt`/cancelamento da TUI também removem pausa
  pendente de comandos que pausam o worker.
- Em systemd, stdout vai para `forward-run.log`; em container, o status usa o
  log mais recente de `forward-logs/`. `clonegram logs` e a aba Logs da TUI
  usam `logview` (fallback para o log mais recente, filtros, remoção de ANSI
  só na exibição e follow incremental).
- `doctor` valida JSON, disco, `/dev/shm`, bot, unit e lock.
- `alert check` e `prune-logs` (quando não `--dry-run`) usam `flock` não
  bloqueante (`alert-state.json.lock` e `forward-logs.lock`) para evitar
  execuções concorrentes; o segundo processo retorna erro amigável.
- `alert check` durante `auth-paused` consulta `getUpdates` e aceita `/resume`
  no `CLONEGRAM_ALERT_CHAT_ID` (mensagem posterior à pausa), valida com
  `tdl chat ls` e retoma o worker; o offset fica em `alert-state.json`
  (`auth_offset`). `clonegram login` faz o mesmo caminho imediatamente após o
  login, serializado por `tdl-auth.lock`.
- Erros do `Bot` redigem o token (`***`/`bot***`) antes de expor descrições.

## Backup

- `backup run` valida antes de arquivar e após gerar o tar: `forward-state.json`
  (objeto), `parts2-manifest.json` (lista de objetos com `sid`/`name`), a
  presença de `parts2/<sid>/<name>` para cada bloco do manifesto e a coerência
  dos registros `done` com o manifesto (`state.part_matches`).
- `backup verify` refaz `.sha256`, leitura do tar e essas mesmas checagens
  semânticas, listando partes faltantes/divergentes.
- `backup setup`, `set_enabled` e a tela de backup da TUI fazem rollback do
  snapshot completo anterior (destino, retenção, full-raw e automático) quando o
  timer falha; em falha de desabilitação o estado permanece desabilitado.
