import errno
import fcntl
import hashlib
import io
import json
import os
import re
import subprocess
import sys
import tarfile
import time
import zlib
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

from . import __version__ as VERSION
from . import paths
from .atomic import atomic_write_json

HOME = os.path.expanduser("~")
CONFIG_DIR = os.path.join(HOME, ".config/clonegram")
SETTINGS_PATH = os.path.join(CONFIG_DIR, "backup.json")
DEFAULT_DIR = os.path.join(HOME, "Projects/Backups/clonegram-backup")
UNIT_DIR = os.path.join(HOME, ".config/systemd/user")
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SERVICE_TEMPLATE = os.path.join(REPO, "scripts", "clonegram-backup.service")
TIMER_TEMPLATE = os.path.join(REPO, "scripts", "clonegram-backup.timer")

DEFAULTS = {
    "enabled": False,
    "dir": DEFAULT_DIR,
    "keep": 14,
    "include_raw": True,
}
REQUIRED_FILES = ("forward-state.json", "parts2-manifest.json")
OPTIONAL_FILES = (
    "dest-topics.json",
    "source-topics.json",
    "topics-manifest.json",
    "parts2-units.json",
    "chats.json",
    "signatures.json",
    "topic-sizes.json",
    "excluded-long.json",
    "excluded-filler.json",
)
RAW_FILE = "full-raw.json"
PARTS_DIR = "parts2"
PREFIX = "clonegram-backup-"
LOCK_NAME = ".clonegram-backup.lock"
ARCHIVE_RE = re.compile(r"^clonegram-backup-\d{8}-\d{6}\.tar\.gz$")
META_NAME = "backup-meta.json"
EXCLUDED = (
    "~/.config/clonegram (token, env, tui.json)",
    "bot.token",
    "env",
    ".env",
    "forward-logs",
    "tmp",
    ".git",
)


def settings_path():
    return os.environ.get("CLONEGRAM_BACKUP_FILE") or SETTINGS_PATH


def _int(value, default):
    try:
        number = int(value)
    except (TypeError, ValueError):
        return default
    return number if number >= 1 else default


def _normalize(data):
    data = data if isinstance(data, dict) else {}
    directory = str(data.get("dir") or DEFAULTS["dir"]).strip()
    return {
        "enabled": bool(data.get("enabled", DEFAULTS["enabled"])),
        "dir": os.path.abspath(os.path.expanduser(directory or DEFAULTS["dir"])),
        "keep": _int(data.get("keep"), DEFAULTS["keep"]),
        "include_raw": bool(data.get("include_raw", DEFAULTS["include_raw"])),
    }


def load_settings(path=None):
    try:
        with open(path or settings_path(), encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        data = {}
    return _normalize(data)


def save_settings(values, path=None):
    current = load_settings(path)
    current.update({key: values[key] for key in DEFAULTS if key in values})
    data = _normalize(current)
    target = path or settings_path()
    atomic_write_json(
        target,
        data,
        mode=0o600,
        indent=2,
        ensure_ascii=False,
    )
    return data


def _validate_json(path):
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError) as exc:
        raise SystemExit(f"erro: JSON inválido em {path}: {exc}") from None
    if not isinstance(data, (dict, list)):
        raise SystemExit(f"erro: JSON inválido em {path}: tipo inesperado")
    return data


def _check_source(source, include_raw):
    source = Path(source)
    for name in REQUIRED_FILES:
        if not (source / name).is_file():
            raise SystemExit(f"erro: arquivo obrigatório ausente: {source / name}")
    if not (source / PARTS_DIR).is_dir():
        raise SystemExit(f"erro: diretório obrigatório ausente: {source / PARTS_DIR}")
    files = list(REQUIRED_FILES)
    files.extend(name for name in OPTIONAL_FILES if (source / name).is_file())
    if include_raw and (source / RAW_FILE).is_file():
        files.append(RAW_FILE)
    _validate_json(source / "forward-state.json")
    _validate_json(source / "parts2-manifest.json")
    return files


def _archive_paths(source, files):
    return [(source / name, name) for name in files] + [(source / PARTS_DIR, PARTS_DIR)]


def _forbidden(name):
    base = name.rsplit("/", 1)[-1]
    return (
        base in ("bot.token", "env", ".env")
        or base.endswith(".env")
        or name.startswith("forward-logs")
        or name.startswith("tmp/")
        or name.startswith(".git/")
    )


def _verify_archive(path, files=None):
    try:
        with tarfile.open(path, "r:gz") as tar:
            names = tar.getnames()
            for name in ("forward-state.json", "parts2-manifest.json"):
                if name not in names:
                    raise SystemExit(f"erro: archive sem {name}")
                member = tar.extractfile(name)
                if member is None:
                    raise SystemExit(f"erro: archive sem {name}")
                try:
                    data = json.loads(member.read())
                except ValueError as exc:
                    raise SystemExit(f"erro: {name} inválido no archive: {exc}")
                if not isinstance(data, (dict, list)):
                    raise SystemExit(f"erro: {name} inválido no archive")
    except (tarfile.TarError, OSError, EOFError, zlib.error) as exc:
        raise SystemExit(f"erro: archive inválido: {exc}") from None
    if not any(name.startswith("parts2/") for name in names):
        raise SystemExit("erro: archive sem parts2")
    bad = [name for name in names if _forbidden(name)]
    if bad:
        raise SystemExit(f"erro: arquivo proibido no backup: {bad[:3]}")
    if files is not None and RAW_FILE not in names and RAW_FILE in files:
        raise SystemExit("erro: full-raw ausente no archive")


def _sha256_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def verify(name=None, settings=None):
    settings = _normalize(settings or load_settings())
    dest = Path(settings["dir"])
    if name:
        archives = [dest / name]
        if not ARCHIVE_RE.match(name) or not archives[0].is_file():
            print(f"erro: backup não encontrado: {name}", file=sys.stderr)
            return 1
    else:
        archives = sorted(
            path
            for path in dest.glob(f"{PREFIX}*.tar.gz")
            if ARCHIVE_RE.match(path.name)
        )
        if not archives:
            print("nenhum backup")
            return 0
    failed = 0
    for path in archives:
        try:
            sha_file = Path(str(path) + ".sha256")
            if not sha_file.is_file():
                raise SystemExit("arquivo .sha256 ausente")
            expected = sha_file.read_text(encoding="utf-8").split()[0]
            actual = _sha256_file(path)
            if expected != actual:
                raise SystemExit("sha256 não confere")
            _verify_archive(path)
            print(f"ok: {path.name}")
        except (SystemExit, OSError, ValueError, IndexError) as exc:
            failed += 1
            print(f"erro: {path.name}: {exc}", file=sys.stderr)
    return 0 if failed == 0 else 1


def _prune_old(dest, keep):
    archives = sorted(
        path
        for path in Path(dest).glob(f"{PREFIX}*.tar.gz")
        if ARCHIVE_RE.match(path.name)
    )
    removed = []
    for path in archives[:-keep] if len(archives) > keep else []:
        for candidate in (path, Path(str(path) + ".sha256")):
            try:
                candidate.unlink()
                removed.append(candidate.name)
            except OSError:
                pass
    return removed


@contextmanager
def _lock(dest):
    path = Path(dest) / LOCK_NAME
    try:
        fh = open(path, "a", encoding="utf-8")
    except OSError as exc:
        raise SystemExit(f"erro: não foi possível abrir lock: {exc}") from None
    try:
        fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        fh.close()
        raise SystemExit("erro: outro backup em execução") from None
    except OSError as exc:
        fh.close()
        if exc.errno in (errno.EAGAIN, errno.EWOULDBLOCK):
            raise SystemExit("erro: outro backup em execução") from None
        raise SystemExit(f"erro: lock do backup: {exc}") from None
    try:
        yield
    finally:
        fcntl.flock(fh, fcntl.LOCK_UN)
        fh.close()


def _touch_private(path):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    os.close(fd)


def _create_backup(dest, source, files, keep, now=None):
    timestamp = int(now if now is not None else time.time())
    while True:
        stamp = datetime.fromtimestamp(timestamp).strftime("%Y%m%d-%H%M%S")
        name = f"{PREFIX}{stamp}.tar.gz"
        final = dest / name
        if not final.exists():
            break
        timestamp += 1
    tmp = dest / f".{name}.{os.getpid()}.tmp"
    sha_path = dest / (name + ".sha256")
    sha_tmp = dest / f".{name}.sha256.{os.getpid()}.tmp"
    meta = {
        "created_at": datetime.fromtimestamp(timestamp).isoformat(timespec="seconds"),
        "source": str(source),
        "version": VERSION,
        "files": files + [PARTS_DIR],
        "excluded": list(EXCLUDED),
    }
    meta_bytes = json.dumps(meta, indent=2, ensure_ascii=False).encode("utf-8")
    verified = False
    try:
        _touch_private(tmp)
        _touch_private(sha_tmp)
        with tarfile.open(tmp, "w:gz") as tar:
            info = tarfile.TarInfo(META_NAME)
            info.size = len(meta_bytes)
            info.mode = 0o600
            info.mtime = timestamp
            tar.addfile(info, io.BytesIO(meta_bytes))
            for path, arcname in _archive_paths(source, files):
                tar.add(path, arcname=arcname)
        os.chmod(tmp, 0o600)
        with open(tmp, "rb") as f:
            os.fsync(f.fileno())
        os.replace(tmp, final)
        digest = _sha256_file(final)
        sha_tmp.write_text(f"{digest}  {name}\n", encoding="utf-8")
        os.chmod(sha_tmp, 0o600)
        os.replace(sha_tmp, sha_path)
        _verify_archive(final, files)
        verified = True
    except BaseException:
        for path in (tmp, sha_tmp):
            try:
                path.unlink()
            except OSError:
                pass
        if not verified:
            for path in (final, sha_path):
                try:
                    path.unlink()
                except OSError:
                    pass
        raise
    removed = _prune_old(dest, keep)
    return final, digest, removed


def run(settings=None, dry_run=False, source=None, scheduled=False, now=None):
    settings = _normalize(settings or load_settings())
    if scheduled and not settings["enabled"]:
        print("backup automático desabilitado")
        return 0
    source = Path(source or paths.BASE).resolve()
    files = _check_source(source, settings["include_raw"])
    dest = Path(settings["dir"]).resolve()
    if dest == source or source in dest.parents:
        raise SystemExit("erro: destino não pode ficar dentro da origem")
    if dry_run:
        print(f"destino: {dest}")
        print(f"manter: {settings['keep']} backups")
        print("arquivos:")
        for path, arcname in _archive_paths(source, files):
            print(f"  {arcname}")
        print("excluídos: segredos/config, logs, tmp, .git")
        return 0

    if dest.exists():
        if not dest.is_dir():
            print(f"erro: destino não é diretório: {dest}", file=sys.stderr)
            return 1
    else:
        try:
            dest.mkdir(parents=True, exist_ok=True)
            os.chmod(dest, 0o700)
        except OSError as exc:
            print(f"erro: destino inválido: {exc}", file=sys.stderr)
            return 1
    try:
        with _lock(dest):
            final, digest, removed = _create_backup(
                dest, source, files, settings["keep"], now=now
            )
    except SystemExit:
        raise
    except Exception as exc:
        print(f"erro: backup falhou: {exc}", file=sys.stderr)
        return 1
    print(f"backup: {final}")
    print(f"sha256: {digest}")
    print(f"tamanho: {final.stat().st_size / 1024**2:.1f} MiB")
    if removed:
        print("removidos: " + ", ".join(removed))
    return 0


def list_backups(settings=None):
    settings = _normalize(settings or load_settings())
    dest = Path(settings["dir"])
    if not dest.is_dir():
        return []
    items = []
    for path in sorted(dest.glob(f"{PREFIX}*.tar.gz"), reverse=True):
        if not ARCHIVE_RE.match(path.name):
            continue
        try:
            stat = path.stat()
        except OSError:
            continue
        items.append(
            {
                "name": path.name,
                "path": str(path),
                "size": stat.st_size,
                "mtime": stat.st_mtime,
                "sha": Path(str(path) + ".sha256").is_file(),
            }
        )
    return items


def _run(args, timeout=30):
    try:
        result = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
    except Exception as exc:
        return False, str(exc)
    return result.returncode == 0, (result.stdout or result.stderr).strip()


def _systemctl(*args, timeout=30):
    return _run(["systemctl", "--user", *args], timeout=timeout)


def timer_state():
    ok, detail = _systemctl("is-active", "clonegram-backup.timer", timeout=2)
    return detail or ("active" if ok else "inactive")


def _say(message, quiet=False, err=False):
    if not quiet:
        print(message, file=sys.stderr if err else sys.stdout)


def status():
    settings = load_settings()
    items = list_backups(settings)
    last = items[0] if items else None
    print(f"dir:       {settings['dir']}")
    print(f"automático: {'sim' if settings['enabled'] else 'não'}")
    print(f"retenção:  {settings['keep']} backups")
    print(f"full-raw:  {'sim' if settings['include_raw'] else 'não'}")
    print(f"timer:     {timer_state()}")
    if last:
        stamp = datetime.fromtimestamp(last["mtime"]).strftime("%Y-%m-%d %H:%M")
        print(f"último:    {last['name']} ({last['size'] / 1024**2:.1f} MiB, {stamp})")
    else:
        print("último:    nenhum")
    print(f"backups:   {len(items)}")
    return 0


def _unit_text(path):
    text = Path(path).read_text(encoding="utf-8")
    text = text.replace(
        "WorkingDirectory=%h/Projects/clonegram", f"WorkingDirectory={REPO}"
    )
    text = text.replace(
        "Environment=CLONEGRAM_DIR=%h/Projects/clonegram",
        f"Environment=CLONEGRAM_DIR={paths.BASE}",
    )
    text = text.replace("/usr/bin/python3", sys.executable)
    return text


def install_timer(quiet=False):
    try:
        os.makedirs(UNIT_DIR, exist_ok=True)
        for name, template in (
            ("clonegram-backup.service", SERVICE_TEMPLATE),
            ("clonegram-backup.timer", TIMER_TEMPLATE),
        ):
            Path(os.path.join(UNIT_DIR, name)).write_text(
                _unit_text(template), encoding="utf-8"
            )
    except OSError as exc:
        _say(f"erro: instalar unit: {exc}", quiet, err=True)
        return 1
    ok, detail = _systemctl("daemon-reload")
    if not ok:
        _say(f"erro: daemon-reload: {detail}", quiet, err=True)
        return 1
    ok, detail = _systemctl("enable", "--now", "clonegram-backup.timer")
    if not ok:
        _say(f"erro: enable timer: {detail}", quiet, err=True)
        return 1
    _say("timer de backup instalado e habilitado", quiet)
    return 0


def uninstall_timer(quiet=False):
    _systemctl("disable", "--now", "clonegram-backup.timer")
    for name in ("clonegram-backup.service", "clonegram-backup.timer"):
        try:
            os.remove(os.path.join(UNIT_DIR, name))
        except OSError:
            pass
    _systemctl("daemon-reload")
    _say("timer de backup removido", quiet)
    return 0


def apply_timer(settings=None, quiet=False):
    settings = _normalize(settings or load_settings())
    if settings["enabled"]:
        return install_timer(quiet=quiet)
    return uninstall_timer(quiet=quiet)


def setup(dir=None, enabled=None, keep=None, include_raw=None, assume_yes=False):
    current = load_settings()
    interactive = sys.stdin.isatty() and not assume_yes
    if dir is None:
        if interactive:
            raw = input(f"Destino do backup [{current['dir']}]: ").strip()
            dir = raw or current["dir"]
        else:
            dir = current["dir"]
    if enabled is None:
        if interactive:
            default = "s" if current["enabled"] else "N"
            raw = input(f"Ativar backup automático? [{default}] ").strip().lower()
            if raw in ("s", "sim", "y", "yes"):
                enabled = True
            elif raw in ("n", "nao", "não", "no"):
                enabled = False
            else:
                enabled = current["enabled"]
        else:
            enabled = current["enabled"]
    if keep is None:
        if interactive:
            raw = input(f"Manter quantos backups? [{current['keep']}]: ").strip()
            keep = _int(raw, current["keep"]) if raw else current["keep"]
        else:
            keep = current["keep"]
    if include_raw is None:
        if interactive:
            default = "S" if current["include_raw"] else "n"
            raw = input(f"Incluir full-raw.json? [{default}] ").strip().lower()
            if raw in ("s", "sim", "y", "yes"):
                include_raw = True
            elif raw in ("n", "nao", "não", "no"):
                include_raw = False
            else:
                include_raw = current["include_raw"]
        else:
            include_raw = current["include_raw"]
    settings = save_settings(
        {
            "dir": dir,
            "enabled": enabled,
            "keep": keep,
            "include_raw": include_raw,
        }
    )
    print(
        f"backup: dir={settings['dir']} automático="
        f"{'sim' if settings['enabled'] else 'não'} "
        f"keep={settings['keep']} full-raw="
        f"{'sim' if settings['include_raw'] else 'não'}"
    )
    rc = apply_timer(settings)
    if rc != 0:
        save_settings({"enabled": current["enabled"]})
    return rc


def set_enabled(value):
    previous = load_settings()["enabled"]
    settings = save_settings({"enabled": bool(value)})
    rc = apply_timer(settings)
    if rc != 0:
        save_settings({"enabled": previous})
        return rc
    print(f"backup automático: {'habilitado' if value else 'desabilitado'}")
    return 0
