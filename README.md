# tgclone

Ferramenta para clonar um grupo/canal do Telegram (incluindo fóruns com tópicos)
para outro grupo seu, usando [tdl](https://github.com/iyear/tdl) como motor de
transferência e um worker retomável, com verificação e reparo de integridade.

> Use apenas conteúdo seu ou que você tenha autorização para copiar. O uso de
> conta de usuário está sujeito aos limites e termos da API do Telegram.

## O que faz

- Exporta o histórico da origem (mensagens, mídia, tópicos) para JSON.
- Divide em blocos de até 100 mensagens / 1 GiB.
- Copia em modo `clone` (sem cabeçalho de encaminhamento), preservando álbuns.
- Cria os tópicos no destino via Bot API e roteia cada bloco para o tópico certo.
- Usa disco ou tmpfs (`/dev/shm`) por bloco, conforme o tamanho do maior arquivo
  e a RAM disponível.
- Verifica integridade por texto + nome + tamanho do documento.
- Repara sem refazer o tópico: apaga duplicadas e reenvia apenas as faltantes.
- `deep-verify` opcional: baixa origem e destino e compara SHA-256.
- Worker retomável, com pausa segura, systemd e auto-start no boot.
- TUI com status ao vivo e menu de ações.

## Requisitos

- Linux (testado em Debian 13), Python 3.10+, systemd (opcional, mas recomendado).
- [`tdl`](https://github.com/iyear/tdl) no `PATH` (`~/.local/bin/tdl`).
- Conta do Telegram (sessão do `tdl` via QR/código).
- Um bot do Telegram com permissão de **Gerenciar tópicos** e **Apagar mensagens**
  no grupo de destino (necessário para criar tópicos e reparar duplicadas).

## Configuração

Instalação rápida (recomendada):

```bash
./tgclone.sh install     # deps, env/token 600, unit systemd, enable, linger
./tgclone.sh bootstrap   # export, assinaturas, blocos e tópicos (idempotente)
./tgclone.sh start
./tgclone.sh doctor      # pré-flight completo
```

`install --start` já inicia; `install --force` recria env/token.
`bootstrap --force` refaz o export e os artefatos.

Passo a passo manual:

1. Instale o tdl e faça login:

   ```bash
   tdl login -T qr
   ```

2. Crie o arquivo de ambiente fora do repositório:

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

   - `SOURCE_ID`: id numérico do grupo/canal de origem (sem `-100`).
   - `DEST_ID`: id numérico do grupo de destino (sem `-100`).
   - `RAW_CHAT_ID`/`CHAT_ID`: id do destino nos formatos usado pelo tdl e pelo
     Bot API (`-100...`).

3. Token do bot:

   ```bash
   printf '%s' 'TOKEN' > ~/.config/tgclone/bot.token
   chmod 600 ~/.config/tgclone/bot.token
   ```

4. (Opcional) Instale o serviço systemd de usuário para auto-start no boot:

   ```bash
   mkdir -p ~/.config/systemd/user
   cp scripts/tgclone.service ~/.config/systemd/user/
   systemctl --user daemon-reload
   systemctl --user enable --now tgclone.service
   loginctl enable-linger "$USER"
   ```

## Uso

```bash
./tgclone.sh tui          # interface completa
./tgclone.sh              # sem args: escolhe runtime e modo de temp
./tgclone.sh status       # estado resumido
./tgclone.sh status --json  # para monitoramento
./tgclone.sh doctor       # valida deps, bot, disco, systemd e lock
./tgclone.sh start        # inicia (systemd ou tmux)
./tgclone.sh start --dry-run  # simula um bloco, sem gravar estado
./tgclone.sh stop         # gracioso: termina o bloco atual
./tgclone.sh pause        # pausa ao fim do bloco atual
./tgclone.sh resume
```

Blocos no bootstrap:

```bash
./tgclone.sh bootstrap --split --block-gb 1 --block-mb 500
./tgclone.sh bootstrap --no-split   # um bloco por tópico
```

Preparação do clone (uma vez):

```bash
# 1) exporta a origem com conteúdo bruto (necessário para separar tópicos)
tdl chat export -c "$TGCLONE_SOURCE_ID" --all --raw -o full-raw.json

# 2) gera as assinaturas (texto + nome + tamanho)
./tgclone.sh verify-topic <sid>   # gera signatures.json na primeira vez

# 3) divide em blocos e adiciona max_bytes
python3 scripts/build_parts.py
python3 scripts/add_max_bytes.py

# 4) começa
./tgclone.sh start
```

Manutenção:

```bash
./tgclone.sh verify-topic <sid>     # faltando/duplicadas
./tgclone.sh repair-topic <sid> -y  # apaga duplicadas e reenvia faltantes
./tgclone.sh deep-verify <sid> -y   # SHA-256 de 5 arquivos até 200 MB
./tgclone.sh reset-topic <sid>      # recria o tópico do zero
```

## Funcionamento

- `scripts/forward_blocks.py`: worker; lê `dest-topics.json` a cada bloco,
  pausa por arquivo `pause`, grava estado de forma atômica.
- `scripts/build_parts.py`: separa o export em blocos, sem quebrar álbuns.
- `scripts/create_topics.py`: cria os tópicos no destino via Bot API.
- `scripts/verify_topic.py` / `apply_repair.py`: comparação e reparo.
- `scripts/deep_verify.py`: download + SHA-256.
- `scripts/tui.py`: interface curses.
- `tgclone.sh`: orquestra tudo (systemd/tmux, pause, reset, reparo).

## Desenvolvimento

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m pytest -q
```

CI em `.github/workflows/ci.yml`: `bash -n`, `py_compile`, shellcheck e pytest.

## Documentação

- [Arquitetura e estado](docs/architecture.md)
- [Troubleshooting](docs/troubleshooting.md)
- [Container (Docker/Podman)](docs/container.md)

## Limitações

- Enquetes, invoices e localizações não são copiados.
- Views, reações, comentários e forwards não são copiados.
- Mensagens reenviadas no reparo vão para o fim do tópico.
- `deep-verify` valida bytes, mas custa 2x o tamanho do arquivo em tráfego.
- A conta pode sofrer limitação/flood wait em volumes grandes.

## Licença

MIT — veja [LICENSE](LICENSE).

O [`tdl`](https://github.com/iyear/tdl) é um programa separado, distribuído sob
AGPL-3.0, e **não** é incluído neste repositório. Se você distribuir uma imagem
ou pacote que inclua o tdl, cumpra a licença dele separadamente.
