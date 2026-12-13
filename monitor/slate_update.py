# -*- coding: utf-8 -*-
"""Отдельный апдейтер Slate: ждёт выхода панели, применяет обновление и поднимает её.

Запускается из slate.py как detached-процесс (pythonw, без окна консоли), поэтому
модуль намеренно stdlib-only и НЕ импортирует другие модули Slate: он обязан
работать, даже если обновлённый код сломан.

Режимы (--mode):
  git      — файлы уже обновлены fast-forward слиянием; только ждём и перезапускаем;
  zip      — применяем подготовленный stage (monitor/.update-stage) поверх HOME;
  python   — меняем runtime/python на подготовленный runtime/python.new;
  restart  — без изменений файлов, только перезапуск (используется откатом).

Любая ошибка применения восстанавливает бэкап и всё равно пытается поднять Slate
(панель не должна остаться лежать). Процесс панели апдейтер не убивает: не вышла
за таймаут — отмена с записью в logs/update.log.

Белый список обновляемых файлов (только код и ассеты):
  monitor/*.py, monitor/web/**, llama-tray.py, llama-tray.vbs, llama-tray.ico.
Runtime-state (settings/state/provider/preset/api.key/logs/*.out), установщик и
payload не обновляются никогда.
"""
import hashlib
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import time

VERSION = 1
STAGE_DIR = ".update-stage"
MANIFEST = "manifest.json"
BACKUP_PREFIX = ".update-backup-"
BACKUP_JSON = "update-backup.json"
ARGV_JSON = ".update-argv.json"
LOG_REL = os.path.join("logs", "update.log")
SLATE_OUT_REL = os.path.join("logs", "slate.out")

EXIT_OK = 0
EXIT_ARGS = 2
EXIT_WAIT_TIMEOUT = 3
EXIT_APPLY_FAILED = 4
EXIT_RELAUNCH_FAILED = 5

WAIT_TIMEOUT = 60.0
POLL = 0.5

if os.name == "nt":
    CREATE_NO_WINDOW = 0x08000000
    DETACHED_PROCESS = 0x00000008
    CREATE_NEW_PROCESS_GROUP = 0x00000200
    STILL_ACTIVE = 259
else:                                       # та же константа для тестов/импорта
    CREATE_NO_WINDOW = 0
    DETACHED_PROCESS = 0
    CREATE_NEW_PROCESS_GROUP = 0
    STILL_ACTIVE = 0

CODE_FILES = ("llama-tray.py", "llama-tray.vbs", "llama-tray.ico")
_MODES = ("git", "zip", "python", "restart")


# ---------------------------------------------------------------- белый список

def _norm_rel(rel):
    p = str(rel or "").replace("\\", "/").strip()
    while p.startswith("./"):
        p = p[2:]
    return p.lstrip("/")


def is_code_path(rel):
    """Разрешён ли путь к обновлению: только код и ассеты Slate."""
    p = _norm_rel(rel)
    if not p or re.match(r"^[A-Za-z]:", p):
        return False
    parts = p.split("/")
    if any(part in ("", ".", "..") for part in parts):
        return False
    if p in CODE_FILES:
        return True
    if len(parts) == 2 and parts[0] == "monitor" and parts[1].endswith(".py"):
        return True
    if parts[0] == "monitor" and parts[1:2] == ["web"] and len(parts) > 2:
        return "__pycache__" not in parts
    return False


# ---------------------------------------------------------------- утилиты файлов

def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(262144), b""):
            h.update(chunk)
    return h.hexdigest()


def _inside(path, base):
    try:
        path = os.path.normcase(os.path.abspath(path))
        base = os.path.normcase(os.path.abspath(base))
        return os.path.commonpath([path, base]) == base
    except (ValueError, OSError):
        return False


def _read_json(path):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return None


def _write_json(path, data):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def find_repo_root(path):
    """Корень релиза Slate: сам каталог или единственная обёртка GitHub zipball."""
    path = os.path.abspath(str(path or "."))
    if os.path.isfile(os.path.join(path, "monitor", "slate.py")):
        return path
    try:
        children = sorted(os.listdir(path))
    except OSError:
        children = []
    for child in children:
        full = os.path.join(path, child)
        if os.path.isdir(full) and os.path.isfile(os.path.join(full, "monitor", "slate.py")):
            return full
    raise RuntimeError("в архиве нет monitor/slate.py: это не релиз Slate")


# ---------------------------------------------------------------- stage/бэкап

def stage_overlay(src_root, stage_dir, home=None, meta=None):
    """Скопировать из релиза только код/ассеты в stage и записать манифест."""
    root = find_repo_root(src_root)
    stage_dir = str(stage_dir)
    if os.path.exists(stage_dir):
        shutil.rmtree(stage_dir, ignore_errors=True)
    os.makedirs(stage_dir, exist_ok=True)
    files = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in ("__pycache__", ".git")]
        for name in filenames:
            full = os.path.join(dirpath, name)
            rel = _norm_rel(os.path.relpath(full, root))
            if not is_code_path(rel):
                continue
            dst = os.path.join(stage_dir, *rel.split("/"))
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copy2(full, dst)
            files.append({"path": rel, "sha256": sha256_file(dst),
                          "size": os.path.getsize(dst)})
    files.sort(key=lambda item: item["path"])
    manifest = {"version": VERSION, "source": str(src_root),
                "tag": str((meta or {}).get("tag") or ""),
                "created_at": time.time(), "files": files}
    _write_json(os.path.join(stage_dir, MANIFEST), manifest)
    return {"stage": stage_dir, "files": [f["path"] for f in files], "manifest": manifest}


def read_manifest(stage_dir):
    data = _read_json(os.path.join(str(stage_dir), MANIFEST))
    if not isinstance(data, dict) or not isinstance(data.get("files"), list):
        raise RuntimeError("нет манифеста обновления: %s" % os.path.join(str(stage_dir), MANIFEST))
    return data


def _backup_paths(home, backup):
    home = os.path.abspath(str(home))
    backup = str(backup or "")
    if not backup:
        stamp = time.strftime("%Y%m%d-%H%M%S")
        backup = os.path.join(home, "monitor", BACKUP_PREFIX + stamp)
        n = 1
        while os.path.exists(backup):
            backup = os.path.join(home, "monitor", BACKUP_PREFIX + stamp + "-" + str(n))
            n += 1
    return home, os.path.abspath(backup)


def apply_stage(home, stage, backup="", log=None):
    """Применить stage: бэкап заменяемых файлов, копирование, запись update-backup.json."""
    home, backup = _backup_paths(home, backup)
    manifest = read_manifest(stage)
    if not manifest["files"]:
        raise RuntimeError("stage пуст: нечего применять")
    os.makedirs(backup, exist_ok=True)
    created_path = os.path.join(backup, ".created.json")
    created = []
    _write_json(created_path, created)
    _write_json(os.path.join(backup, ".manifest.json"), manifest)
    applied = 0
    for item in manifest["files"]:
        rel = _norm_rel(item.get("path"))
        if not is_code_path(rel):
            raise RuntimeError("файл вне белого списка: %s" % rel)
        src = os.path.join(str(stage), *rel.split("/"))
        dst = os.path.join(home, *rel.split("/"))
        if not _inside(dst, home) or not os.path.isfile(src):
            raise RuntimeError("небезопасный или отсутствующий файл stage: %s" % rel)
        if item.get("sha256") and sha256_file(src) != item["sha256"]:
            raise RuntimeError("stage повреждён (sha256): %s" % rel)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        if os.path.isfile(dst):
            bdst = os.path.join(backup, *rel.split("/"))
            os.makedirs(os.path.dirname(bdst), exist_ok=True)
            shutil.copy2(dst, bdst)
        else:
            created.append(rel)
            _write_json(created_path, created)
        shutil.copy2(src, dst)
        applied += 1
        if log:
            log("применён %s" % rel)
    _write_json(os.path.join(home, "monitor", BACKUP_JSON), {
        "mode": "zip", "dir": os.path.basename(backup), "tag": manifest.get("tag") or "",
        "files": applied, "at": time.time()})
    return applied


def restore_backup(home, backup, log=None):
    """Вернуть файлы из бэкапа и убрать созданные обновлением."""
    home = os.path.abspath(str(home))
    backup = os.path.abspath(str(backup or ""))
    if not os.path.isdir(backup):
        raise RuntimeError("бэкап не найден: %s" % backup)
    restored = 0
    for dirpath, _dirnames, filenames in os.walk(backup):
        for name in filenames:
            if name.startswith("."):
                continue
            full = os.path.join(dirpath, name)
            rel = _norm_rel(os.path.relpath(full, backup))
            dst = os.path.join(home, *rel.split("/"))
            if not _inside(dst, home):
                continue
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copy2(full, dst)
            restored += 1
            if log:
                log("восстановлен %s" % rel)
    created = _read_json(os.path.join(backup, ".created.json")) or []
    for rel in created if isinstance(created, list) else []:
        rel = _norm_rel(rel)
        if not is_code_path(rel):
            continue
        try:
            os.remove(os.path.join(home, *rel.split("/")))
        except OSError:
            pass
    return restored


# ---------------------------------------------------------------- python swap

def swap_python(home, mover=None):
    """runtime/python.new -> runtime/python с бэкапом; при ошибке вернуть старый."""
    runtime = os.path.join(os.path.abspath(str(home)), "runtime")
    current = os.path.join(runtime, "python")
    staged = os.path.join(runtime, "python.new")
    if not os.path.isdir(staged):
        return {"applied": False, "reason": "нет runtime/python.new"}
    move = mover or shutil.move
    backup = ""
    if os.path.isdir(current):
        stamp = time.strftime("%Y%m%d-%H%M%S")
        backup = current + ".backup-" + stamp
        n = 1
        while os.path.exists(backup):
            backup = current + ".backup-" + stamp + "-" + str(n)
            n += 1
        move(current, backup)
    try:
        move(staged, current)
    except Exception:
        if backup and os.path.isdir(backup) and not os.path.isdir(current):
            try:
                move(backup, current)
            except Exception:
                pass
        raise
    return {"applied": True, "backup": backup,
            "python": os.path.join(current, "python.exe")}


# ---------------------------------------------------------------- ожидание/перезапуск

def pid_alive(pid):
    """Жив ли процесс. os.kill на Windows убивает, поэтому только WinAPI/ctypes."""
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if pid <= 0:
        return False
    if os.name != "nt":
        try:
            os.kill(pid, 0)
            return True
        except OSError:
            return False
    try:
        import ctypes
        k32 = ctypes.windll.kernel32
        handle = k32.OpenProcess(0x1000, False, pid)     # QUERY_LIMITED_INFORMATION
        if not handle:
            return False
        try:
            code = ctypes.c_ulong()
            if not k32.GetExitCodeProcess(handle, ctypes.byref(code)):
                return False
            return code.value == STILL_ACTIVE
        finally:
            k32.CloseHandle(handle)
    except Exception:
        return False


def port_free(port, host="127.0.0.1", timeout=0.35):
    try:
        port = int(port)
    except (TypeError, ValueError):
        return True
    if port <= 0:
        return True
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.settimeout(timeout)
    try:
        return sock.connect_ex((host, port)) != 0
    except OSError:
        return True
    finally:
        try:
            sock.close()
        except OSError:
            pass


def wait_slate_exit(pid, port, timeout=WAIT_TIMEOUT, poll=POLL, alive=None, free=None):
    """Дождаться, пока процесс Slate пропал И порт освободился. True — дождались."""
    alive = alive or pid_alive
    free = free or port_free
    deadline = time.time() + max(0.0, float(timeout or 0))
    while True:
        if not alive(pid) and free(port):
            return True
        if time.time() >= deadline:
            return False
        time.sleep(max(0.01, float(poll or 0.01)))


def load_argv(path):
    data = _read_json(str(path or ""))
    if isinstance(data, dict):
        argv = data.get("argv")
    elif isinstance(data, list):
        argv = data
    else:
        argv = None
    if not isinstance(argv, list):
        return []
    return [str(a) for a in argv]


def relaunch_slate(python_exe, home, argv_json="", popen=None, extra_args=None):
    """Поднять slate.py тем же интерпретатором и argv; вывод — в logs/slate.out."""
    home = os.path.abspath(str(home))
    monitor = os.path.join(home, "monitor")
    script = os.path.join(monitor, "slate.py")
    if not os.path.isfile(script):
        raise RuntimeError("slate.py не найден: %s" % script)
    args = load_argv(argv_json) if argv_json else []
    if extra_args:
        args = list(extra_args) + args
    out_path = os.path.join(home, SLATE_OUT_REL)
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    flags = CREATE_NO_WINDOW if os.name == "nt" else 0
    with open(out_path, "ab") as out:
        out.write(("\n--- перезапуск %s ---\n"
                   % time.strftime("%Y-%m-%d %H:%M:%S")).encode("utf-8"))
        out.flush()
        proc = (popen or subprocess.Popen)(
            [str(python_exe or sys.executable), script] + args,
            cwd=monitor, stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT,
            creationflags=flags, close_fds=True)
    return proc


# ---------------------------------------------------------------- лог/CLI

def logger(home):
    path = os.path.join(os.path.abspath(str(home)), LOG_REL)
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
    except OSError:
        pass

    def log(message):
        line = "[%s] %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), message)
        try:
            with open(path, "a", encoding="utf-8") as fh:
                fh.write(line)
        except OSError:
            pass
        try:
            sys.stderr.write(line)
        except Exception:
            pass

    return log


def parse_args(argv):
    opts = {"pid": 0, "port": 0, "mode": "git", "stage": "", "backup": "",
            "python": "", "home": "", "argv_json": "", "timeout": WAIT_TIMEOUT}
    keys = {"--pid": "pid", "--port": "port", "--mode": "mode", "--stage": "stage",
            "--backup": "backup", "--python": "python", "--home": "home",
            "--argv-json": "argv_json", "--timeout": "timeout"}
    i = 0
    while i < len(argv):
        arg = str(argv[i])
        if arg in keys and i + 1 < len(argv):
            key, value = keys[arg], str(argv[i + 1])
            if key in ("pid", "port"):
                opts[key] = int(value)
            elif key == "timeout":
                opts[key] = float(value)
            else:
                opts[key] = value
            i += 2
            continue
        if arg in ("-h", "--help"):
            opts["help"] = True
            i += 1
            continue
        raise ValueError("неизвестный аргумент: %s" % arg)
    if opts["mode"] not in _MODES:
        raise ValueError("неизвестный режим: %s (нужен git|zip|python|restart)" % opts["mode"])
    if not opts["home"]:
        raise ValueError("не указан --home")
    return opts


def run(opts):
    """Один цикл апдейтера. Возвращает код выхода; ничего не убивает."""
    home = os.path.abspath(str(opts.get("home") or "."))
    mode = str(opts.get("mode") or "git")
    log = logger(home)
    log("апдейтер запущен: mode=%s pid=%s port=%s (таймаут %ss)"
        % (mode, opts.get("pid"), opts.get("port"), opts.get("timeout")))
    try:
        exited = wait_slate_exit(opts.get("pid") or 0, opts.get("port") or 0,
                                 timeout=opts.get("timeout") or WAIT_TIMEOUT)
    except Exception as exc:
        log("ошибка ожидания выхода Slate: %s - отмена" % exc)
        return EXIT_WAIT_TIMEOUT
    if not exited:
        log("Slate не завершился за %ss: отмена, процесс не убиваем"
            % (opts.get("timeout") or WAIT_TIMEOUT))
        return EXIT_WAIT_TIMEOUT
    log("Slate завершился, применяю обновление (mode=%s)" % mode)
    apply_error = ""
    try:
        if mode == "zip" and opts.get("stage"):
            count = apply_stage(home, opts["stage"], opts.get("backup") or "", log=log)
            log("применено файлов: %s" % count)
            shutil.rmtree(opts["stage"], ignore_errors=True)
        staged_python = os.path.join(home, "runtime", "python.new")
        if os.path.isdir(staged_python):
            log("найден runtime/python.new: применяю Python")
            done = swap_python(home)
            if done.get("applied"):
                log("Python заменён, бэкап: %s" % (os.path.basename(done.get("backup") or "")))
    except Exception as exc:
        apply_error = str(exc) or exc.__class__.__name__
        log("ошибка применения: %s - восстанавливаю бэкап" % apply_error)
        try:
            if opts.get("backup"):
                restored = restore_backup(home, opts["backup"], log=log)
                log("восстановлено файлов: %s" % restored)
            else:
                log("бэкап не задан: восстанавливать нечего")
        except Exception as exc2:
            log("ошибка восстановления бэкапа: %s" % exc2)
    try:
        relaunch_slate(opts.get("python") or sys.executable, home,
                       opts.get("argv_json") or "")
        log("Slate перезапущен" + (" (после ошибки применения)" if apply_error else ""))
    except Exception as exc:
        log("не удалось перезапустить Slate: %s" % exc)
        return EXIT_RELAUNCH_FAILED
    if apply_error:
        return EXIT_APPLY_FAILED
    return EXIT_OK


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    try:
        opts = parse_args(argv)
    except Exception as exc:
        sys.stderr.write("slate_update: %s\n" % exc)
        return EXIT_ARGS
    if opts.get("help"):
        sys.stdout.write(__doc__ or "")
        return EXIT_OK
    return run(opts)


if __name__ == "__main__":
    sys.exit(main())