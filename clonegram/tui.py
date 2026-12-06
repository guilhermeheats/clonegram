#!/usr/bin/env python3
import curses
import json
import locale
import os
import queue
import subprocess
import sys
import threading
import time
from collections import deque

from . import deploy, paths, service, sizes, tuning
from .cli import collect_status

locale.setlocale(locale.LC_ALL, "")

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ACTION = [sys.executable, "-m", "clonegram"]
BASE = paths.BASE
MANIFEST = paths.MANIFEST
LOG = paths.LOG

ACTIONS = [
    ("Iniciar worker", "start"),
    ("Parar worker", "stop"),
    ("Pausar worker", "pause"),
    ("Retomar worker", "resume"),
    ("Serviço (systemd)", "service"),
    ("Escolher runtime / deploy", "deploy"),
    ("Bootstrap / blocos", "bootstrap"),
    ("Verificar tópico", "verify"),
    ("Reparar tópico", "repair"),
    ("Deep-verify (SHA-256)", "deep"),
    ("Resetar tópico", "reset"),
    ("Performance (upload)", "perf"),
    ("Ver log completo", "log"),
    ("Sair", "quit"),
]

TOTAL_PARTS = 0
TOTAL_BYTES = 0


def read_json(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def human(n):
    n = float(n or 0)
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if n < 1024 or unit == "TiB":
            return f"{n:.2f} {unit}"
        n /= 1024


def load_totals():
    global TOTAL_PARTS, TOTAL_BYTES
    m = read_json(MANIFEST) or []
    TOTAL_PARTS = len(m)
    TOTAL_BYTES = sum(p.get("bytes", 0) for p in m)


def get_status():
    st = collect_status()
    part = f"sid {st['sid']} parte {st['part']}" if st["sid"] else ""
    return {
        "running": st["running"],
        "paused": st.get("paused", False),
        "pid": st["pid"],
        "uptime": st["uptime"],
        "part": part,
        "tmp": {"ram": "RAM", "disk": "disco"}.get(st["tmp"], st["tmp"]),
        "done": st["done_parts"],
        "done_bytes": st["done_bytes"],
        "failed": st["failed_parts"],
        "tune": st.get("tune", ""),
        "tune_running": st.get("tune_running", ""),
        "tail": [st["last"]] if st["last"] else [],
    }


def cp(pair):
    try:
        return curses.color_pair(pair)
    except Exception:
        return 0


def screen_size(win):
    try:
        h, w = win.getmaxyx()
    except curses.error:
        return 0, 0
    return max(0, h), max(0, w)


def safe_addstr(win, y, x, text, attr=0):
    h, w = screen_size(win)
    if h == 0 or w == 0 or y < 0 or x < 0 or y >= h or x >= w:
        return False
    limit = (w - x - 1) if y == h - 1 else (w - x)
    if limit <= 0:
        return False
    try:
        win.addstr(y, x, text[:limit], attr)
        return True
    except curses.error:
        return False


def safe_addch(win, y, x, ch):
    h, w = screen_size(win)
    if y < 0 or x < 0 or y >= h or x >= w or (y == h - 1 and x == w - 1):
        return
    try:
        win.addch(y, x, ch)
    except curses.error:
        pass


def safe_hline(win, y, x, ch, n):
    h, w = screen_size(win)
    if n <= 0 or x < 0 or y < 0 or y >= h:
        return
    n = min(n, w - x - (1 if y == h - 1 else 0))
    if n <= 0:
        return
    try:
        win.hline(y, x, ch, n)
    except curses.error:
        pass


def safe_vline(win, y, x, ch, n):
    h, w = screen_size(win)
    if n <= 0 or x < 0 or x >= w or y < 0 or y >= h:
        return
    n = min(n, h - y)
    try:
        win.vline(y, x, ch, n)
    except curses.error:
        pass


def header(win, text):
    h, w = screen_size(win)
    if w <= 1:
        return
    safe_addstr(win, 0, 0, (" " + text).ljust(w - 1), curses.A_REVERSE)


def box(win, y, x, h, w, title):
    sh, sw = screen_size(win)
    if h < 2 or w < 4 or y < 0 or x < 0 or y + h > sh or x + w > sw:
        return
    color = cp(4)
    try:
        win.attron(color)
        safe_hline(win, y, x, curses.ACS_HLINE, w)
        safe_hline(win, y + h - 1, x, curses.ACS_HLINE, w)
        safe_vline(win, y, x, curses.ACS_VLINE, h)
        safe_vline(win, y, x + w - 1, curses.ACS_VLINE, h)
        safe_addch(win, y, x, curses.ACS_ULCORNER)
        safe_addch(win, y, x + w - 1, curses.ACS_URCORNER)
        safe_addch(win, y + h - 1, x, curses.ACS_LLCORNER)
        safe_addch(win, y + h - 1, x + w - 1, curses.ACS_LRCORNER)
        if title:
            safe_addstr(win, y, x + 2, f" {title} "[: w - 4])
    finally:
        try:
            win.attroff(color)
        except curses.error:
            pass


def layout(h, n_actions=None):
    n = len(ACTIONS) if n_actions is None else n_actions
    if h < 6:
        return {
            "mode": "min",
            "status": (1, 1),
            "actions": (0, 0),
            "log": (0, 0),
        }
    if h >= 16:
        status = (2, 9)
        actions_y = 11
        actions_h = max(3, min(n + 2, h - 1 - actions_y))
        log_y = actions_y + actions_h
        log_h = h - 1 - log_y
        if log_h < 5:
            log_h = 0
        return {
            "mode": "full",
            "status": status,
            "actions": (actions_y, actions_h),
            "log": (log_y, log_h),
        }
    lines = min(5, max(1, h - 6))
    actions_y = 1 + lines
    actions_h = max(3, h - 1 - actions_y)
    return {
        "mode": "compact",
        "status": (1, lines),
        "actions": (actions_y, actions_h),
        "log": (0, 0),
    }


def action_window(sel, visible, total):
    if visible <= 0 or total <= 0:
        return 0, 0
    visible = min(visible, total)
    start = min(max(0, sel - visible + 1), max(0, total - visible))
    return start, visible


def status_lines(st, w, full):
    if st["running"] and st["paused"]:
        status, attr = "PAUSADO", cp(3) | curses.A_BOLD
    elif st["running"]:
        status, attr = "RODANDO", cp(1) | curses.A_BOLD
    else:
        status, attr = "PARADO", cp(2) | curses.A_BOLD
    uptime = f"  ({st['uptime']})" if st.get("uptime") else ""
    worker = (f"Worker: {status}{uptime}", attr)

    pct = (st["done_bytes"] / TOTAL_BYTES * 100) if TOTAL_BYTES else 0
    if full and w >= 40:
        barw = max(10, w - 34)
        filled = int(pct / 100 * barw)
        bar = "#" * filled + "-" * (barw - filled)
        progress = (f"Progresso: [{bar}] {pct:5.2f}%", 0)
    elif w >= 40:
        progress = (f"Progresso: {pct:5.2f}% ({st['done']}/{TOTAL_PARTS})", 0)
    else:
        progress = (f"Progresso: {pct:5.2f}%", 0)

    failures = (f"Falhas: {st['failed']}", cp(2) if st["failed"] else cp(1))
    tune = st.get("tune")
    upload = ("", 0)
    if tune:
        running = st.get("tune_running")
        extra = f" (rodando {running})" if running and running != tune else ""
        upload = (f"Upload: {tune}{extra}", curses.A_DIM)

    part = st.get("part") or "-"
    tmp = f"  (temp: {st['tmp']})" if st.get("tmp") else ""
    part_line = (f"Parte atual: {part}{tmp}", 0)

    if full:
        if st.get("paused"):
            hint = ("worker pausado", cp(3))
        elif st.get("running"):
            hint = (
                "use 'Pausar' antes de inspecionar sem duplicar blocos",
                curses.A_DIM,
            )
        else:
            hint = ("worker parado", cp(3))
        return [
            worker,
            progress,
            (
                f"{st['done']}/{TOTAL_PARTS} blocos | "
                f"{human(st['done_bytes'])} / {human(TOTAL_BYTES)}",
                0,
            ),
            part_line,
            failures,
            hint,
            upload,
        ]

    lines = [worker, progress, failures, upload, part_line]
    return [(text, attr) for text, attr in lines if text]


def draw_main(win, st, sel):
    win.erase()
    h, w = screen_size(win)
    if h <= 0 or w <= 0:
        return
    header(win, "CloneGram — gerenciador do clone do Telegram")
    if h < 4:
        win.refresh()
        return

    spec = layout(h)
    sy, sh_ = spec["status"]
    if sh_ > 0:
        if spec["mode"] == "full":
            box(win, sy, 1, sh_, w - 2, "Status")
            for i, (text, attr) in enumerate(status_lines(st, w, True)[: sh_ - 2]):
                safe_addstr(win, sy + 1 + i, 3, text, attr)
        else:
            for i, (text, attr) in enumerate(status_lines(st, w, False)[:sh_]):
                safe_addstr(win, sy + i, 1, text, attr)

    ay, ah = spec["actions"]
    if ah >= 3:
        box(win, ay, 1, ah, w - 2, "Ações")
        start, visible = action_window(sel, ah - 2, len(ACTIONS))
        for i in range(visible):
            idx = start + i
            attr = curses.A_REVERSE if idx == sel else 0
            safe_addstr(win, ay + 1 + i, 3, f" {ACTIONS[idx][0]} ", attr)

    ly, lh = spec["log"]
    if lh >= 5:
        box(win, ly, 1, lh, w - 2, "Log")
        for i, line in enumerate(st["tail"][-(lh - 2) :]):
            safe_addstr(win, ly + 1 + i, 3, line, curses.A_DIM)

    safe_addstr(
        win,
        h - 1,
        0,
        " ↑↓/jk navega   Enter executa   r atualiza   q sai ",
        curses.A_REVERSE,
    )
    win.refresh()


def prompt_input(win, label):
    h, w = screen_size(win)
    if h < 3 or w < 8:
        return ""
    try:
        curses.echo()
        curses.curs_set(1)
        win.timeout(-1)
        safe_addstr(win, h - 2, 1, (label + " ")[: w - 2])
        try:
            win.clrtoeol()
        except curses.error:
            pass
        safe_addstr(win, h - 1, 1, "> ")
        try:
            win.clrtoeol()
        except curses.error:
            pass
        win.refresh()
        raw = win.getstr(h - 1, 3, max(1, min(40, w - 3)))
        return raw.decode("utf-8", "replace").strip()
    except Exception:
        return ""
    finally:
        try:
            curses.noecho()
            curses.curs_set(0)
            win.timeout(1000)
        except Exception:
            pass


def confirm(win, msg):
    return prompt_input(win, msg + " [s/N]").lower() in ("s", "sim", "y", "yes")


def choose(win, title, options):
    sel = 0
    win.timeout(-1)
    try:
        while True:
            win.erase()
            header(win, title)
            h, w = screen_size(win)
            for i, (_, label) in enumerate(options):
                y = 2 + i
                if y >= h - 1:
                    break
                text = f" {label} "[: max(0, w - 2)].ljust(max(0, w - 2))
                attr = curses.A_REVERSE if i == sel else 0
                safe_addstr(win, y, 0, text, attr)
            safe_addstr(win, h - 1, 0, " ↑↓ Enter   q cancela ", curses.A_REVERSE)
            win.refresh()
            ch = win.getch()
            if ch in (ord("q"), 27):
                return None
            if ch in (curses.KEY_UP, ord("k")):
                sel = (sel - 1) % len(options)
            elif ch in (curses.KEY_DOWN, ord("j")):
                sel = (sel + 1) % len(options)
            elif ch in (curses.KEY_ENTER, 10, 13):
                return options[sel][0]
    finally:
        win.timeout(1000)


def run_action(win, title, argv):
    win.timeout(200)
    try:
        proc = subprocess.Popen(
            ACTION + argv,
            cwd=REPO,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
        )
    except Exception as e:
        win.erase()
        header(win, title)
        h, w = screen_size(win)
        safe_addstr(win, 2, 2, f"erro ao executar: {e}")
        safe_addstr(win, h - 1, 0, " enter para voltar ", curses.A_REVERSE)
        win.timeout(-1)
        win.getch()
        win.timeout(1000)
        return

    q = queue.Queue()

    def reader():
        try:
            for line in proc.stdout:
                q.put(line.rstrip("\n"))
        finally:
            q.put(None)

    threading.Thread(target=reader, daemon=True).start()

    lines = deque(maxlen=500)
    started = time.time()
    canceled = False
    finished = False
    while not finished:
        try:
            while True:
                item = q.get_nowait()
                if item is None:
                    finished = True
                    break
                lines.append(item)
        except queue.Empty:
            pass
        if proc.poll() is not None:
            finished = True

        win.erase()
        header(win, title)
        h, w = screen_size(win)
        maxl = max(1, h - 4)
        for i, line in enumerate(list(lines)[-maxl:]):
            safe_addstr(win, 2 + i, 1, line)
        safe_addstr(
            win,
            h - 2,
            1,
            f"tempo: {int(time.time() - started)}s   (Ctrl+C cancela)",
        )
        safe_addstr(
            win,
            h - 1,
            0,
            " executando... " if proc.poll() is None else " enter para voltar ",
            curses.A_REVERSE,
        )
        win.refresh()
        ch = win.getch()
        if ch == curses.KEY_RESIZE:
            continue
        if ch == 3 and proc.poll() is None:
            proc.terminate()
            canceled = True

    try:
        proc.wait(timeout=3)
    except Exception:
        proc.kill()
    time.sleep(0.2)
    try:
        while True:
            item = q.get_nowait()
            if item is None:
                break
            lines.append(item)
    except queue.Empty:
        pass

    win.timeout(-1)
    win.erase()
    header(win, title)
    h, w = screen_size(win)
    maxl = max(1, h - 4)
    for i, line in enumerate(list(lines)[-maxl:]):
        safe_addstr(win, 2 + i, 1, line)
    msg = "cancelado" if canceled else f"concluído (exit {proc.returncode})"
    safe_addstr(win, h - 2, 1, msg)
    safe_addstr(win, h - 1, 0, " enter para voltar ", curses.A_REVERSE)
    win.refresh()
    win.getch()
    win.timeout(1000)


def current_log():
    if os.path.exists(LOG):
        return LOG
    try:
        logs = [
            os.path.join(paths.LOG_DIR, name)
            for name in os.listdir(paths.LOG_DIR)
            if name.endswith(".log")
        ]
    except OSError:
        return None
    return max(logs, key=os.path.getmtime) if logs else None


def pager(win):
    path = current_log()
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            lines = f.read().splitlines()[-3000:]
    except Exception:
        lines = ["sem log"]
    if not lines:
        lines = ["log vazio"]
    h, _ = screen_size(win)
    top = max(0, len(lines) - max(1, h - 2))
    win.timeout(-1)
    while True:
        h, w = screen_size(win)
        page = max(1, h - 2)
        top = min(top, max(0, len(lines) - page))
        win.erase()
        header(win, "log — ↑↓/PgUp/PgDn, q volta")
        for i, line in enumerate(lines[top : top + page]):
            safe_addstr(win, i + 1, 0, line)
        footer = f" {top + 1}-{min(top + page, len(lines))}/{len(lines)} "
        safe_addstr(win, h - 1, 0, footer, curses.A_REVERSE)
        win.refresh()
        ch = win.getch()
        if ch in (ord("q"), 27):
            break
        if ch == curses.KEY_RESIZE:
            continue
        if ch in (curses.KEY_UP, ord("k")):
            top = max(0, top - 1)
        elif ch in (curses.KEY_DOWN, ord("j")):
            top = min(max(0, len(lines) - page), top + 1)
        elif ch == curses.KEY_PPAGE:
            top = max(0, top - page)
        elif ch == curses.KEY_NPAGE:
            top = min(max(0, len(lines) - page), top + page)
    win.timeout(1000)


def labels():
    return {key: label for label, key in ACTIONS}


def run_selected(win, key):
    lab = labels()
    if key == "quit":
        return False
    if key in ("start", "stop", "pause", "resume"):
        run_action(win, lab[key], [key])
        return True
    if key == "service":
        service_screen(win)
        return True
    if key == "log":
        pager(win)
        return True
    if key == "perf":
        perf_screen(win)
        return True

    if key == "deploy":
        runtime = choose(win, "Runtime", deploy.RUNTIMES)
        if not runtime:
            return True
        mode = choose(win, "Modo de temp", deploy.MODES)
        if not mode:
            return True
        if confirm(
            win,
            f"Deploy {runtime} / {mode}? O worker do host pode ser parado.",
        ):
            run_action(
                win,
                f"deploy {runtime}",
                ["deploy", "--runtime", runtime, "--tmp-mode", mode, "--yes"],
            )
        return True

    if key == "bootstrap":
        bootstrap_screen(win)
        return True

    sid = prompt_input(win, "sid do tópico:")
    if not sid.isdigit():
        return True

    if key == "verify":
        run_action(win, f"verificar {sid}", ["verify-topic", sid])
    elif key == "repair":
        if confirm(win, f"reenviar faltantes do sid {sid}?"):
            force = confirm(
                win,
                "apagar também extras? isso pode apagar mensagens de usuários",
            )
            argv = ["repair-topic", sid, "-y"]
            if force:
                argv.append("--force-extras")
            run_action(win, f"reparar {sid}", argv)
    elif key == "deep":
        if confirm(win, f"deep-verify {sid} (5 arquivos até 200 MB)?"):
            run_action(win, f"deep-verify {sid}", ["deep-verify", sid, "-y"])
    elif key == "reset":
        if confirm(win, f"APAGAR e recriar o tópico {sid}?"):
            run_action(win, f"reset {sid}", ["reset-topic", sid, "-y"])
    return True


def perf_rows(values):
    rows = []
    for key in ("threads", "pool", "delay", "limit"):
        low, high = tuning.LIMITS.get(key, (0, 0))
        limits = f"{low}..{high}" if key in tuning.LIMITS else "0/200ms/1s"
        rows.append((key, str(values[key]), limits))
    return rows


def perf_screen(win):
    values, _ = tuning.effective({**tuning.file_values(), **os.environ})
    keys = [key for key, _, _ in perf_rows(values)]
    sel = 0
    message = ""
    win.timeout(-1)
    try:
        while True:
            rows = perf_rows(values)
            win.erase()
            h, w = screen_size(win)
            header(win, "Performance do upload (tdl)")
            safe_addstr(win, 2, 2, f"config: {tuning.label(values)}")
            safe_addstr(
                win,
                3,
                2,
                "Enter edita | s salva e reinicia | r restaura defaults | q volta",
                curses.A_DIM,
            )
            visible = max(0, min(len(rows), h - 6))
            start = 0
            if visible and sel >= visible:
                start = min(sel - visible + 1, len(rows) - visible)
            for i in range(visible):
                idx = start + i
                key, value, limits = rows[idx]
                text = f" {key:<8} {value:<10} {limits:<12} "
                attr = curses.A_REVERSE if idx == sel else 0
                safe_addstr(win, 5 + i, 2, text, attr)
            if message and 5 + visible < h - 1:
                safe_addstr(win, 5 + visible, 2, message, cp(3))
            win.refresh()
            win.timeout(-1)
            ch = win.getch()
            if ch in (ord("q"), 27):
                break
            if ch == curses.KEY_RESIZE:
                continue
            if ch in (curses.KEY_UP, ord("k")):
                sel = (sel - 1) % len(keys)
            elif ch in (curses.KEY_DOWN, ord("j")):
                sel = (sel + 1) % len(keys)
            elif ch in (curses.KEY_ENTER, 10, 13):
                key = keys[sel]
                raw = prompt_input(win, f"{key} [{values[key]}]:")
                if raw:
                    try:
                        values = tuning.validate({**values, key: raw})
                        message = "alterado; pressione s para salvar"
                    except tuning.TuningError as exc:
                        message = f"erro: {exc}"
            elif ch == ord("s"):
                try:
                    values = tuning.validate(values)
                except tuning.TuningError as exc:
                    message = f"erro: {exc}"
                    continue
                tuning.write_file(values)
                result = service.request_restart()
                if result is None:
                    message = "salvo; reinicie o worker manualmente"
                elif result:
                    message = "salvo; restart agendado (aplica após o bloco atual)"
                else:
                    message = "salvo; falha ao agendar o restart"
            elif ch == ord("r"):
                values = dict(tuning.DEFAULTS)
                message = "defaults carregados; s para salvar"
    finally:
        win.timeout(1000)


def _bootstrap_preview(target, split):
    if split:
        cmd = [
            sys.executable,
            "-m",
            "clonegram",
            "bootstrap",
            "--dry-run",
            "--json",
            "--size",
            target,
        ]
    else:
        cmd = [
            sys.executable,
            "-m",
            "clonegram",
            "bootstrap",
            "--dry-run",
            "--json",
            "--no-split",
        ]
    proc = subprocess.run(cmd, cwd=REPO, capture_output=True, text=True)
    if proc.returncode != 0:
        lines = (proc.stderr or proc.stdout).strip().splitlines()
        return {"error": lines[-1] if lines else f"exit {proc.returncode}"}
    try:
        return json.loads(proc.stdout)
    except ValueError as exc:
        return {"error": f"json inválido: {exc}"}


def bootstrap_rows(split, size_num, unit):
    return [
        ("Dividir", "Sim" if split else "Não"),
        ("Tamanho", f"{size_num} {unit}" if split else "-"),
        ("Unidade", unit if split else "-"),
    ]


def _bootstrap_apply(win, target, split, preview):
    if preview.get("error"):
        return
    if split:
        detail = f"Aplicar bootstrap {target}? Reescreve o manifesto."
    else:
        detail = "Aplicar bootstrap SEM dividir? Reescreve o manifesto."
    if preview.get("done_affected"):
        detail += f"\n{preview['done_affected']} bloco(s) done serão refeitos."
    if preview.get("needs_yes"):
        detail += "\nIsso exige -y."
    if not confirm(win, detail):
        return
    argv = ["bootstrap", "--split" if split else "--no-split"]
    if split:
        argv += ["--size", target]
    if preview.get("needs_yes"):
        argv.append("-y")
    run_action(win, "bootstrap", argv)


def bootstrap_screen(win):
    split = True
    size_num = "2"
    unit = "GiB"
    sel = 0
    preview = None
    computing = False
    results = queue.Queue()

    def start_preview():
        nonlocal computing
        computing = True
        target = f"{size_num}{unit}"
        threading.Thread(
            target=lambda: results.put(_bootstrap_preview(target, split)),
            daemon=True,
        ).start()

    start_preview()
    try:
        while True:
            while True:
                try:
                    preview = results.get_nowait()
                    computing = False
                except queue.Empty:
                    break
            win.erase()
            h, w = screen_size(win)
            header(win, "Bootstrap / blocos")
            safe_addstr(
                win,
                2,
                2,
                "Enter edita | p prévia | s aplica | q volta",
                curses.A_DIM,
            )
            for i, (label, value) in enumerate(bootstrap_rows(split, size_num, unit)):
                attr = curses.A_REVERSE if i == sel else 0
                safe_addstr(win, 4 + i, 2, f" {label:<8} {value:<12} ", attr)

            if computing:
                safe_addstr(win, 8, 2, "calculando prévia…", cp(3))
            elif preview and preview.get("error"):
                safe_addstr(win, 8, 2, preview["error"], cp(2))
            elif preview:
                safe_addstr(
                    win,
                    8,
                    2,
                    f"Prévia: {preview.get('size_human', '?')} | "
                    f"{preview.get('blocks', 0)} blocos em "
                    f"{preview.get('topics', 0)} tópicos",
                )
                safe_addstr(
                    win,
                    9,
                    2,
                    f"min {sizes.format_size(preview.get('min', 0))} | "
                    f"mediana {sizes.format_size(preview.get('median', 0))} | "
                    f"max {sizes.format_size(preview.get('max', 0))}",
                )
                if preview.get("over_4gib"):
                    safe_addstr(
                        win,
                        10,
                        2,
                        f"{preview['over_4gib']} bloco(s) >4GiB (álbum)",
                        cp(3),
                    )
                if preview.get("done_affected"):
                    safe_addstr(
                        win,
                        11,
                        2,
                        f"impacto: {preview['done_affected']} done em "
                        f"{preview.get('changed_sids', 0)} tópico(s)",
                        cp(2),
                    )
                else:
                    safe_addstr(
                        win, 11, 2, "impacto: nenhum bloco done afetado", curses.A_DIM
                    )

            safe_addstr(
                win,
                h - 1,
                0,
                " ↑↓ escolhe   Enter edita   s aplica   q volta ",
                curses.A_REVERSE,
            )
            win.refresh()
            win.timeout(100)
            ch = win.getch()
            if ch == -1:
                continue
            if ch in (ord("q"), 27):
                break
            if ch in (curses.KEY_UP, ord("k")):
                sel = (sel - 1) % 3
            elif ch in (curses.KEY_DOWN, ord("j")):
                sel = (sel + 1) % 3
            elif ch in (curses.KEY_ENTER, 10, 13):
                if sel == 0:
                    split = not split
                    start_preview()
                elif sel == 1 and split:
                    raw = prompt_input(win, f"Tamanho ({unit}):")
                    if raw:
                        try:
                            sizes.parse_size(f"{raw}{unit}")
                        except ValueError:
                            continue
                        size_num = raw
                        start_preview()
                elif sel == 2 and split:
                    unit = "MiB" if unit == "GiB" else "GiB"
                    start_preview()
            elif ch == ord("u") and split:
                unit = "MiB" if unit == "GiB" else "GiB"
                start_preview()
            elif ch == ord("p"):
                start_preview()
            elif ch == ord("s") and preview and not computing:
                _bootstrap_apply(win, f"{size_num}{unit}", split, preview)
    finally:
        win.timeout(1000)


def service_lines(state):
    if not state.get("installed"):
        return [
            ("Ativo", "?"),
            ("No boot", service.boot_label(state.get("enabled", "unknown")).upper()),
            ("Linger", "?"),
        ]
    active = "RODANDO" if state.get("active") else "PARADO"
    boot = service.boot_label(state.get("enabled", "unknown")).upper()
    linger = state.get("linger")
    linger_text = "ON" if linger else "OFF" if linger is False else "?"
    return [("Ativo", active), ("No boot", boot), ("Linger", linger_text)]


def service_screen(win):
    message = ""
    win.timeout(-1)
    try:
        while True:
            state = service.service_state()
            win.erase()
            h, w = screen_size(win)
            header(win, "Serviço (systemd)")
            safe_addstr(win, 2, 2, f"Unit: {state.get('unit', '?')}")
            for i, (label, value) in enumerate(service_lines(state)):
                safe_addstr(win, 4 + i, 2, f"{label:<9} {value}")
            safe_addstr(
                win,
                8,
                2,
                "s iniciar/parar | b boot on/off | r atualiza | q volta",
                curses.A_DIM,
            )
            if not state.get("installed"):
                safe_addstr(
                    win, 10, 2, "unit não instalada; rode clonegram install", cp(2)
                )
            if message:
                safe_addstr(win, 11, 2, message, cp(3))
            safe_addstr(
                win,
                h - 1,
                0,
                " s start/stop   b boot   r atualiza   q volta ",
                curses.A_REVERSE,
            )
            win.refresh()
            win.timeout(-1)
            ch = win.getch()
            if ch in (ord("q"), 27):
                break
            if ch == ord("r"):
                continue
            if ch == ord("s"):
                if not state.get("installed"):
                    message = "unit não instalada"
                    continue
                if state.get("active"):
                    if confirm(win, "Parar o worker agora?"):
                        message = ""
                        run_action(win, "parar", ["stop"])
                else:
                    message = ""
                    run_action(win, "iniciar", ["start"])
            elif ch == ord("b"):
                if not state.get("installed"):
                    message = "unit não instalada"
                    continue
                if state.get("enabled", "").startswith("enabled"):
                    action, title = "off", "service off"
                else:
                    action, title = "on", "service on"
                if confirm(win, f"Serviço no boot: {action}?"):
                    message = ""
                    run_action(win, title, ["service", action])
    finally:
        win.timeout(1000)


def main(win):
    try:
        curses.curs_set(0)
    except curses.error:
        pass
    try:
        curses.use_default_colors()
        curses.init_pair(1, curses.COLOR_GREEN, -1)
        curses.init_pair(2, curses.COLOR_RED, -1)
        curses.init_pair(3, curses.COLOR_YELLOW, -1)
        curses.init_pair(4, curses.COLOR_CYAN, -1)
    except curses.error:
        pass

    load_totals()
    win.keypad(True)
    win.timeout(1000)
    sel = 0

    while True:
        st = get_status()
        try:
            draw_main(win, st, sel)
        except curses.error:
            try:
                win.erase()
                win.refresh()
            except curses.error:
                pass
            continue
        ch = win.getch()
        if ch == -1:
            continue
        if ch in (ord("q"), 27):
            break
        if ch in (curses.KEY_UP, ord("k")):
            sel = (sel - 1) % len(ACTIONS)
        elif ch in (curses.KEY_DOWN, ord("j")):
            sel = (sel + 1) % len(ACTIONS)
        elif ch in (curses.KEY_ENTER, 10, 13):
            h, _ = screen_size(win)
            if layout(h)["actions"][1] < 3:
                continue
            if not run_selected(win, ACTIONS[sel][1]):
                break
        elif ch == curses.KEY_RESIZE:
            try:
                if hasattr(curses, "update_lines_cols"):
                    curses.update_lines_cols()
            except curses.error:
                pass
            sel = min(sel, len(ACTIONS) - 1)
            continue
        elif ch == ord("r"):
            load_totals()


def run():
    os.environ.setdefault("ESCDELAY", "25")
    try:
        curses.wrapper(main)
    except KeyboardInterrupt:
        return 0
    except curses.error as e:
        print("erro: terminal incompatível com curses:", e)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(run())
