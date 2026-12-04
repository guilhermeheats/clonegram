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

from . import deploy, paths, service, tuning
from .cli import collect_status

locale.setlocale(locale.LC_ALL, "")

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ACTION = [sys.executable, "-m", "tgclone"]
BASE = paths.BASE
MANIFEST = paths.MANIFEST
LOG = paths.LOG

ACTIONS = [
    ("Iniciar worker", "start"),
    ("Parar worker", "stop"),
    ("Pausar worker", "pause"),
    ("Retomar worker", "resume"),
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


def header(win, text):
    h, w = win.getmaxyx()
    win.attron(curses.A_REVERSE)
    win.addstr(0, 0, (" " + text)[: w - 1].ljust(w - 1))
    win.attroff(curses.A_REVERSE)


def box(win, y, x, h, w, title):
    if h < 2 or w < 4:
        return
    win.attron(cp(4))
    win.hline(y, x, curses.ACS_HLINE, w)
    win.hline(y + h - 1, x, curses.ACS_HLINE, w)
    win.vline(y, x, curses.ACS_VLINE, h)
    win.vline(y, x + w - 1, curses.ACS_VLINE, h)
    win.addch(y, x, curses.ACS_ULCORNER)
    win.addch(y, x + w - 1, curses.ACS_URCORNER)
    win.addch(y + h - 1, x, curses.ACS_LLCORNER)
    win.addch(y + h - 1, x + w - 1, curses.ACS_LRCORNER)
    if title:
        win.addstr(y, x + 2, f" {title} "[: w - 4])
    win.attroff(cp(4))


def draw_main(win, st, sel):
    win.erase()
    h, w = win.getmaxyx()
    header(win, "tgclone — gerenciador do clone do Telegram")

    sy, sh_ = 2, 9
    box(win, sy, 1, sh_, w - 2, "Status")

    if st["running"] and st["paused"]:
        status = "PAUSADO"
        attr = cp(3) | curses.A_BOLD
    elif st["running"]:
        status = "RODANDO"
        attr = cp(1) | curses.A_BOLD
    else:
        status = "PARADO"
        attr = cp(2) | curses.A_BOLD
    uptime = f"  ({st['uptime']})" if st["uptime"] else ""
    win.addstr(sy + 1, 3, f"Worker: {status}{uptime}"[: w - 4], attr)

    pct = (st["done_bytes"] / TOTAL_BYTES * 100) if TOTAL_BYTES else 0
    barw = max(10, w - 34)
    filled = int(pct / 100 * barw)
    bar = "#" * filled + "-" * (barw - filled)
    win.addstr(sy + 2, 3, f"Progresso: [{bar}] {pct:5.2f}%"[: w - 4])
    win.addstr(
        sy + 3,
        3,
        (
            f"{st['done']}/{TOTAL_PARTS} blocos | "
            f"{human(st['done_bytes'])} / {human(TOTAL_BYTES)}"
        )[: w - 4],
    )

    part = st["part"] or "-"
    tmp = f"  (temp: {st['tmp']})" if st["tmp"] else ""
    win.addstr(sy + 4, 3, f"Parte atual: {part}{tmp}"[: w - 4])

    fail_attr = cp(2) if st["failed"] else cp(1)
    win.addstr(sy + 5, 3, f"Falhas: {st['failed']}"[: w - 4], fail_attr)

    if st["paused"]:
        win.addstr(sy + 6, 3, "worker pausado"[: w - 4], cp(3))
    elif st["running"]:
        win.addstr(
            sy + 6,
            3,
            "use 'Pausar' antes de inspecionar sem duplicar blocos"[: w - 4],
            curses.A_DIM,
        )
    else:
        win.addstr(sy + 6, 3, "worker parado"[: w - 4], cp(3))

    if st.get("tune"):
        running = st.get("tune_running")
        extra = f" (rodando {running})" if running and running != st["tune"] else ""
        win.addstr(sy + 7, 3, f"Upload: {st['tune']}{extra}"[: w - 4], curses.A_DIM)

    my = sy + sh_
    mh = len(ACTIONS) + 2
    box(win, my, 1, mh, w - 2, "Ações")
    for i, (label, _) in enumerate(ACTIONS):
        y = my + 1 + i
        if y >= my + mh - 1:
            break
        text = f" {label} "[: w - 6].ljust(w - 6)
        if i == sel:
            win.attron(curses.A_REVERSE)
            win.addstr(y, 3, text)
            win.attroff(curses.A_REVERSE)
        else:
            win.addstr(y, 3, text)

    ly = my + mh
    lh = h - ly - 1
    if lh >= 4:
        box(win, ly, 1, lh, w - 2, "Log")
        for i, line in enumerate(st["tail"][-(lh - 2) :]):
            win.addstr(ly + 1 + i, 3, line[: w - 6], curses.A_DIM)

    win.addstr(
        h - 1,
        0,
        " ↑↓/jk navega   Enter executa   r atualiza   q sai "[: w - 1],
        curses.A_REVERSE,
    )
    win.refresh()


def prompt_input(win, label):
    h, w = win.getmaxyx()
    curses.echo()
    curses.curs_set(1)
    win.timeout(-1)
    win.addstr(h - 2, 1, (label + " ")[: w - 2])
    win.clrtoeol()
    win.addstr(h - 1, 1, "> ")
    win.clrtoeol()
    win.refresh()
    try:
        raw = win.getstr(h - 1, 3, 40)
        return raw.decode("utf-8", "replace").strip()
    except Exception:
        return ""
    finally:
        curses.noecho()
        curses.curs_set(0)
        win.timeout(1000)


def confirm(win, msg):
    return prompt_input(win, msg + " [s/N]").lower() in ("s", "sim", "y", "yes")


def choose(win, title, options):
    sel = 0
    win.timeout(-1)
    try:
        while True:
            win.erase()
            header(win, title)
            h, w = win.getmaxyx()
            for i, (_, label) in enumerate(options):
                y = 2 + i
                if y >= h - 1:
                    break
                text = f" {label} "[: w - 2].ljust(w - 2)
                if i == sel:
                    win.attron(curses.A_REVERSE)
                    win.addstr(y, 0, text)
                    win.attroff(curses.A_REVERSE)
                else:
                    win.addstr(y, 0, text)
            win.addstr(h - 1, 0, " ↑↓ Enter   q cancela "[: w - 1], curses.A_REVERSE)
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
    h, w = win.getmaxyx()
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
        win.addstr(2, 2, f"erro ao executar: {e}"[: w - 3])
        win.addstr(h - 1, 0, " enter para voltar ", curses.A_REVERSE)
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
        maxl = max(1, h - 4)
        for i, line in enumerate(list(lines)[-maxl:]):
            try:
                win.addstr(2 + i, 1, line[: w - 2])
            except curses.error:
                pass
        win.addstr(
            h - 2,
            1,
            f"tempo: {int(time.time() - started)}s   (Ctrl+C cancela)"[: w - 2],
        )
        win.addstr(
            h - 1,
            0,
            " executando... " if proc.poll() is None else " enter para voltar ",
            curses.A_REVERSE,
        )
        win.refresh()
        ch = win.getch()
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
    maxl = max(1, h - 4)
    for i, line in enumerate(list(lines)[-maxl:]):
        try:
            win.addstr(2 + i, 1, line[: w - 2])
        except curses.error:
            pass
    msg = "cancelado" if canceled else f"concluído (exit {proc.returncode})"
    win.addstr(h - 2, 1, msg)
    win.addstr(h - 1, 0, " enter para voltar ", curses.A_REVERSE)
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
    h, w = win.getmaxyx()
    page = max(1, h - 2)
    top = max(0, len(lines) - page)
    win.timeout(-1)
    while True:
        win.erase()
        header(win, "log — ↑↓/PgUp/PgDn, q volta")
        for i, line in enumerate(lines[top : top + page]):
            try:
                win.addstr(i + 1, 0, line[: w - 1])
            except curses.error:
                pass
        footer = f" {top + 1}-{min(top + page, len(lines))}/{len(lines)} "
        win.addstr(h - 1, 0, footer[: w - 1].ljust(w - 1), curses.A_REVERSE)
        win.refresh()
        ch = win.getch()
        if ch in (ord("q"), 27):
            break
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
        split = confirm(win, "Dividir em blocos?")
        if split:
            gb = prompt_input(win, "Bloco em GB [1]:") or "1"
            mb = prompt_input(win, "Bloco em MB [0]:") or "0"
            if not gb.isdigit() or not mb.isdigit():
                return True
            run_action(
                win,
                "bootstrap",
                [
                    "bootstrap",
                    "--split",
                    "--block-gb",
                    gb,
                    "--block-mb",
                    mb,
                ],
            )
        else:
            run_action(win, "bootstrap", ["bootstrap", "--no-split"])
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
            h, w = win.getmaxyx()
            header(win, "Performance do upload (tdl)")
            win.addstr(2, 2, f"config: {tuning.label(values)}"[: w - 4])
            win.addstr(
                3,
                2,
                "Enter edita | s salva e reinicia | r restaura defaults | q volta"[
                    : w - 4
                ],
                curses.A_DIM,
            )
            for i, (key, value, limits) in enumerate(rows):
                text = f" {key:<8} {value:<10} {limits:<12} "[: w - 6].ljust(w - 6)
                if i == sel:
                    win.attron(curses.A_REVERSE)
                win.addstr(5 + i, 2, text)
                if i == sel:
                    win.attroff(curses.A_REVERSE)
            if message:
                win.addstr(6 + len(rows), 2, message[: w - 4], cp(3))
            win.refresh()
            win.timeout(-1)
            ch = win.getch()
            if ch in (ord("q"), 27):
                break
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
        draw_main(win, st, sel)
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
            if not run_selected(win, ACTIONS[sel][1]):
                break
        elif ch == curses.KEY_RESIZE:
            pass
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
