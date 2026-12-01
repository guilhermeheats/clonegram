#!/usr/bin/env bash
# Gerencia o worker de clone do Telegram (tmux + tdl).
set -uo pipefail

BASE="${TGCLONE_DIR:-$HOME/Projects/tg-clone}"
SESSION="${TGCLONE_SESSION:-tgclone}"
PYTHON="${PYTHON:-python3}"
WORKER="scripts/forward_blocks.py"
PID_FILE="$BASE/worker.pid"
UNIT="tgclone.service"
CHAT_ID="${TGCLONE_CHAT_ID:-}"
RAW_CHAT_ID="${TGCLONE_RAW_CHAT_ID:-}"
TOKEN_FILE="${TGCLONE_BOT_TOKEN_FILE:-$HOME/.config/tgclone/bot.token}"
ENV_FILE="${TGCLONE_ENV_FILE:-$HOME/.config/tgclone/env}"

if [ -f "$ENV_FILE" ]; then
    set -a
    # shellcheck disable=SC1090
    . "$ENV_FILE"
    set +a
    CHAT_ID="${TGCLONE_CHAT_ID:-}"
    RAW_CHAT_ID="${TGCLONE_RAW_CHAT_ID:-}"
fi

human() {
    awk -v b="${1:-0}" 'BEGIN {
        split("B KiB MiB GiB TiB", u, " "); i = 1;
        while (b >= 1024 && i < 5) { b /= 1024; i++ }
        printf "%.2f %s", b, u[i]
    }'
}

session_running() { tmux has-session -t "$SESSION" 2>/dev/null; }

have_systemd() { systemctl --user cat "$UNIT" >/dev/null 2>&1; }

unit_active() { systemctl --user is-active --quiet "$UNIT"; }

worker_pids() {
    local pid
    [ -f "$PID_FILE" ] || return 0
    pid=$(cat "$PID_FILE" 2>/dev/null) || return 0
    if [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null; then
        echo "$pid"
    fi
}

current_part() {
    pgrep -x tdl -a 2>/dev/null |
        sed -n 's#.*parts2/\([0-9]*\)/\([0-9]*\)\.json.*#\1:\2#p' |
        head -1
}

uptime_str() {
    local created now elapsed h m
    created=$(tmux display-message -p -t "$SESSION" '#{session_created}' 2>/dev/null) || return
    now=$(date +%s)
    elapsed=$((now - created))
    h=$((elapsed / 3600))
    m=$(((elapsed % 3600) / 60))
    if [ "$h" -gt 0 ]; then
        printf "%dh%02dmin" "$h" "$m"
    else
        printf "%dmin" "$m"
    fi
}

status() {
    local json=0
    [ "${1:-}" = "--json" ] && json=1

    local total_parts=0 total_bytes=0 done_parts=0 done_bytes=0 failed_parts=0
    local running=0 manager="none" pid="" uptime="" tmp=""

    if [ -f "$BASE/parts2-manifest.json" ]; then
        total_parts=$(jq 'length' "$BASE/parts2-manifest.json" 2>/dev/null || echo 0)
        total_bytes=$(jq '[.[].bytes] | add // 0' "$BASE/parts2-manifest.json" 2>/dev/null || echo 0)
    fi

    if [ -f "$BASE/forward-state.json" ]; then
        done_parts=$(jq '[to_entries[].value | select(.status == "done")] | length' "$BASE/forward-state.json" 2>/dev/null || echo 0)
        done_bytes=$(jq '[to_entries[].value | select(.status == "done") | .bytes] | add // 0' "$BASE/forward-state.json" 2>/dev/null || echo 0)
        failed_parts=$(jq '[to_entries[].value | select(.status == "failed")] | length' "$BASE/forward-state.json" 2>/dev/null || echo 0)
    fi

    if have_systemd && unit_active; then
        running=1
        manager="systemd"
    elif session_running; then
        running=1
        manager="tmux"
    elif [ -n "$(worker_pids)" ]; then
        running=1
        manager="process"
    fi

    pid=$(worker_pids | head -1)
    if [ -n "$pid" ]; then
        uptime=$(ps -o etimes= -p "$pid" 2>/dev/null | awk '{printf "%dh%02dmin", $1 / 3600, ($1 % 3600) / 60}')
    fi

    local cur="" tdl_pid="" sid="" part_no=""
    cur=$(current_part)
    tdl_pid=$(pgrep -x tdl | head -1)
    if [ -n "$cur" ]; then
        sid="${cur%%:*}"
        part_no="${cur##*:}"
        part_no=$((10#$part_no))
    fi
    if [ -n "$tdl_pid" ]; then
        case "$(tr '\0' '\n' < "/proc/$tdl_pid/environ" 2>/dev/null | grep '^TMPDIR=' || true)" in
        *"/dev/shm"*) tmp="ram" ;;
        *TMPDIR=*) tmp="disk" ;;
        esac
    fi

    local pct=0
    if [ "$total_bytes" -gt 0 ]; then
        pct=$(awk -v d="$done_bytes" -v t="$total_bytes" 'BEGIN { printf "%.2f", d / t * 100 }')
    fi

    local last=""
    [ -f "$BASE/forward-run.log" ] && last=$(tail -n 1 "$BASE/forward-run.log")

    if [ "$json" -eq 1 ]; then
        jq -n \
            --argjson running "$([ "$running" -eq 1 ] && echo true || echo false)" \
            --arg manager "$manager" \
            --arg pid "$pid" \
            --arg uptime "$uptime" \
            --argjson sid "${sid:-null}" \
            --argjson part "${part_no:-null}" \
            --arg tmp "$tmp" \
            --argjson done_parts "$done_parts" \
            --argjson total_parts "$total_parts" \
            --argjson done_bytes "$done_bytes" \
            --argjson total_bytes "$total_bytes" \
            --argjson percent "$pct" \
            --argjson failed_parts "$failed_parts" \
            --arg last "$last" \
            '{
                running: $running, manager: $manager, pid: $pid, uptime: $uptime,
                sid: $sid, part: $part, tmp: $tmp,
                done_parts: $done_parts, total_parts: $total_parts,
                done_bytes: $done_bytes, total_bytes: $total_bytes,
                percent: $percent, failed_parts: $failed_parts, last: $last
            }'
        return $((running == 1 ? 0 : 1))
    fi

    if [ "$running" -eq 1 ]; then
        case "$manager" in
        systemd) printf "worker:   RODANDO (systemd %s)\n" "$UNIT" ;;
        tmux) printf "worker:   RODANDO (tmux %s, há %s)\n" "$SESSION" "$(uptime_str)" ;;
        *) printf "worker:   RODANDO (sem tmux, PID %s)\n" "$pid" ;;
        esac
    else
        printf "worker:   PARADO\n"
    fi

    if [ -n "$cur" ]; then
        printf "parte:    sid %s parte %s (tdl PID %s)\n" "$sid" "$part_no" "$tdl_pid"
    fi

    printf "progresso: %s/%s partes (%s%%) | %s / %s\n" \
        "$done_parts" "$total_parts" "$pct" "$(human "$done_bytes")" "$(human "$total_bytes")"
    printf "falhas:   %s partes\n" "$failed_parts"

    if [ -n "$last" ]; then
        printf "ultima:   %s\n" "$last"
    fi

    return $((running == 1 ? 0 : 1))
}

start_worker() {
    if have_systemd; then
        if unit_active; then
            echo "já está rodando (systemd $UNIT)"
            return 0
        fi
        if pgrep -x tdl >/dev/null 2>&1; then
            echo "erro: já existe um tdl rodando; finalize antes de iniciar o worker"
            return 1
        fi
        if session_running; then
            echo "erro: tmux $SESSION ainda ativo; rode '$0 stop' antes"
            return 1
        fi
        systemctl --user start "$UNIT"
        sleep 2
        if unit_active; then
            echo "iniciado (systemd $UNIT)"
            return 0
        fi
        echo "falhou ao iniciar o serviço; status:"
        systemctl --user status "$UNIT" --no-pager -n 5 2>&1 | tail -8
        return 1
    fi

    if session_running; then
        echo "já está rodando (tmux $SESSION)"
        return 0
    fi
    if [ -n "$(worker_pids)" ]; then
        echo "erro: worker existe fora do tmux (PID $(worker_pids | tr '\n' ' ')); rode '$0 stop'"
        return 1
    fi
    if pgrep -x tdl >/dev/null 2>&1; then
        echo "erro: já existe um tdl rodando; finalize antes de iniciar o worker"
        return 1
    fi
    if [ ! -f "$BASE/$WORKER" ]; then
        echo "erro: $BASE/$WORKER não encontrado"
        return 1
    fi

    mkdir -p "$BASE/tmp"
    tmux new-session -d -s "$SESSION" \
        "cd \"$BASE\" && set -a && . \"$ENV_FILE\" && set +a && TMPDIR=\"$BASE/tmp\" exec $PYTHON -u $WORKER >> forward-run.log 2>&1"
    sleep 2
    if session_running; then
        echo "iniciado (tmux $SESSION)"
    else
        echo "falhou ao iniciar; últimas linhas:"
        tail -n 5 "$BASE/forward-run.log" 2>/dev/null
        return 1
    fi
}

dry_run() {
    if have_systemd && unit_active; then
        echo "erro: pare o worker antes do dry-run (systemd ativo)"
        return 1
    fi
    if session_running || [ -n "$(worker_pids)" ] || pgrep -x tdl >/dev/null 2>&1; then
        echo "erro: pare o worker antes do dry-run"
        return 1
    fi
    python3 "$BASE/scripts/forward_blocks.py" --dry-run
}

stop_worker() {
    local tdl_pid worker_pid
    tdl_pid=$(pgrep -x tdl | head -1)
    worker_pid=$(worker_pids)

    if ! unit_active && ! session_running && [ -z "$worker_pid" ] && [ -z "$tdl_pid" ]; then
        echo "não está rodando"
        rm -f "$PID_FILE" "$BASE/pause" "$BASE/paused"
        return 0
    fi

    if have_systemd && unit_active; then
        echo "parando; aguardando o bloco atual terminar (até 2h)..."
        systemctl --user stop "$UNIT"
        sleep 1
        tmux kill-session -t "$SESSION" 2>/dev/null || true
        rm -f "$PID_FILE" "$BASE/pause" "$BASE/paused"
        echo "parado (systemd $UNIT)"
        return 0
    fi

    tmux kill-session -t "$SESSION" 2>/dev/null || true
    rm -f "$PID_FILE" "$BASE/pause" "$BASE/paused"

    if [ -n "$tdl_pid" ] && kill -0 "$tdl_pid" 2>/dev/null; then
        kill "$tdl_pid" 2>/dev/null || true
    fi

    local i
    for i in $(seq 1 30); do
        [ -z "$(worker_pids)" ] && ! pgrep -x tdl >/dev/null 2>&1 && break
        sleep 1
    done

    if pgrep -x tdl >/dev/null 2>&1; then
        pkill -TERM -x tdl 2>/dev/null || true
        sleep 5
    fi
    if pgrep -x tdl >/dev/null 2>&1; then
        echo "forçando término do tdl (SIGKILL)"
        pkill -KILL -x tdl 2>/dev/null || true
    fi

    echo "parado; a parte em andamento (se havia) será refeita na retomada"
}

api() {
    local method="$1"
    shift
    curl -s --max-time 30 \
        "https://api.telegram.org/bot$(tr -d '\r\n' < "$TOKEN_FILE")/$method" "$@"
}

require_ids() {
    if [ -z "$RAW_CHAT_ID" ] || [ -z "$CHAT_ID" ]; then
        echo "erro: defina TGCLONE_RAW_CHAT_ID e TGCLONE_CHAT_ID em $ENV_FILE"
        return 1
    fi
}

pause_worker() {
    if ! session_running && [ -z "$(worker_pids)" ]; then
        echo "worker não está rodando"
        return 1
    fi
    touch "$BASE/pause"
    echo "pausa solicitada; aguardando o bloco atual terminar..."
    local i
    for i in $(seq 1 720); do
        if [ -f "$BASE/paused" ] && ! pgrep -x tdl >/dev/null 2>&1; then
            echo "worker pausado"
            return 0
        fi
        sleep 5
    done
    echo "timeout aguardando a pausa; o bloco atual pode ser grande"
    return 1
}

resume_worker() {
    rm -f "$BASE/pause" "$BASE/paused"
    echo "worker retomado"
}

verify_topic() {
    local sid="${1:-}"
    if ! [[ "$sid" =~ ^[0-9]+$ ]]; then
        echo "erro: informe o sid numérico (ex.: 16347)"
        return 1
    fi
    if ! jq -e --arg s "$sid" 'has($s)' "$BASE/dest-topics.json" >/dev/null 2>&1; then
        echo "erro: sid $sid não existe em $BASE/dest-topics.json"
        return 1
    fi
    if [ ! -s "$TOKEN_FILE" ]; then
        echo "erro: token do bot ausente em $TOKEN_FILE"
        return 1
    fi
    require_ids || return 1

    local thread title paused=0
    thread=$(jq -r --arg s "$sid" '.[$s].thread_id' "$BASE/dest-topics.json")
    title=$(jq -r --arg s "$sid" '.[$s].title' "$BASE/dest-topics.json")
    echo "verificando sid=$sid thread=$thread: $title"

    if session_running || [ -n "$(worker_pids)" ]; then
        if ! pause_worker; then
            return 1
        fi
        paused=1
    fi

    mkdir -p "$BASE/tmp"
    local out
    out=$(mktemp "$BASE/tmp/verify-XXXXXX.json")
    if ! tdl chat export -c "$RAW_CHAT_ID" --topic "$thread" --all --raw -o "$out" >/dev/null 2>&1; then
        echo "erro: falha ao exportar o tópico do destino"
        rm -f "$out"
        [ "$paused" -eq 1 ] && resume_worker
        return 1
    fi

    python3 "$BASE/scripts/verify_topic.py" "$sid" "$out"
    local rc=$?
    rm -f "$out"
    [ "$paused" -eq 1 ] && resume_worker
    if [ "$rc" -eq 0 ]; then
        echo "nada a fazer"
    else
        echo "sugestão: ./tgclone.sh reset-topic $sid"
    fi
    return "$rc"
}

repair_topic() {
    local sid="" assume_yes=0 paused=0
    while [ $# -gt 0 ]; do
        case "$1" in
        -y | --yes) assume_yes=1 ;;
        -h | --help)
            echo "uso: $0 repair-topic <sid> [-y]"
            return 0
            ;;
        *)
            if [ -z "$sid" ]; then sid="$1"; else echo "argumento inválido: $1"; return 1; fi
            ;;
        esac
        shift
    done

    if ! [[ "$sid" =~ ^[0-9]+$ ]]; then
        echo "erro: informe o sid numérico (ex.: 16347)"
        return 1
    fi
    if ! jq -e --arg s "$sid" 'has($s)' "$BASE/dest-topics.json" >/dev/null 2>&1; then
        echo "erro: sid $sid não existe em $BASE/dest-topics.json"
        return 1
    fi
    if [ ! -s "$TOKEN_FILE" ]; then
        echo "erro: token do bot ausente em $TOKEN_FILE"
        return 1
    fi
    require_ids || return 1
    if [ ! -f "$BASE/signatures.json" ]; then
        echo "erro: signatures.json ausente; rode './tgclone.sh verify-topic $sid' antes"
        return 1
    fi

    local thread title
    thread=$(jq -r --arg s "$sid" '.[$s].thread_id' "$BASE/dest-topics.json")
    title=$(jq -r --arg s "$sid" '.[$s].title' "$BASE/dest-topics.json")

    if session_running || [ -n "$(worker_pids)" ]; then
        if ! pause_worker; then
            return 1
        fi
        paused=1
    fi

    mkdir -p "$BASE/tmp"
    local out analysis rc
    out=$(mktemp "$BASE/tmp/repair-XXXXXX.json")
    if ! tdl chat export -c "$RAW_CHAT_ID" --topic "$thread" --all --raw -o "$out" >/dev/null 2>&1; then
        echo "erro: falha ao exportar o tópico do destino"
        rm -f "$out"
        [ "$paused" -eq 1 ] && resume_worker
        return 1
    fi

    echo "analisando sid=$sid thread=$thread: $title"
    analysis=$(python3 "$BASE/scripts/apply_repair.py" "$sid" "$out" --analyze)
    rc=$?
    echo "$analysis"
    if [ "$rc" -eq 3 ]; then
        echo "tópico ainda não concluído; nada a reparar"
        rm -f "$out"
        [ "$paused" -eq 1 ] && resume_worker
        return 3
    fi
    if [ "$rc" -ne 0 ] && [ "$rc" -ne 2 ]; then
        echo "erro na análise"
        rm -f "$out"
        [ "$paused" -eq 1 ] && resume_worker
        return 1
    fi

    local missing extra
    missing=$(sed -n 's/.*faltando=\([0-9]*\).*/\1/p' <<<"$analysis" | head -1)
    extra=$(sed -n 's/.*extra=\([0-9]*\).*/\1/p' <<<"$analysis" | head -1)
    missing=${missing:-0}
    extra=${extra:-0}

    if [ "$missing" -eq 0 ] && [ "$extra" -eq 0 ]; then
        echo "nada a reparar"
        rm -f "$out"
        [ "$paused" -eq 1 ] && resume_worker
        return 0
    fi

    if [ "$assume_yes" -ne 1 ]; then
        local ans
        read -r -p "apagar $extra duplicada(s) e reenviar $missing faltante(s)? [s/N] " ans
        case "$ans" in
        s | S | y | Y | sim | SIM) ;;
        *)
            echo "cancelado"
            rm -f "$out"
            [ "$paused" -eq 1 ] && resume_worker
            return 0
            ;;
        esac
    fi

    python3 "$BASE/scripts/apply_repair.py" "$sid" "$out" --apply
    rm -f "$out"

    echo "reconferindo..."
    local out2
    out2=$(mktemp "$BASE/tmp/verify-XXXXXX.json")
    if tdl chat export -c "$RAW_CHAT_ID" --topic "$thread" --all --raw -o "$out2" >/dev/null 2>&1; then
        python3 "$BASE/scripts/verify_topic.py" "$sid" "$out2"
    fi
    rm -f "$out2"
    [ "$paused" -eq 1 ] && resume_worker
}

deep_verify() {
    local sid="" assume_yes=0 max_mb=200 limit=5 all=0
    while [ $# -gt 0 ]; do
        case "$1" in
        -y | --yes) assume_yes=1 ;;
        --max-mb)
            shift
            max_mb="${1:-200}"
            ;;
        --limit)
            shift
            limit="${1:-5}"
            ;;
        --all) all=1 ;;
        -h | --help)
            echo "uso: $0 deep-verify <sid> [--max-mb N] [--limit N] [--all] [-y]"
            return 0
            ;;
        *)
            if [ -z "$sid" ]; then sid="$1"; else echo "argumento inválido: $1"; return 1; fi
            ;;
        esac
        shift
    done

    if ! [[ "$sid" =~ ^[0-9]+$ ]]; then
        echo "erro: informe o sid numérico (ex.: 16347)"
        return 1
    fi
    if ! jq -e --arg s "$sid" 'has($s)' "$BASE/dest-topics.json" >/dev/null 2>&1; then
        echo "erro: sid $sid não existe em $BASE/dest-topics.json"
        return 1
    fi
    if [ ! -f "$BASE/signatures.json" ]; then
        echo "erro: signatures.json ausente; rode './tgclone.sh verify-topic $sid' antes"
        return 1
    fi
    require_ids || return 1

    local thread title
    thread=$(jq -r --arg s "$sid" '.[$s].thread_id' "$BASE/dest-topics.json")
    title=$(jq -r --arg s "$sid" '.[$s].title' "$BASE/dest-topics.json")

    local paused=0
    if session_running || [ -n "$(worker_pids)" ]; then
        if ! pause_worker; then
            return 1
        fi
        paused=1
    fi

    mkdir -p "$BASE/tmp"
    local out
    out=$(mktemp "$BASE/tmp/deep-XXXXXX.json")
    if ! tdl chat export -c "$RAW_CHAT_ID" --topic "$thread" --all --raw -o "$out" >/dev/null 2>&1; then
        echo "erro: falha ao exportar o tópico do destino"
        rm -f "$out"
        [ "$paused" -eq 1 ] && resume_worker
        return 1
    fi

    local -a extra=()
    [ "$all" -eq 1 ] && extra+=(--all)

    echo "planejando deep-verify sid=$sid: $title"
    local plan rc files
    plan=$(python3 "$BASE/scripts/deep_verify.py" --sid "$sid" --dest "$out" \
        --max-mb "$max_mb" --limit "$limit" "${extra[@]}" --plan)
    rc=$?
    echo "$plan"
    if [ "$rc" -ne 0 ]; then
        echo "nada a verificar (código $rc)"
        rm -f "$out"
        [ "$paused" -eq 1 ] && resume_worker
        return "$rc"
    fi

    files=$(sed -n 's/^arquivos=\([0-9]*\).*/\1/p' <<<"$plan" | head -1)
    if [ "${files:-0}" -eq 0 ]; then
        echo "nenhum arquivo elegível (max-mb=$max_mb)"
        rm -f "$out"
        [ "$paused" -eq 1 ] && resume_worker
        return 0
    fi

    if [ "$assume_yes" -ne 1 ]; then
        local ans
        read -r -p "baixar e comparar $files arquivo(s) (origem + destino)? [s/N] " ans
        case "$ans" in
        s | S | y | Y | sim | SIM) ;;
        *)
            echo "cancelado"
            rm -f "$out"
            [ "$paused" -eq 1 ] && resume_worker
            return 0
            ;;
        esac
    fi

    python3 "$BASE/scripts/deep_verify.py" --sid "$sid" --dest "$out" \
        --max-mb "$max_mb" --limit "$limit" "${extra[@]}" --apply
    rc=$?
    rm -f "$out"
    [ "$paused" -eq 1 ] && resume_worker
    return "$rc"
}

reset_topic() {
    local sid="" assume_yes=0 no_restart=0
    while [ $# -gt 0 ]; do
        case "$1" in
        -y | --yes) assume_yes=1 ;;
        --no-restart) no_restart=1 ;;
        -h | --help)
            echo "uso: $0 reset-topic <sid> [-y] [--no-restart]"
            return 0
            ;;
        *)
            if [ -z "$sid" ]; then sid="$1"; else echo "argumento inválido: $1"; return 1; fi
            ;;
        esac
        shift
    done

    if ! [[ "$sid" =~ ^[0-9]+$ ]]; then
        echo "erro: informe o sid numérico (ex.: 16347)"
        return 1
    fi
    if ! jq -e --arg s "$sid" 'has($s)' "$BASE/dest-topics.json" >/dev/null 2>&1; then
        echo "erro: sid $sid não existe em $BASE/dest-topics.json"
        return 1
    fi
    if [ ! -s "$TOKEN_FILE" ]; then
        echo "erro: token do bot ausente em $TOKEN_FILE"
        return 1
    fi
    require_ids || return 1

    local thread title info
    thread=$(jq -r --arg s "$sid" '.[$s].thread_id' "$BASE/dest-topics.json")
    title=$(jq -r --arg s "$sid" '.[$s].title' "$BASE/dest-topics.json")
    info=$(jq -r --argjson s "$sid" \
        '[.[] | select(.sid == $s)] | "\(length) parte(s), \(([.[].count] | add) // 0) msgs, \(([.[].bytes] | add) // 0) bytes"' \
        "$BASE/parts2-manifest.json" 2>/dev/null || echo "sem manifesto")

    echo "tópico: $title"
    echo "sid:    $sid (thread atual $thread)"
    echo "clonar: $info"
    echo "aviso:  o worker será parado; o bloco em andamento pode ser refeito"

    if [ "$assume_yes" -ne 1 ]; then
        local ans
        read -r -p "apagar e recriar o tópico e refazer TODOS os blocos dele? [s/N] " ans
        case "$ans" in
        s | S | y | Y | sim | SIM) ;;
        *)
            echo "cancelado"
            return 0
            ;;
        esac
    fi

    local was_running=0 paused=0
    if session_running || [ -n "$(worker_pids)" ]; then
        was_running=1
        if pause_worker; then
            paused=1
        else
            stop_worker
        fi
    fi

    local resp desc
    resp=$(api deleteForumTopic \
        --data-urlencode "chat_id=$CHAT_ID" \
        --data-urlencode "message_thread_id=$thread")
    if jq -e '.ok == true' <<<"$resp" >/dev/null 2>&1; then
        echo "tópico antigo ($thread) apagado"
    else
        desc=$(jq -r '.description // "erro desconhecido"' <<<"$resp" 2>/dev/null || echo "resposta inválida")
        echo "aviso: delete falhou ($desc); tentando recriar mesmo assim"
    fi

    resp=$(api createForumTopic \
        --data-urlencode "chat_id=$CHAT_ID" \
        --data-urlencode "name=$title")
    if ! jq -e '.ok == true' <<<"$resp" >/dev/null 2>&1; then
        desc=$(jq -r '.description // "erro desconhecido"' <<<"$resp" 2>/dev/null || echo "resposta inválida")
        echo "erro: create falhou ($desc); mapping mantido em $thread"
        if [ "$paused" -eq 1 ]; then
            resume_worker
        elif [ "$was_running" -eq 1 ] && [ "$no_restart" -eq 0 ]; then
            start_worker
        fi
        return 1
    fi

    local new_thread
    new_thread=$(jq -r '.result.message_thread_id' <<<"$resp")
    echo "tópico novo: $new_thread"

    jq --arg s "$sid" --argjson t "$new_thread" '.[$s].thread_id = $t' \
        "$BASE/dest-topics.json" >"$BASE/dest-topics.json.tmp" &&
        mv "$BASE/dest-topics.json.tmp" "$BASE/dest-topics.json"

    local removed=0
    if [ -f "$BASE/forward-state.json" ]; then
        removed=$(jq --arg p "$sid:" '[keys[] | select(startswith($p))] | length' "$BASE/forward-state.json")
        jq --arg p "$sid:" 'with_entries(select((.key | startswith($p)) | not))' \
            "$BASE/forward-state.json" >"$BASE/forward-state.json.tmp" &&
            mv "$BASE/forward-state.json.tmp" "$BASE/forward-state.json"
    fi
    echo "estado removido: $removed bloco(s)"

    if [ "$paused" -eq 1 ]; then
        resume_worker
    elif [ "$was_running" -eq 1 ] && [ "$no_restart" -eq 0 ]; then
        start_worker
    fi
}

doctor() {
    local fails=0 warns=0
    _ok() { printf '[ok]   %s\n' "$1"; }
    _warn() { printf '[warn] %s\n' "$1"; warns=$((warns + 1)); }
    _fail() { printf '[fail] %s\n' "$1"; fails=$((fails + 1)); }

    echo "== dependências =="
    if command -v tdl >/dev/null 2>&1; then
        _ok "tdl: $(tdl version 2>/dev/null | head -1)"
    else
        _fail "tdl não encontrado no PATH"
    fi
    if command -v python3 >/dev/null 2>&1; then
        _ok "python3: $(python3 -V 2>&1)"
    else
        _fail "python3 ausente"
    fi
    local bin
    for bin in jq curl; do
        command -v "$bin" >/dev/null 2>&1 && _ok "$bin ok" || _fail "$bin ausente"
    done

    echo "== configuração =="
    if [ -f "$ENV_FILE" ]; then
        local mode
        mode=$(stat -c %a "$ENV_FILE" 2>/dev/null)
        [ "$mode" = "600" ] && _ok "env modo 600" || _warn "env modo $mode (recomendado 600)"
        if [ -n "$CHAT_ID" ] && [ -n "$RAW_CHAT_ID" ]; then
            _ok "ids do destino configurados"
        else
            _fail "TGCLONE_CHAT_ID/TGCLONE_RAW_CHAT_ID vazios em $ENV_FILE"
        fi
    else
        _fail "env ausente: $ENV_FILE"
    fi
    if [ -s "$TOKEN_FILE" ]; then
        local tmode
        tmode=$(stat -c %a "$TOKEN_FILE" 2>/dev/null)
        [ "$tmode" = "600" ] && _ok "token modo 600" || _warn "token modo $tmode (recomendado 600)"
    else
        _fail "token do bot ausente: $TOKEN_FILE"
    fi

    if [ -s "$TOKEN_FILE" ]; then
        local me
        me=$(api getMe 2>/dev/null)
        if jq -e '.ok == true' <<<"$me" >/dev/null 2>&1; then
            _ok "bot: @$(jq -r '.result.username' <<<"$me")"
            if [ -n "$CHAT_ID" ]; then
                local chat
                chat=$(api getChat --data-urlencode "chat_id=$CHAT_ID" 2>/dev/null)
                if jq -e '.ok == true and .result.is_forum == true' <<<"$chat" >/dev/null 2>&1; then
                    _ok "destino: $(jq -r '.result.title' <<<"$chat") (fórum)"
                else
                    _fail "getChat do destino falhou ou não é fórum"
                fi
                local member status
                member=$(api getChatMember \
                    --data-urlencode "chat_id=$CHAT_ID" \
                    --data-urlencode "user_id=$(jq -r '.result.id' <<<"$me")" 2>/dev/null)
                status=$(jq -r '.result.status // ""' <<<"$member" 2>/dev/null)
                if [ "$status" = "creator" ]; then
                    _ok "bot é criador do destino"
                elif [ "$status" = "administrator" ]; then
                    if jq -e '.result.can_manage_topics == true' <<<"$member" >/dev/null 2>&1; then
                        _ok "bot pode gerenciar tópicos"
                    else
                        _fail "bot sem can_manage_topics"
                    fi
                    if jq -e '.result.can_delete_messages == true' <<<"$member" >/dev/null 2>&1; then
                        _ok "bot pode apagar mensagens"
                    else
                        _warn "bot sem can_delete_messages (repair não apaga duplicadas)"
                    fi
                else
                    _fail "bot não é administrador do destino"
                fi
            fi
        else
            _fail "getMe falhou (token inválido?)"
        fi
    fi

    echo "== dados =="
    local f
    for f in parts2-manifest.json dest-topics.json forward-state.json signatures.json; do
        [ -f "$BASE/$f" ] && _ok "$f" || _warn "$f ausente"
    done
    if [ -f "$BASE/parts2-manifest.json" ]; then
        local total done failed semmax
        total=$(jq 'length' "$BASE/parts2-manifest.json" 2>/dev/null || echo 0)
        done=$(jq '[.[] | select(.status == "done")] | length' "$BASE/forward-state.json" 2>/dev/null || echo 0)
        failed=$(jq '[.[] | select(.status == "failed")] | length' "$BASE/forward-state.json" 2>/dev/null || echo 0)
        semmax=$(jq '[.[] | select(.max_bytes == null)] | length' "$BASE/parts2-manifest.json" 2>/dev/null || echo 0)
        _ok "blocos: $done/$total concluídos, $failed falhas"
        [ "${semmax:-0}" -gt 0 ] && _warn "manifesto sem max_bytes; rode scripts/add_max_bytes.py"
    fi
    if [ -e "$HOME/.tdl/data/default" ]; then
        _ok "sessão tdl presente"
    else
        _warn "sessão tdl ausente (rode tdl login -T qr)"
    fi

    echo "== recursos =="
    local avail shm mem
    avail=$(df -Pk "$BASE" | awk 'NR==2 {print $4}')
    if [ "${avail:-0}" -gt 5242880 ]; then
        _ok "disco: $(( ${avail:-0} / 1024 / 1024 )) GiB livres"
    else
        _warn "disco: $(( ${avail:-0} / 1024 / 1024 )) GiB livres"
    fi
    shm=$(df -Pk /dev/shm | awk 'NR==2 {print $4}')
    [ "${shm:-0}" -gt 204800 ] && _ok "shm: $(( ${shm:-0} / 1024 )) MiB livres" || _warn "shm baixo"
    mem=$(awk '/MemAvailable/ {print int($2 / 1024)}' /proc/meminfo)
    [ "${mem:-0}" -gt 1536 ] && _ok "RAM: ${mem} MiB disponíveis" || _warn "RAM: ${mem} MiB"

    echo "== execução =="
    if have_systemd; then
        local en act ling
        en=$(systemctl --user is-enabled "$UNIT" 2>/dev/null || true)
        act=$(systemctl --user is-active "$UNIT" 2>/dev/null || true)
        ling=$(loginctl show-user "$USER" -p Linger --value 2>/dev/null || true)
        [ "$en" = "enabled" ] && _ok "systemd habilitado" || _warn "systemd não habilitado"
        [ "$act" = "active" ] && _ok "worker ativo (systemd)" || _warn "worker parado"
        [ "$ling" = "yes" ] && _ok "linger habilitado (boot)" || _warn "linger desabilitado"
    else
        _warn "unit systemd não instalada (modo tmux)"
    fi
    if (flock -n 9) 9>"$BASE/worker.lock" 2>/dev/null; then
        _ok "lock livre"
    else
        _ok "lock em uso (worker ativo)"
    fi
    if pgrep -x tdl >/dev/null 2>&1; then
        _warn "há tdl em execução; checagens de login não foram feitas"
    fi

    echo
    if [ "$fails" -gt 0 ]; then
        echo "resultado: $fails falha(s), $warns aviso(s)"
        return 1
    fi
    echo "resultado: ok ($warns aviso(s))"
    return 0
}

install_worker() {
    local start_it=0 force=0 dry=0
    while [ $# -gt 0 ]; do
        case "$1" in
        --start) start_it=1 ;;
        --force) force=1 ;;
        --dry-run) dry=1 ;;
        -h | --help)
            echo "uso: $0 install [--start] [--force] [--dry-run]"
            return 0
            ;;
        *)
            echo "argumento inválido: $1"
            return 1
            ;;
        esac
        shift
    done

    local bin
    for bin in tdl python3 jq curl; do
        command -v "$bin" >/dev/null 2>&1 || { echo "erro: $bin ausente no PATH"; return 1; }
    done

    mkdir -p "$HOME/.config/tgclone"
    chmod 700 "$HOME/.config/tgclone"

    if [ ! -f "$ENV_FILE" ] || [ "$force" -eq 1 ]; then
        if [ "$dry" -eq 1 ]; then
            echo "[dry] criaria $ENV_FILE (source, dest, chat, raw)"
        else
            local src dest chat
            read -r -p "TGCLONE_SOURCE_ID (origem, sem -100): " src
            read -r -p "TGCLONE_DEST_ID (destino, sem -100): " dest
            read -r -p "TGCLONE_CHAT_ID (destino, -100...): " chat
            [[ "$src" =~ ^[0-9]+$ ]] || { echo "erro: source inválido"; return 1; }
            [[ "$dest" =~ ^[0-9]+$ ]] || { echo "erro: dest inválido"; return 1; }
            [[ "$chat" =~ ^-100[0-9]+$ ]] || { echo "erro: chat deve começar com -100"; return 1; }
            cat >"$ENV_FILE" <<EOF
TGCLONE_SOURCE_ID=$src
TGCLONE_DEST_ID=$dest
TGCLONE_CHAT_ID=$chat
TGCLONE_RAW_CHAT_ID=$dest
EOF
            chmod 600 "$ENV_FILE"
            set -a
            # shellcheck disable=SC1090
            . "$ENV_FILE"
            set +a
            CHAT_ID="${TGCLONE_CHAT_ID:-}"
            RAW_CHAT_ID="${TGCLONE_RAW_CHAT_ID:-}"
            echo "env criado: $ENV_FILE"
        fi
    else
        echo "env existente: $ENV_FILE"
    fi

    if [ ! -s "$TOKEN_FILE" ] || [ "$force" -eq 1 ]; then
        if [ "$dry" -eq 1 ]; then
            echo "[dry] pediria o token do bot e salvaria em $TOKEN_FILE"
        else
            local token
            read -rs -p "Bot token: " token
            echo
            [ -n "$token" ] || { echo "erro: token vazio"; return 1; }
            printf '%s' "$token" >"$TOKEN_FILE"
            chmod 600 "$TOKEN_FILE"
            echo "token salvo: $TOKEN_FILE"
        fi
    else
        echo "token existente: $TOKEN_FILE"
    fi

    if [ "$dry" -eq 1 ]; then
        echo "[dry] validaria bot/destino e escreveria ~/.config/systemd/user/$UNIT"
        echo "[dry] daemon-reload, enable e linger"
        [ "$start_it" -eq 1 ] && echo "[dry] iniciaria o worker"
        return 0
    fi

    require_ids || return 1

    local me chat_json member
    me=$(api getMe 2>/dev/null)
    if ! jq -e '.ok == true' <<<"$me" >/dev/null 2>&1; then
        echo "erro: token inválido (getMe)"
        return 1
    fi
    chat_json=$(api getChat --data-urlencode "chat_id=$CHAT_ID" 2>/dev/null)
    if ! jq -e '.ok == true and .result.is_forum == true' <<<"$chat_json" >/dev/null 2>&1; then
        echo "erro: destino não é um fórum (tópicos habilitados)"
        return 1
    fi
    member=$(api getChatMember \
        --data-urlencode "chat_id=$CHAT_ID" \
        --data-urlencode "user_id=$(jq -r '.result.id' <<<"$me")" 2>/dev/null)
    if ! jq -e '(.result.status == "creator") or (.result.status == "administrator" and .result.can_manage_topics == true)' <<<"$member" >/dev/null 2>&1; then
        echo "erro: bot precisa ser admin com can_manage_topics"
        return 1
    fi

    local unit_dir="$HOME/.config/systemd/user"
    mkdir -p "$unit_dir"
    sed -e "s#%h/Projects/tg-clone#$BASE#g" \
        -e "s#/usr/bin/python3#$(command -v python3)#g" \
        "$BASE/scripts/tgclone.service" >"$unit_dir/$UNIT"
    chmod 644 "$unit_dir/$UNIT"

    systemctl --user daemon-reload
    systemctl --user enable "$UNIT" >/dev/null 2>&1
    loginctl enable-linger "$USER" 2>/dev/null || echo "aviso: habilite o linger manualmente"
    echo "unit instalada: $unit_dir/$UNIT"

    if [ "$start_it" -eq 1 ]; then
        start_worker
    fi
}

bootstrap() {
    local force=0 start_it=0 skip_export=0
    while [ $# -gt 0 ]; do
        case "$1" in
        --force) force=1 ;;
        --start) start_it=1 ;;
        --skip-export) skip_export=1 ;;
        -h | --help)
            echo "uso: $0 bootstrap [--start] [--force] [--skip-export]"
            return 0
            ;;
        *)
            echo "argumento inválido: $1"
            return 1
            ;;
        esac
        shift
    done

    if [ ! -f "$ENV_FILE" ]; then
        echo "erro: rode './tgclone.sh install' antes"
        return 1
    fi
    if [ -z "${TGCLONE_SOURCE_ID:-}" ]; then
        echo "erro: TGCLONE_SOURCE_ID vazio em $ENV_FILE"
        return 1
    fi

    local all_ready=1
    for f in full-raw.json source-topics.json signatures.json parts2-manifest.json topics-manifest.json dest-topics.json; do
        [ -f "$BASE/$f" ] || all_ready=0
    done
    if [ "$force" -eq 0 ] && [ "$all_ready" -eq 1 ]; then
        echo "bootstrap: tudo pronto"
        return 0
    fi

    local was_running=0
    if have_systemd && unit_active; then
        was_running=1
        stop_worker
    elif session_running || [ -n "$(worker_pids)" ]; then
        was_running=1
        stop_worker
    fi

    local rc=0
    if [ ! -f "$BASE/full-raw.json" ] || [ "$force" -eq 1 ]; then
        if [ "$skip_export" -eq 1 ]; then
            echo "export: pulado"
        else
            echo "export: tdl chat export (pode levar ~10 min)"
            tdl chat export -c "$TGCLONE_SOURCE_ID" --all --raw -o "$BASE/full-raw.json" || rc=1
        fi
    fi

    if [ "$rc" -eq 0 ] && { [ ! -f "$BASE/source-topics.json" ] || [ "$force" -eq 1 ]; }; then
        echo "tópicos da origem: coletando"
        tdl chat ls -o json >"$BASE/chats.json" || rc=1
        if [ "$rc" -eq 0 ]; then
            jq --argjson sid "$TGCLONE_SOURCE_ID" \
                '[.[] | select(.id == $sid)][0].topics // []' \
                "$BASE/chats.json" >"$BASE/source-topics.json"
            if [ "$(jq 'length' "$BASE/source-topics.json")" -eq 0 ]; then
                echo "erro: origem sem tópicos (fórum) — não suportado"
                rc=1
            fi
        fi
    fi

    if [ "$rc" -eq 0 ] && { [ ! -f "$BASE/signatures.json" ] || [ "$force" -eq 1 ]; }; then
        echo "assinaturas: gerando"
        python3 "$BASE/scripts/build_signatures.py" || rc=1
    fi

    if [ "$rc" -eq 0 ] && { [ ! -f "$BASE/parts2-manifest.json" ] || [ "$force" -eq 1 ]; }; then
        echo "blocos: separando"
        python3 "$BASE/scripts/build_parts.py" || rc=1
    fi

    if [ "$rc" -eq 0 ] && [ -f "$BASE/parts2-manifest.json" ]; then
        if [ "$(jq '[.[] | select(.max_bytes != null)] | length' "$BASE/parts2-manifest.json")" -eq 0 ]; then
            echo "max_bytes: calculando"
            python3 "$BASE/scripts/add_max_bytes.py" || rc=1
        fi
    fi

    if [ "$rc" -eq 0 ] && { [ ! -f "$BASE/topics-manifest.json" ] || [ "$force" -eq 1 ]; }; then
        echo "tópicos do destino: montando manifesto"
        python3 "$BASE/scripts/build_topics_manifest.py" || rc=1
    fi

    if [ "$rc" -eq 0 ] && { [ ! -f "$BASE/dest-topics.json" ] || [ "$force" -eq 1 ]; }; then
        echo "tópicos do destino: criando via bot"
        python3 "$BASE/scripts/create_topics.py" || rc=1
    fi

    if [ "$was_running" -eq 1 ] || [ "$start_it" -eq 1 ]; then
        start_worker
    fi

    if [ "$rc" -ne 0 ]; then
        echo "bootstrap falhou"
        return 1
    fi
    echo "bootstrap concluído"
}

case "${1:-}" in
status)
    status "${2:-}"
    ;;
doctor)
    doctor
    ;;
install)
    shift
    install_worker "$@"
    ;;
bootstrap)
    shift
    bootstrap "$@"
    ;;
start)
    if [ "${2:-}" = "--dry-run" ]; then
        dry_run
    else
        start_worker
    fi
    ;;
stop)
    stop_worker
    ;;
restart)
    stop_worker
    start_worker
    ;;
reset-topic)
    shift
    reset_topic "$@"
    ;;
verify-topic)
    shift
    verify_topic "$@"
    ;;
repair-topic)
    shift
    repair_topic "$@"
    ;;
deep-verify)
    shift
    deep_verify "$@"
    ;;
tui)
    exec python3 "$BASE/scripts/tui.py"
    ;;
pause)
    pause_worker
    ;;
resume)
    resume_worker
    ;;
logs)
    tail -n "${2:-20}" -f "$BASE/forward-run.log"
    ;;
*)
    cat <<EOF
uso: $0 {status|doctor|install|bootstrap|start|stop|restart|pause|resume|reset-topic|verify-topic|repair-topic|deep-verify|tui|logs [n]}

  status [--json] mostra worker, progresso e parte atual
  doctor    valida dependências, config, bot, arquivos, disco e systemd
  install   valida deps, cria env/token 600, grava o unit e habilita
  bootstrap prepara export, assinaturas, blocos e tópicos (idempotente)
  start     inicia o worker (systemd ou tmux); --dry-run simula um bloco
  stop      encerra o worker e o tdl em andamento
  restart   stop + start
  pause     pausa o worker ao fim do bloco atual (sem interromper)
  resume    retoma o worker pausado
  reset-topic <sid> [-y] [--no-restart]
            apaga e recria o tópico do sid e refaz todos os blocos dele;
            -y pula a confirmação, --no-restart deixa o worker parado
  verify-topic <sid>
            compara o tópico do destino com os blocos da origem (texto,
            nome e tamanho do arquivo) e diz o que falta ou sobra (pausa)
  repair-topic <sid> [-y]
            apaga as duplicadas via bot e reenvia só as faltantes via tdl,
            sem refazer o tópico inteiro; -y pula a confirmação
  deep-verify <sid> [--max-mb N] [--limit N] [--all] [-y]
            baixa origem e destino e compara SHA-256; padrão 5 arquivos
            de até 200 MB, maiores primeiro
  tui       abre a interface de terminal (menu + status ao vivo)
  logs      acompanha o log (Ctrl+C para sair)

variáveis: TGCLONE_DIR (padrão ~/tg-clone), TGCLONE_SESSION (padrão tgclone),
           TGCLONE_CHAT_ID, TGCLONE_RAW_CHAT_ID, TGCLONE_BOT_TOKEN_FILE
EOF
    exit 1
    ;;
esac
