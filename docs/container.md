# Container (Docker/Podman/LXC)

A imagem roda o worker do pacote (`python -m clonegram worker`) sem systemd.
Estado, sessão do tdl e segredos ficam **fora** da imagem, por bind mount.

## Build

```bash
docker build -t clonegram:local .
```

A imagem baixa o `tdl` v0.20.4 (checksum verificado) em um estágio separado e
copia apenas o binário. O pacote `clonegram/` é copiado para `/app`.

## Execução

Montagens necessárias:

| Host | Container | Modo |
|---|---|---|
| `~/Projects/clonegram` | `/data` | rw |
| `~/.tdl` | `/home/clonegram/.tdl` | rw |
| `~/.config/clonegram/env` | `/config/env` | ro |
| `~/.config/clonegram/bot.token` | `/config/bot.token` | ro |

```bash
docker run -d --name clonegram \
  --restart on-failure:5 \
  --stop-timeout 120 \
  --health-cmd "python -m clonegram status --json" \
  --health-interval 60s --health-timeout 20s --health-retries 3 \
  --user "$(id -u):$(id -g)" \
  -e CLONEGRAM_DIR=/data \
  -e CLONEGRAM_ENV_FILE=/config/env \
  -e CLONEGRAM_BOT_TOKEN_FILE=/config/bot.token \
  -e HOME=/home/clonegram \
  -v "$HOME/Projects/clonegram:/data" \
  -v "$HOME/.tdl:/home/clonegram/.tdl" \
  -v "$HOME/.config/clonegram/env:/config/env:ro" \
  -v "$HOME/.config/clonegram/bot.token:/config/bot.token:ro" \
  --tmpfs /dev/shm:size=512m \
  clonegram:local worker
```

O `--user` evita que os arquivos criados em `/data` virem root no host.
`/dev/shm` de 512 MB mantém o híbrido RAM/disco funcional (o default do Docker é
64 MB; sem ele o worker cai para disco). `--stop-timeout 120` dá ao worker tempo
de cancelar o `tdl` ativo e sair; sem isso o Docker mata o worker em 10s.
Ajuste `CLONEGRAM_TMP_RAM_MAX` ao tamanho de `/dev/shm` (ex.: `480MiB` com
`--tmpfs /dev/shm:size=512m`, deixando a margem de 32 MiB) para permitir
arquivos maiores em RAM.
O healthcheck usa `status --json` (exit 1 quando parado).

## Compose

```bash
docker compose up -d --build
docker compose logs -f
docker compose exec clonegram python -m clonegram status --json
```

O compose usa `${HOME}` e os grupos do host; ajuste `CLONEGRAM_UID`/`CLONEGRAM_GID`
se necessário (padrão 1000/1000). Ele também define `stop_grace_period: 120s` e o
healthcheck de 60s.

## Comandos avulsos

```bash
docker run --rm --user "$(id -u):$(id -g)" \
  -e CLONEGRAM_DIR=/data \
  -e CLONEGRAM_ENV_FILE=/config/env \
  -e CLONEGRAM_BOT_TOKEN_FILE=/config/bot.token \
  -v "$HOME/Projects/clonegram:/data" \
  -v "$HOME/.tdl:/home/clonegram/.tdl" \
  -v "$HOME/.config/clonegram/env:/config/env:ro" \
  -v "$HOME/.config/clonegram/bot.token:/config/bot.token:ro" \
  clonegram:local status --json

docker run --rm ... clonegram:local doctor
```

## Healthcheck

O compose usa `python -m clonegram status --json`: retorna 0 só quando o worker
está rodando (pid em `/data/worker.pid`). O `restart: on-failure:5` reinicia o
container se o worker falhar (exit ≠ 0), com no máximo 5 tentativas, mas não em
conclusão limpa (exit 0). Diferente do systemd (que não reinicia no exit 75),
`worker.lock` ocupado pode consumir algumas tentativas antes de o container
parar.

## Escolha de runtime e de temp

`./clonegram.sh` **sem argumentos** abre o seletor de runtime e de modo de temp.
Na TUI (aba Sistema), use a ação **"Deploy (runtime/temp)"** (ou `Enter`).

```bash
python -m clonegram deploy      # ou ./clonegram.sh
```

Pergunta interativa:

1. **Runtime**: systemd (host), Docker, Podman, LXC.
2. **Temp**: híbrido, tmpfs (RAM), disco.

Também aceita flags (`--runtime docker --tmp-mode tmpfs -y`).

| `CLONEGRAM_TMP_MODE` | Comportamento |
|---|---|
| `auto` (padrão) | híbrido: RAM se o maior arquivo cabe em `CLONEGRAM_TMP_RAM_MAX` (default 1 GiB), `MemAvailable >= max_bytes + 1,5 GiB` e há espaço em `/dev/shm` (com margem de 32 MiB); senão disco |
| `tmpfs` | sempre RAM; se não couber em `/dev/shm`, o bloco falha com `exit=126` |
| `disk` | sempre disco |

Em Docker/Podman, monte `/dev/shm` com 512 MB+ para `auto`/`tmpfs`
(`--tmpfs /dev/shm:size=512m`) e ajuste `CLONEGRAM_TMP_RAM_MAX` ao tamanho
montado (ex.: `480MiB`, deixando a margem de 32 MiB). No systemd, o modo vai no
`Environment` do unit. LXC usa o modelo systemd dentro do container.

## Cuidados

- **Uma sessão tdl por vez**: pare o worker do host antes de subir o container;
  os dois não podem usar o mesmo `~/.tdl` simultaneamente.
- Não copie `.tdl`, env ou token para a imagem; use bind mount 600.
- Sem systemd no container; `restart` + healthcheck substituem.
- Para LXC, use o modelo atual (systemd + linger) com o volume de dados.
- Validação recomendada: montar uma **cópia** do estado como `/data`, rodar
  `worker --dry-run`, depois um bloco real em tópico de teste.

## Validação executada (2026-12-01)

- Build `clonegram:local` ok (tdl v0.20.4 com checksum).
- `status --json` com os dados reais: 191/5814, 2,61%, 0 falhas.
- `doctor`: ok (avisos esperados: systemd/linger/worker/RAM).
- `worker --dry-run` no container: `sid=31698/1`, 100 msgs simuladas, estado vazio.
- Bloco real em tópico de teste (scratch 3091): 100/100 mensagens, `exit=0`,
  `err=0`, 158s; tópico apagado e produção retomada.
- Pós-correções P0/P1 (2026-12-02): build novo + e2e 100/100 (`exit=0`, 155s),
  tópico apagado e produção retomada.

## Podman

Validado com Podman **5.4.2 rootless**:
- `podman build` ok; `--userns=keep-id` + `--user 1000:1001`.
- `status`/`doctor` ok; `worker --dry-run` (`tmp=ram`); e2e 100/100, 155s.
- Pós-correções P0/P1 (2026-12-02): build novo, doctor ok, e2e **100/100**, 167s.
- Use `./clonegram.sh deploy --runtime podman --tmp-mode tmpfs -y`.

## LXC

Validado com container **privilegiado** Debian trixie. O rootless não sobe
neste host: o kernel bloqueia `sysfs`/netns e o AppArmor do home `700` para o
root mapeado. Para produção, use LXC privilegiado ou prepare o host (idmap,
ACL no home e AppArmor).

Criação:

```bash
sudo lxc-create -n clonegram-lxc -t download -- -d debian -r trixie -a amd64
sudo lxc-start -n clonegram-lxc -d
```

No `/var/lib/lxc/clonegram-lxc/config`, monte repo, `tdl`, dados, sessão e config:

```
lxc.mount.entry = /home/guilherme-heats/Projects/clonegram opt/clonegram none bind,ro,create=dir 0 0
lxc.mount.entry = /home/guilherme-heats/.local/bin/tdl usr/local/bin/tdl none bind,ro,create=file 0 0
lxc.mount.entry = /caminho/para/dados data none bind,create=dir 0 0
lxc.mount.entry = /home/guilherme-heats/.tdl home/clonegram/.tdl none bind,create=dir 0 0
lxc.mount.entry = /home/guilherme-heats/.config/clonegram config none bind,ro,create=dir 0 0
```

O Docker deixa a política `FORWARD` em `DROP`. Além do NAT padrão do `lxc-net`,
libere o bridge:

```bash
sudo iptables -t nat -A POSTROUTING -s 10.0.3.0/24 ! -d 10.0.3.0/24 -j MASQUERADE
sudo iptables -I FORWARD -i lxcbr0 -j ACCEPT
sudo iptables -I FORWARD -o lxcbr0 -m conntrack --ctstate RELATED,ESTABLISHED -j ACCEPT
```

Essas regras não persistem no reboot; salve com `iptables-persistent`, regras
do ufw ou uma unit própria.

Dentro do container, instale `python3`; `jq`/`curl` são opcionais. O `tdl` vem
por bind mount. Rode o worker como uid 1000 para não criar arquivos root no
host:

```bash
sudo lxc-attach -n clonegram-lxc -u 1000 -g 1000 -- env \
  HOME=/home/clonegram CLONEGRAM_DIR=/data CLONEGRAM_ENV_FILE=/config/env \
  CLONEGRAM_BOT_TOKEN_FILE=/config/bot.token PYTHONPATH=/opt/clonegram \
  python3 -m clonegram status --json
```

Validação executada:
- `status --json` ok (1 parte de teste);
- `doctor` ok (avisos esperados de systemd/linger/worker);
- `worker --dry-run` ok, `tmp=disk`;
- e2e em tópico scratch: **100/100**, `exit=0`, `err=0`, 156s;
- tópico apagado, dados restaurados e produção retomada.

Pós-correções P0/P1 (2026-12-02): `status`, `doctor`, `dry-run` e e2e
**100/100** (`exit=0`, `err=0`, 944s) no LXC. O e2e usou 100 mensagens
text-only; stickers/media-only retornam `MESSAGE_EMPTY` no `tdl` e ficam como
limitação da conta, não do runtime.

A validação usou CPython standalone 3.13.18 em `/data/python313` porque o
container base não tinha `python3` e o `apt` ainda não tinha rede; em produção,
instale `python3` normalmente.
