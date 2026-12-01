# Arquitetura

## Visão geral

```
                    ┌──────────────────────────────┐
                    │  tdl (MTProto, conta usuário)│
                    └───────────┬──────────────────┘
                                │ export / forward / download
┌───────────────────────────────▼───────────────────────────────┐
│ worker (scripts/forward_blocks.py)                            │
│  lock → fila de blocos → tdl forward → estado atômico         │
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
| `tgclone.sh` | CLI/orquestração: install, bootstrap, start/stop, doctor, verify/repair, deep, reset, TUI |
| `scripts/forward_blocks.py` | worker: fila, lock, timeout, SIGTERM, híbrido RAM/disco, estado |
| `scripts/build_parts.py` | separa o export em blocos sem quebrar álbuns |
| `scripts/parts.py` | funções puras de agrupamento/empacotamento |
| `scripts/build_signatures.py` | gera `signatures.json` (texto + nome + tamanho) |
| `scripts/signatures.py` | assinatura de mensagem (foto vs documento) |
| `scripts/pairing.py` | pareia origem/destino e devolve faltantes/extras |
| `scripts/create_topics.py` | cria tópicos no destino via Bot API |
| `scripts/verify_topic.py` | compara bloco concluído do destino com a origem |
| `scripts/apply_repair.py` | apaga duplicadas (bot) e reenvia faltantes (tdl) |
| `scripts/deep_verify.py` | baixa origem+destino e compara SHA-256 |
| `scripts/tui.py` | interface curses |
| `scripts/tgclone.service` | template do unit systemd |

## Fluxo de preparação (bootstrap)

1. `tdl chat export --all --raw` → `full-raw.json`.
2. `tdl chat ls -o json` → `source-topics.json` (lista de tópicos).
3. `build_signatures.py` → `signatures.json`.
4. `build_parts.py` → `parts2/` + `parts2-manifest.json`.
5. `add_max_bytes.py` → adiciona `max_bytes` por bloco.
6. `build_topics_manifest.py` → `topics-manifest.json`.
7. `create_topics.py` → `dest-topics.json` (thread_id por tópico).
8. `start`.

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
    "ts": 1796058799
  }
}
```

- `status`: `done` ou `failed`.
- `attempts`: tentativas; falhas são reprocessadas até `TGCLONE_MAX_ATTEMPTS` (10).
- `tmp`: `ram` (`/dev/shm`) ou `disk`.
- Gravação atômica: `.tmp` + `fsync` + `rename`.

`parts2-manifest.json` — array de blocos:

```json
{"sid": 16347, "part": 1, "name": "001.json", "path": "...",
 "count": 6, "bytes": 594303843, "max_bytes": 283775994, "title": "..."}
```

`dest-topics.json` — mapa `sid` → `{source_topic, title, thread_id, count}`.

`signatures.json` — mapa `message_id` → `[texto, nome, tamanho]`.
Fotos: nome/tamanho vazios (Telegram recomprime).

## Worker

- **Lock**: `worker.lock` com `flock` não bloqueante; segundo worker sai 75.
- **Pausa**: arquivo `pause`; o worker termina o bloco e para antes do próximo.
- **Stop gracioso**: SIGTERM marca `STOP`; o bloco atual termina, o estado é salvo
  e o worker sai. `KillMode=mixed` + `TimeoutStopSec=2h`.
- **Timeout**: `subprocess.run(timeout=TGCLONE_PART_TIMEOUT)` (3h); `exit=124`.
- **Retry**: `failed` com `attempts < MAX` volta na próxima passada, após 5 min.
- **Híbrido**: bloco com `max_bytes <= 100 MiB`, `MemAvailable >= 1,5 GiB` e
  espaço livre em `/dev/shm` → tmpfs; senão disco.
- **Limpeza**: `tdl_*` órfãos no startup.

## systemd

`tgclone.service` (usuário), `Restart=always`, `RestartPreventExitStatus=75`,
`KillMode=mixed`, `TimeoutStopSec=7200`, `EnvironmentFile=~/.config/tgclone/env`.
`loginctl enable-linger` garante start no boot.

## Segurança

- IDs e token ficam fora do repo (`~/.config/tgclone`, modo 600).
- O repo contém apenas código.
- A conta precisa apenas de acesso de membro à origem e admin no destino.
- O bot precisa de `can_manage_topics` e `can_delete_messages`.
