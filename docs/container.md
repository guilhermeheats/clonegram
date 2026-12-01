# Container (Docker/Podman)

A imagem roda o worker do pacote (`python -m tgclone worker`) sem systemd.
Estado, sessão do tdl e segredos ficam **fora** da imagem, por bind mount.

## Build

```bash
docker build -t tgclone:local .
```

A imagem baixa o `tdl` v0.20.4 (checksum verificado) em um estágio separado e
copia apenas o binário. O pacote `tgclone/` é copiado para `/app`.

## Execução

Montagens necessárias:

| Host | Container | Modo |
|---|---|---|
| `~/Projects/tg-clone` | `/data` | rw |
| `~/.tdl` | `/home/tgclone/.tdl` | rw |
| `~/.config/tgclone/env` | `/config/env` | ro |
| `~/.config/tgclone/bot.token` | `/config/bot.token` | ro |

```bash
docker run -d --name tgclone \
  --restart unless-stopped \
  --user "$(id -u):$(id -g)" \
  -e TGCLONE_DIR=/data \
  -e TGCLONE_ENV_FILE=/config/env \
  -e TGCLONE_BOT_TOKEN_FILE=/config/bot.token \
  -e HOME=/home/tgclone \
  -v "$HOME/Projects/tg-clone:/data" \
  -v "$HOME/.tdl:/home/tgclone/.tdl" \
  -v "$HOME/.config/tgclone/env:/config/env:ro" \
  -v "$HOME/.config/tgclone/bot.token:/config/bot.token:ro" \
  --tmpfs /dev/shm:size=512m \
  tgclone:local worker
```

O `--user` evita que os arquivos criados em `/data` virem root no host.
`/dev/shm` de 512 MB mantém o híbrido RAM/disco funcional (o default do Docker é
64 MB; sem ele o worker cai para disco).

## Compose

```bash
docker compose up -d --build
docker compose logs -f
docker compose exec tgclone python -m tgclone status --json
```

O compose usa `${HOME}` e os grupos do host; ajuste `TGCLONE_UID`/`TGCLONE_GID`
se necessário.

## Comandos avulsos

```bash
docker run --rm --user "$(id -u):$(id -g)" \
  -e TGCLONE_DIR=/data \
  -e TGCLONE_ENV_FILE=/config/env \
  -e TGCLONE_BOT_TOKEN_FILE=/config/bot.token \
  -v "$HOME/Projects/tg-clone:/data" \
  -v "$HOME/.tdl:/home/tgclone/.tdl" \
  -v "$HOME/.config/tgclone/env:/config/env:ro" \
  -v "$HOME/.config/tgclone/bot.token:/config/bot.token:ro" \
  tgclone:local status --json

docker run --rm ... tgclone:local doctor
```

## Healthcheck

O compose usa `python -m tgclone status --json`: retorna 0 só quando o worker
está rodando (pid em `/data/worker.pid`). O `restart: unless-stopped` recria o
container se o worker sair.

## Cuidados

- **Uma sessão tdl por vez**: pare o worker do host antes de subir o container;
  os dois não podem usar o mesmo `~/.tdl` simultaneamente.
- Não copie `.tdl`, env ou token para a imagem; use bind mount 600.
- Sem systemd no container; `restart` + healthcheck substituem.
- Para LXC, use o modelo atual (systemd + linger) com o volume de dados.
- Validação recomendada: montar uma **cópia** do estado como `/data`, rodar
  `worker --dry-run`, depois um bloco real em tópico de teste.

## Validação executada (2026-12-01)

- Build `tgclone:local` ok (tdl v0.20.4 com checksum).
- `status --json` com os dados reais: 191/5814, 2,61%, 0 falhas.
- `doctor`: ok (avisos esperados: systemd/linger/worker/RAM).
- `worker --dry-run` no container: `sid=31698/1`, 100 msgs simuladas, estado vazio.
- Bloco real em tópico de teste (scratch 3091): 100/100 mensagens, `exit=0`,
  `err=0`, 158s; tópico apagado e produção retomada.
