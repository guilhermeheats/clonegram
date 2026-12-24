# Troubleshooting

Comece sempre por:

```bash
./clonegram.sh doctor
./clonegram.sh status
./clonegram.sh status --json | jq .   # exit 1 quando parado
```

## O worker não sobe

```bash
systemctl --user status clonegram.service --no-pager -n 30
```

- `FileNotFoundError: tdl` → `~/.local/bin` fora do `PATH` do unit. Rode
  `./clonegram.sh install` para regravar o unit.
- `defina CLONEGRAM_DEST_ID` → env ausente/incompleto. Rode `install`.
- `outro worker já está rodando (worker.lock)` → há outro worker. Pare com
  `./clonegram.sh stop` antes de iniciar de novo.
- Serviço em `activating (auto-restart)` → veja `journalctl --user -u clonegram`.

## "Current database is used by another process"

O bolt do tdl (`~/.tdl/data`) é exclusivo. Pare o worker antes de rodar qualquer
comando tdl manual:

```bash
./clonegram.sh stop
tdl chat ls
./clonegram.sh start
```

## tdl não autenticado

```bash
./clonegram.sh login          # escolhe QR (padrão), código ou desktop; valida e retoma
# ou:
tdl login -T qr               # login direto
```

Se a sessão corrompeu após queda de energia, refaça o login (`tdl login -T qr`).
Se o worker pausou por perda de auth, o marcador `auth-paused` é gravado e o
worker pode ser retomado de três formas:

- `./clonegram.sh login` (recomendado; retoma na hora após validar `tdl chat ls`, normalmente ~1 min, timeout 2 min);
- `tdl login -T qr` seguido de `/resume` no chat `CLONEGRAM_ALERT_CHAT_ID`
  (o `alert check` valida com `tdl chat ls` e retoma em até ~7 min: 5 min do
  timer + até 2 min de validação);
- `./clonegram.sh resume` manualmente.

Pausa manual (sem `auth-paused`) não é retomada automaticamente. O
`Restart=on-failure` cobre falhas com exit ≠ 0 (exceto 75), não a pausa
intencional por auth.

## Erros por mensagem no log

| Erro | Causa | Ação |
|---|---|---|
| `MESSAGE_EMPTY` | texto vazio/só invisíveis | ignorado (espaçadores) |
| `MEDIA_CAPTION_TOO_LONG` | legenda > 1024 (não-premium) | 61 mensagens ficaram fora; tratar com reset/repair |
| `CHAT_WRITE_FORBIDDEN` | conta sem permissão no destino | admin no grupo |
| `FLOOD_WAIT_X` | limite do Telegram | automático; aumente `--delay` se persistir |
| `FILE_REFERENCE_EXPIRED` | referência antiga | retry do bloco resolve |
| `TOPIC_ID_INVALID` | thread errado | `./clonegram.sh reset-topic <sid>` |

## Blocos faltando ou duplicados

```bash
./clonegram.sh verify-topic <sid>
```

- `faltando=0 extra=0` → íntegro.
- `faltando=N` → `./clonegram.sh repair-topic <sid> -y`.
- `blocos_pendentes=N` → o tópico ainda não terminou; espere.
- `extra=N` → `repair-topic` lista os IDs e **não apaga** por padrão. Use
  `--force-extras` só se tiver certeza de que são mensagens do clone; extras
  podem ser respostas de usuários.

## Queda de energia

- O systemd reinicia no boot (linger + `Restart=on-failure`; conclusão limpa
  não reinicia).
- O bloco em andamento é refeito; pode duplicar até o tamanho do bloco.
- Rode `verify-topic`/`repair-topic` no tópico afetado.
- O estado é atômico; não deve corromper.

## Stop e desligamento

`./clonegram.sh stop` encerra rápido: o worker cancela o processo `tdl` ativo
(com até `CLONEGRAM_STOP_GRACE`, default 15s, antes de `SIGKILL`) e sai sem
marcar o bloco como `failed`; o bloco permanece pendente e é refeito no
próximo start. O unit usa `TimeoutStopSec=120`, então o desligamento não espera
o bloco atual terminar.

Para aguardar o fim do bloco atual antes de parar, use `pause --wait` e depois
`stop`. Para inspecionar o estado sem parar, use `pause` (assíncrono).
`pause --wait` aguarda até `CLONEGRAM_PART_TIMEOUT` (default 3h) + 5 min.

Se o desligamento ainda demorar, verifique no journal se `clonegram.service`
ficou em `Stopping` e confira se os processos `clonegram`/`tdl` responderam ao
`SIGTERM` (`systemctl --user status clonegram.service`).

## Disco / RAM

- `doctor` mostra disco, `/dev/shm` e RAM.
- O worker usa RAM no modo `auto` quando o maior arquivo do bloco cabe em
  `CLONEGRAM_TMP_RAM_MAX` (default 1 GiB), há pelo menos `max_bytes + 1,5 GiB`
  de RAM disponível e espaço em `/dev/shm`; senão usa `CLONEGRAM_TMP_DISK`.
- Em blocos grandes no disco, o arquivo temporário e o page cache aparecem em
  `MemoryCurrent`/`memory.stat` do cgroup; para aliviar o SSD do sistema, aponte
  `CLONEGRAM_TMP_DISK` para outro disco (ex.:
  `/mnt/repositorio_secundario/clonegram-tmp`).
- Em container, `/dev/shm` padrão é 64 MB; monte `--tmpfs /dev/shm:size=512m` e
  ajuste `CLONEGRAM_TMP_RAM_MAX` ao tamanho montado (ex.: `480MiB`, deixando a
  margem de 32 MiB).

## Reset de um tópico

```bash
./clonegram.sh reset-topic <sid> -y
```

Apaga e recria o tópico e refaz todos os blocos. Use quando o estrago for grande
demais para o repair.

## Deep-verify

```bash
./clonegram.sh deep-verify <sid> --max-mb 100 --limit 5 -y
```

Baixa origem e destino e compara SHA-256. Custa 2x o tamanho dos arquivos
analisados. Relatório em `deep-verify-<sid>.json`.

## Logs

```bash
./clonegram.sh logs 100
./clonegram.sh logs --errors --last 50
./clonegram.sh logs --grep timeout --level warn 100
./clonegram.sh logs --errors -f
journalctl --user -u clonegram.service -f   # systemd
docker logs -f clonegram                    # container
```

`logs` remove ANSI/CR só na exibição (o arquivo original fica intacto) e usa o
`forward-logs/*.log` mais recente se `forward-run.log` não existir.

## Status pausado

`status --json` expõe `paused`. O serviço systemd continua `active` durante a
pausa; use `paused`/`pause` para saber se o worker está parado no bloco.

## Reset com falha de delete

`reset-topic` aborta se o delete falhar. Use `--force` somente se aceitar
recriar mesmo com o tópico antigo possivelmente presente. Se o create falhar
após um delete, o mapping/estado do sid é removido; rode `bootstrap` para
recriar e reprocessar.
