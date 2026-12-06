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
tdl login -T qr
```

Se a sessão corrompeu após queda de energia, refaça o login. O worker volta
sozinho depois (systemd `Restart=always`).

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

- O systemd reinicia no boot (linger + `Restart=always`).
- O bloco em andamento é refeito; pode duplicar até 100 mensagens.
- Rode `verify-topic`/`repair-topic` no tópico afetado.
- O estado é atômico; não deve corromper.

## Stop demora

`./clonegram.sh stop` espera o bloco atual terminar (até 2h). É intencional para
não duplicar. Para inspecionar sem parar, use `pause` (assíncrono) ou
`pause --wait`.

## Disco / RAM

- `doctor` mostra disco, `/dev/shm` e RAM.
- O worker usa RAM só se o maior arquivo do bloco ≤100 MiB, há ≥1,5 GiB livres e
  espaço em `/dev/shm`.
- Em container, `/dev/shm` padrão é 64 MB; monte `--tmpfs /dev/shm:size=512m`.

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
./clonegram.sh logs -f
journalctl --user -u clonegram.service -f   # systemd
docker logs -f clonegram                    # container
```

## Status pausado

`status --json` expõe `paused`. O serviço systemd continua `active` durante a
pausa; use `paused`/`pause` para saber se o worker está parado no bloco.

## Reset com falha de delete

`reset-topic` aborta se o delete falhar. Use `--force` somente se aceitar
recriar mesmo com o tópico antigo possivelmente presente. Se o create falhar
após um delete, o mapping/estado do sid é removido; rode `bootstrap` para
recriar e reprocessar.
