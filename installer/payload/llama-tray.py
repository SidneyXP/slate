# -*- coding: utf-8 -*-
"""
llama-tray.py - трей-лаунчер стека локального инференса (llama-server + Slate).

Зачем: раньше stack-up.ps1 / slate-restart.ps1 поднимали процессы через
WMI (Win32_Process.Create), потому что Start-Process из-под OpenCode
убивается job-объектом shell. Но WMI-Cmd плодит ВИДИМЫЕ окна cmd /
Windows Terminal - именно они и висели на экране.

Здесь всё наоборот:
  * сам трей запускается как pythonw (GUI-подсистема, окна нет вообще)
    - хоть через WMI, хоть двойным кликом по llama-tray.vbs;
  * дети (cmd /c start-engine.bat, cmd /c slate-run.bat) стартуют из
    pythonw с CREATE_NO_WINDOW - консоли у них нет, окон нет;
  * трей переживает закрытие любого терминала.

Зависимости:  pip install --user pystray   (pillow уже стоит в системе)

Режимы:
  pythonw llama-tray.py                   - трей + авто-старт стека (если не поднят)
  pythonw llama-tray.py --no-autostart-stack
                                          - трей без авто-старта (подхватывает поднятое)
  pythonw llama-tray.py --restart-slate   - только перезапуск Slate и выход
  pythonw llama-tray.py --restart-stack   - перезапуск всего стека и выход
  pythonw llama-tray.py --stop-stack      - остановить стек и выйти (для uninstall)

Двойной клик по иконке в трее -> панель Slate http://127.0.0.1:8090/
Выход из трея НЕ останавливает серверы - они продолжают работать скрыто.
Лог самого трея: logs/tray.log

macOS (опционально, installer/mac):
  * Slate управляется через LaunchAgent org.slate.panel (launchctl
    bootstrap/bootout, запасной путь - load/unload); если агент не поднял
    порт, трей запускает slate-run.sh напрямую;
  * автозапуск трея - LaunchAgent org.slate.tray, тумблер правит RunAtLoad
    в plist (VBS на mac нет);
  * владелец процесса определяется psutil по cmdline под каталогом установки
    (CIM/netstat/taskkill на mac недоступны);
  * зависимости: pystray, pyobjc-framework-Cocoa, pyobjc-framework-Quartz,
    Pillow, psutil (pip install ...; см. installer/mac/README.md). Без
    pystray/PIL CLI-режимы (--start-stack и т.п.) работают headless, трей -
    нет; без psutil владение процессом не проверяется (ничего не убиваем);
  * остановка движка best-effort: SIGTERM только своим llama-server/strata
    (проверка владения до сигнала), чужие процессы не трогаются.
"""
import ctypes
import logging
import os
import signal
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path

BASE = Path(os.environ.get("SLATE_HOME") or Path(__file__).resolve().parent)
LOG_FILE = BASE / "logs" / "tray.log"
LLAMA_DIR = BASE
LLAMA_BAT = BASE / "start-engine.bat"
LLAMA_PORT = 8082
LLAMA_LOG = BASE / "logs" / "server.log"
SLATE_DIR = BASE / "monitor"
SLATE_BAT = SLATE_DIR / "slate-run.bat"
SLATE_PORT = 8090
SLATE_LOG = SLATE_DIR / "slate.out"
SLATE_URL = "http://127.0.0.1:8090/"
SLATE_SH = BASE / "slate-run.sh"          # mac/posix entry point (install.command)
TRAY_ICON_PNG = BASE / "tray-icon.png"    # optional template icon (installer/mac/make-icon.py)
PANEL_LABEL = "org.slate.panel"           # service LaunchAgent (install.command)
TRAY_LABEL = "org.slate.tray"             # tray autostart LaunchAgent (--with-tray)
LOG_DIR = BASE / "logs"

# "nt" (Windows), "darwin" (macOS) или иное POSIX-имя. Тесты подменяют
# переменную, чтобы прогнать darwin-ветки на Windows без реального launchctl.
PLATFORM = ("nt" if sys.platform.startswith("win") else
            "darwin" if sys.platform == "darwin" else sys.platform)


def is_windows():
    return PLATFORM == "nt"


def is_macos():
    return PLATFORM == "darwin"


# POSIX-сигналы: SIGKILL на Windows отсутствует, но _terminate_posix
# вызывается только в darwin-ветке; константы нужны и platform-стабам в тестах.
SIGTERM = getattr(signal, "SIGTERM", 15)
SIGKILL = getattr(signal, "SIGKILL", 9)


CREATE_NO_WINDOW = 0x08000000
CREATE_NEW_PROCESS_GROUP = 0x00000200
_HIDDEN_FLAGS = CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP

# Tray manages Slate (control plane). Engine lifecycle is owned by Slate/model-load;
# tray must NOT start llama engine separately as main path.
SERVICES = {
    "slate": {"port": SLATE_PORT, "bat": SLATE_BAT, "cwd": SLATE_DIR},
}
# Engine info kept for read-only status and best-effort stop (no start path).
ENGINE = {"name": "llama", "port": LLAMA_PORT, "bat": LLAMA_BAT, "cwd": LLAMA_DIR}

_op_lock = threading.RLock()
_spawned = {"slate": None}   # pid of cmd wrapper launched by tray
_stop_event = threading.Event()
_icon = None
_mutex_handle = None


def setup_logging():
    LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        filename=str(LOG_FILE), level=logging.INFO, encoding="utf-8",
        format="%(asctime)s %(levelname)s %(message)s", force=True)


setup_logging()
try:
    import pystray
    from PIL import Image, ImageDraw, ImageFont
except Exception as _exc:  # pragma: no cover - зависит от окружения
    pystray = None
    Image = ImageDraw = ImageFont = None
    logging.exception("не смог импортировать pystray/PIL: %s", _exc)


def show_error(text):
    if is_macos():
        # osascript не требует Tk/AppKit в интерпретаторе трея.
        message = text.replace("\\", "\\\\").replace('"', '\\"')
        try:
            subprocess.run(
                ["osascript", "-e",
                 'display alert "Slate" message "%s" as critical' % message],
                capture_output=True, timeout=15)
            return
        except Exception:
            logging.error(text)
            return
    try:
        ctypes.windll.user32.MessageBoxW(None, text, "Slate", 0x10)
    except Exception:
        logging.error(text)


def port_open(port, timeout=0.4):
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=timeout):
            return True
    except OSError:
        return False


_psutil_missing_logged = False


def _psutil_module():
    """psutil или None (на mac он нужен для владельцев процессов)."""
    global _psutil_missing_logged
    try:
        import psutil
        return psutil
    except Exception:
        if not _psutil_missing_logged:
            _psutil_missing_logged = True
            logging.exception("psutil недоступен - владение процессами не проверить")
        return None


def _posix_process_info(pid):
    """(name, cmdline, exe) через psutil; ('','','') при неудаче/без psutil."""
    psutil = _psutil_module()
    if psutil is None:
        return "", "", ""
    try:
        proc = psutil.Process(int(pid))
        cmd = " ".join(str(x) for x in (proc.cmdline() or []))
        return (str(proc.name() or ""), cmd, str(proc.exe() or ""))
    except Exception:
        return "", "", ""


def posix_processes():
    """Список (pid, name, cmdline, exe) всех процессов; [] без psutil.

    На Windows не нужен: CIM-ветки остаются как были.
    """
    psutil = _psutil_module()
    if psutil is None:
        return []
    rows = []
    try:
        iterator = psutil.process_iter(["pid", "name", "cmdline", "exe"])
    except Exception:
        logging.exception("psutil.process_iter не отработал")
        return []
    for proc in iterator:
        try:
            info = proc.info or {}
            cmd = info.get("cmdline") or []
            rows.append((int(info.get("pid") or 0),
                         str(info.get("name") or ""),
                         " ".join(str(x) for x in cmd),
                         str(info.get("exe") or "")))
        except Exception:
            continue
    return rows


def _pid_by_port_posix(port):
    """PID слушателя порта на mac: psutil.net_connections, запасной путь - lsof."""
    psutil = _psutil_module()
    if psutil is not None:
        try:
            for conn in psutil.net_connections(kind="inet"):
                laddr = getattr(conn, "laddr", None)
                if (conn.status == getattr(psutil, "CONN_LISTEN", "LISTEN")
                        and laddr and int(getattr(laddr, "port", 0)) == int(port)
                        and conn.pid):
                    return int(conn.pid)
        except Exception:
            logging.exception("psutil.net_connections не отработал")
    try:
        out = subprocess.run(
            ["lsof", "-nP", "-iTCP:%d" % int(port), "-sTCP:LISTEN", "-t"],
            capture_output=True, encoding="ascii", errors="replace",
            timeout=10).stdout or ""
    except Exception:
        logging.exception("lsof не отработал")
        return None
    for line in out.splitlines():
        line = line.strip()
        if line.isdigit():
            return int(line)
    return None


def pid_by_port(port):
    """PID процесса, слушающего порт, или None (netstat -ano / psutil / lsof)."""
    if is_macos():
        return _pid_by_port_posix(port)
    try:
        out = subprocess.run(
            ["netstat", "-ano", "-p", "TCP"], capture_output=True,
            encoding="ascii", errors="replace",
            timeout=10, creationflags=CREATE_NO_WINDOW).stdout
    except Exception:
        logging.exception("netstat не отработал")
        return None
    for line in out.splitlines():
        parts = line.split()
        # TCP  127.0.0.1:8082  0.0.0.0:0  LISTENING  10052
        if len(parts) >= 5 and parts[0] == "TCP" and parts[3] == "LISTENING":
            if parts[1].rsplit(":", 1)[-1] == str(port):
                try:
                    return int(parts[4])
                except ValueError:
                    return None
    return None


def _signal_pid(pid, sig):
    os.kill(int(pid), sig)


def _pid_alive(pid):
    try:
        os.kill(int(pid), 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


def _terminate_posix(pid, timeout=5.0):
    """SIGTERM, ожидание, затем SIGKILL. Вызывать только после проверки владения."""
    try:
        _signal_pid(pid, SIGTERM)
    except Exception:
        logging.exception("SIGTERM %s не отработал", pid)
        return
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not _pid_alive(pid):
            return
        time.sleep(0.1)
    try:
        _signal_pid(pid, SIGKILL)
    except Exception:
        logging.exception("SIGKILL %s не отработал", pid)


def kill_pid_tree(pid):
    if not pid:
        return
    if is_macos():
        _terminate_posix(pid)
        return
    try:
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"],
                       capture_output=True, timeout=15,
                       creationflags=CREATE_NO_WINDOW)
    except Exception:
        logging.exception("taskkill %s не отработал", pid)


def process_info(pid):
    """(Name, CommandLine, ExecutablePath) процесса; ('','','') при неудаче.

    Windows - CIM (Win32_Process), macOS - psutil (CIM/lsof-обвязки нет).
    """
    if not pid:
        return "", "", ""
    if is_macos():
        return _posix_process_info(pid)
    ps = ('Get-CimInstance Win32_Process -Filter "ProcessId=%d" | '
          'Select-Object Name,CommandLine,ExecutablePath | ConvertTo-Json -Compress') % int(pid)
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps], capture_output=True,
            encoding="ascii", errors="replace", timeout=15,
            creationflags=CREATE_NO_WINDOW).stdout or ""
    except Exception:
        logging.exception("CIM-запрос процесса %s не отработал", pid)
        return "", "", ""
    try:
        import json
        d = json.loads(out.strip() or "{}")
    except ValueError:
        return "", "", ""
    if isinstance(d, list):
        d = d[0] if d else {}
    if not isinstance(d, dict):
        return "", "", ""
    return (str(d.get("Name") or ""), str(d.get("CommandLine") or ""),
            str(d.get("ExecutablePath") or ""))


def _our_python():
    """Интерпретатор из python.path (его пишет установщик), '' если файла нет."""
    try:
        return (BASE / "python.path").read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def _under_base_posix(path):
    """Путь (уже lower, с '/') равен каталогу установки или лежит внутри него."""
    base = str(BASE).replace("\\", "/").lower().rstrip("/")
    value = (path or "").replace("\\", "/").lower()
    return bool(value) and (value == base or value.startswith(base + "/"))


def _posix_owns(name, cmd, exe, kind):
    """Наш ли процесс (kind: 'slate' | 'engine') на macOS - без CIM.

    Признаки те же, что на Windows: имя исполняемого файла и путь/cmdline под
    каталогом установки. Для относительного `python -u slate.py` из monitor
    интерпретатор сверяется с python.path.
    """
    name_l = (name or "").replace("\\", "/").lower().rsplit("/", 1)[-1]
    cmd_l = (cmd or "").replace("\\", "/").lower()
    exe_l = (exe or "").replace("\\", "/").lower()
    base_l = str(BASE).replace("\\", "/").lower().rstrip("/")
    if kind == "engine":
        # llama-server (llama.cpp) или strata* (Strata control/engine).
        if not (name_l.startswith("llama-server") or "strata" in name_l):
            return False
        return _under_base_posix(exe_l) or (bool(base_l) and base_l in cmd_l)
    if "slate.py" not in cmd_l:
        return False
    if _under_base_posix(exe_l) or (bool(base_l) and base_l in cmd_l):
        return True
    py = _our_python().replace("\\", "/").lower()
    if py:
        py_dir = os.path.dirname(py)
        first = cmd.split('"')[1] if cmd.startswith('"') else (cmd.split(" ") or [""])[0]
        first_l = first.replace("\\", "/").lower()
        ours = first_l in (py, py_dir + "/python3", py_dir + "/python")
        if ours and (BASE / "monitor" / "slate.py").exists():
            return True
    return False


def is_own_owner(pid, kind):
    """Наш ли процесс на порту (kind: 'slate' | 'engine').

    Чужой процесс на нашем порту нельзя ни подхватывать, ни убивать.
    Признаки: cmdline содержит slate.py / llama-server.exe И путь под нашим
    каталогом установки; для относительного запуска (slate-run.bat:
    `python -u slate.py` из monitor) интерпретатор сверяется с python.path
    и наличием monitor\\slate.py в нашей папке.

    macOS: те же правила, но данные о процессе берутся из psutil
    (CIM в POSIX-ветке не используется).
    """
    if is_macos():
        name, cmd, exe = process_info(pid)
        return _posix_owns(name, cmd, exe, kind)
    name, cmd, exe_path = process_info(pid)
    cmd_l = (cmd or "").lower()
    base_l = str(BASE).lower().rstrip("\\/")
    if kind == "engine":
        if not (name or "").lower().startswith("llama-server"):
            return False
        if exe_path and exe_path.lower().startswith(base_l + os.sep):
            return True
        return base_l in cmd_l
    if "slate.py" not in cmd_l:
        return False
    if base_l in cmd_l or (exe_path and exe_path.lower().startswith(base_l + os.sep)):
        return True
    py = _our_python().lower()
    if py:
        py_dir = os.path.dirname(py)
        first = cmd.split('"')[1] if cmd.startswith('"') else (cmd.split(" ") or [""])[0]
        first_l = first.lower()
        ours = first_l in (py, os.path.join(py_dir, "python.exe"),
                           os.path.join(py_dir, "pythonw.exe"))
        if ours and (BASE / "monitor" / "slate.py").exists():
            return True
    return False


def wait_port(port, want_open, timeout=15.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if port_open(port) == want_open:
            return True
        time.sleep(0.5)
    return port_open(port) == want_open


def _service_process_running(name):
    """Жив ли процесс сервиса (даже если порт ещё не открылся - модель грузится)."""
    if is_macos():
        kind = "engine" if name == "llama" else "slate"
        return any(_posix_owns(pname, cmd, exe, kind)
                   for _pid, pname, cmd, exe in posix_processes())
    if name == "llama":
        filt, needle = "Name='llama-server.exe'", None
    else:
        filt, needle = "Name='python.exe'", "slate.py"
    ps = ('Get-CimInstance Win32_Process -Filter "' + filt + '"'
          ' | Select-Object ProcessId,CommandLine | ConvertTo-Csv -NoTypeInformation')
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps], capture_output=True,
            encoding="ascii", errors="replace", timeout=15,
            creationflags=CREATE_NO_WINDOW).stdout or ""
    except Exception:
        logging.exception("проверка процесса %s не отработала", name)
        return False
    for line in out.splitlines()[1:]:
        if needle and needle not in line:
            continue
        first = line.split(",", 1)[0].strip().strip('"')
        if first.isdigit():
            return True
    return False


def user_uid():
    """UID текущего пользователя (на Windows для тестов darwin-ветки - 0)."""
    getuid = getattr(os, "getuid", None)
    try:
        return int(getuid()) if getuid else 0
    except Exception:
        return 0


def home_dir():
    """Домашний каталог: $HOME (mac/posix), иначе Path.home() (Windows)."""
    return Path(os.environ.get("HOME") or str(Path.home()))


def launch_agents_dir():
    return home_dir() / "Library" / "LaunchAgents"


def panel_agent_path():
    return launch_agents_dir() / (PANEL_LABEL + ".plist")


def tray_agent_path():
    return launch_agents_dir() / (TRAY_LABEL + ".plist")


def _launchctl(*args, timeout=15):
    """launchctl для mac; на Windows никогда не вызывается, тесты подменяют."""
    try:
        return subprocess.run(["launchctl", *args], capture_output=True,
                              encoding="ascii", errors="replace",
                              timeout=timeout)
    except Exception:
        logging.exception("launchctl %s не отработал", " ".join(str(a) for a in args))
        return None


def _launchctl_ok(cp):
    return cp is not None and getattr(cp, "returncode", 1) == 0


def launchd_start_panel():
    """Поднять панель через LaunchAgent org.slate.panel. True = launchd принял."""
    plist = panel_agent_path()
    if not plist.exists():
        return False
    uid = user_uid()
    if _launchctl_ok(_launchctl("bootstrap", "gui/%d" % uid, str(plist))):
        return True
    # Запасной путь для старых macOS / уже загруженного агента.
    return _launchctl_ok(_launchctl("load", "-w", str(plist)))


def launchd_stop_panel():
    """Остановить панель через launchd (bootout, затем legacy unload)."""
    uid = user_uid()
    if _launchctl_ok(_launchctl("bootout", "gui/%d/%s" % (uid, PANEL_LABEL))):
        return True
    return _launchctl_ok(_launchctl("unload", str(panel_agent_path())))


def _start_service_macos(name):
    """macOS: LaunchAgent org.slate.panel, при неудаче - прямой slate-run.sh."""
    cfg = SERVICES[name]
    if launchd_start_panel():
        if wait_port(cfg["port"], True, timeout=20.0):
            logging.info("%s запущен через LaunchAgent %s", name, PANEL_LABEL)
            _spawned[name] = None
            return True
        if _service_process_running(name):
            logging.info("%s уже запущен через LaunchAgent (порт ещё не открыт) - не дублирую", name)
            return False
        logging.error("LaunchAgent %s не поднял порт %s - запускаю slate-run.sh напрямую",
                      PANEL_LABEL, cfg["port"])
    elif panel_agent_path().exists():
        logging.error("launchctl не принял %s - запускаю slate-run.sh напрямую",
                      panel_agent_path())
    if not SLATE_SH.exists():
        logging.error("%s: нет %s", name, SLATE_SH)
        return False
    try:
        proc = subprocess.Popen(
            [str(SLATE_SH)], cwd=str(cfg["cwd"]),
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, start_new_session=True, close_fds=True)
    except Exception:
        logging.exception("%s: не удалось запустить %s", name, SLATE_SH)
        return False
    _spawned[name] = proc.pid
    logging.info("%s запущен напрямую: pid=%s %s", name, proc.pid, SLATE_SH)
    return True


def start_service(name):
    """Запустить сервис скрыто, если порт ещё не слушает. True = запустили мы.

    Порт занят ЧУЖИМ процессом - не подхватываем и не запускаем поверх.
    """
    cfg = SERVICES[name]
    kind = "engine" if name == "llama" else "slate"
    with _op_lock:
        if port_open(cfg["port"]):
            owner = pid_by_port(cfg["port"])
            if owner and is_own_owner(owner, kind):
                logging.info("%s уже слушает %s - подхватываю (не перезапускаю)",
                             name, cfg["port"])
                _spawned[name] = None
                return False
            logging.error("порт %s занят чужим процессом (pid %s) - не подхватываю и не запускаю %s",
                          cfg["port"], owner, name)
            return False
        if _service_process_running(name):
            logging.info("%s процесс уже запущен (модель ещё грузится?) - не дублирую", name)
            return False
        if is_macos():
            return _start_service_macos(name)
        if not cfg["bat"].exists():
            logging.error("%s: нет bat-файла %s", name, cfg["bat"])
            return False
        proc = subprocess.Popen(
            ["cmd.exe", "/c", str(cfg["bat"])], cwd=str(cfg["cwd"]),
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, creationflags=_HIDDEN_FLAGS,
            close_fds=True)
        _spawned[name] = proc.pid
        logging.info("%s запущен скрыто: cmd pid=%s bat=%s",
                     name, proc.pid, cfg["bat"])
        return True


def stop_service(name):
    cfg = SERVICES[name]
    kind = "engine" if name == "llama" else "slate"
    with _op_lock:
        if is_macos() and name == "slate":
            launchd_stop_panel()
        owner = pid_by_port(cfg["port"])
        spawned = _spawned.get(name)
        logging.info("stop %s: owner pid=%s, spawned cmd pid=%s",
                     name, owner, spawned)
        if spawned and spawned != owner:
            kill_pid_tree(spawned)
        if owner:
            if is_own_owner(owner, kind):
                kill_pid_tree(owner)
            else:
                logging.error("порт %s занят чужим процессом (pid %s) - не убиваю",
                              cfg["port"], owner)
        _spawned[name] = None
        wait_port(cfg["port"], False, timeout=5.0)


def stop_engine():
    """Best-effort stop of engine process by port. Never starts engine.

    Чужой процесс на порту движка не убиваем. На macOS после проверки
    владельца по порту дополнительно SIGTERM только своим llama-server/
    strata-процессам (psutil, cmdline под каталогом установки).
    """
    with _op_lock:
        owner = pid_by_port(ENGINE["port"])
        logging.info("stop engine: owner pid=%s", owner)
        stopped = set()
        if owner:
            if is_own_owner(owner, "engine"):
                kill_pid_tree(owner)
                stopped.add(int(owner))
            else:
                logging.error("порт %s занят чужим процессом (pid %s) - не убиваю",
                              ENGINE["port"], owner)
        if is_macos():
            for pid, pname, cmd, exe in posix_processes():
                try:
                    pid = int(pid)
                except (TypeError, ValueError):
                    continue
                if pid in stopped or pid == os.getpid():
                    continue
                if _posix_owns(pname, cmd, exe, "engine"):
                    logging.info("stop engine: SIGTERM owned pid=%s (%s)", pid, pname)
                    kill_pid_tree(pid)
                    stopped.add(pid)
        wait_port(ENGINE["port"], False, timeout=10.0)


def start_stack():
    # Control-plane only: start Slate. Engine is started by Slate on model load.
    start_service("slate")


def stop_stack():
    # Stop control plane; also best-effort stop engine so "stop everything" works.
    stop_engine()
    stop_service("slate")


def restart_stack():
    # Restart control plane only. Does not start engine directly.
    stop_service("slate")
    wait_port(SLATE_PORT, False, timeout=10.0)
    start_service("slate")


def restart_slate():
    stop_service("slate")
    wait_port(SLATE_PORT, False, timeout=10.0)
    start_service("slate")


# --- автозапуск при входе в Windows (включается из меню трея) ---

def startup_vbs_path():
    appdata = os.environ.get("APPDATA", "")
    return (Path(appdata) / "Microsoft" / "Windows" / "Start Menu"
            / "Programs" / "Startup" / "llama-tray.vbs")


def vbs_content():
    pythonw = Path(sys.executable).with_name("pythonw.exe")
    if not pythonw.exists():
        pythonw = Path(sys.executable)
    command = '"%s" "%s"' % (pythonw, Path(__file__).resolve())
    escaped = command.replace('"', '""')
    return 'CreateObject("WScript.Shell").Run "%s", 0, False\n' % escaped


def autostart_label():
    return "Autostart at login" if is_macos() else "Autostart with Windows"


def _plistlib():
    import plistlib
    return plistlib


def tray_plist_content(run_at_load=True):
    """org.slate.tray LaunchAgent: трей при логине (mac, без VBS)."""
    plistlib = _plistlib()
    data = {
        "Label": TRAY_LABEL,
        "ProgramArguments": [str(Path(sys.executable)), str(Path(__file__).resolve())],
        "WorkingDirectory": str(BASE),
        "EnvironmentVariables": {"SLATE_HOME": str(BASE)},
        "RunAtLoad": bool(run_at_load),
        "KeepAlive": False,
        "StandardOutPath": str(LOG_DIR / "tray-launchd.out"),
        "StandardErrorPath": str(LOG_DIR / "tray-launchd.err"),
        "ProcessType": "Interactive",
    }
    return plistlib.dumps(data).decode("utf-8")


def tray_run_at_load():
    """RunAtLoad из ~/Library/LaunchAgents/org.slate.tray.plist (False если нет)."""
    path = tray_agent_path()
    if not path.exists():
        return False
    try:
        data = _plistlib().loads(path.read_bytes())
    except Exception:
        logging.exception("не разобрал %s", path)
        return False
    return bool(isinstance(data, dict) and data.get("RunAtLoad"))


def set_tray_run_at_load(on):
    """Тумблер автозапуска трея: правит RunAtLoad в plist (создаёт при включении)."""
    path = tray_agent_path()
    on = bool(on)
    if not path.exists() and not on:
        logging.info("автозапуск трея уже выключен: %s", path)
        return False
    text = None
    if path.exists():
        try:
            data = _plistlib().loads(path.read_bytes())
        except Exception:
            logging.exception("не разобрал %s - перезаписываю", path)
            data = None
        if isinstance(data, dict):
            data["RunAtLoad"] = on
            text = _plistlib().dumps(data).decode("utf-8")
    if text is None:
        text = tray_plist_content(on)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    logging.info("автозапуск трея (LaunchAgent %s) RunAtLoad=%s: %s",
                 TRAY_LABEL, on, path)
    return True


def autostart_enabled():
    if is_macos():
        return tray_run_at_load()
    return startup_vbs_path().exists()


def set_autostart(on):
    if is_macos():
        set_tray_run_at_load(on)
        return
    path = startup_vbs_path()
    if on:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(vbs_content(), encoding="utf-8")
        logging.info("автозапуск включён: %s", path)
    else:
        path.unlink(missing_ok=True)
        logging.info("автозапуск выключен: %s", path)


# --- статусы, иконки, обновление трея ---

def port_states():
    return port_open(LLAMA_PORT), port_open(SLATE_PORT)

def provider_label():
    try:
        p = BASE / "monitor" / "provider.json"
        if p.exists():
            import json
            d = json.loads(p.read_text(encoding="utf-8"))
            if d.get("provider") == "strata":
                return "Strata :%s" % (d.get("strata_port") or 8081)
    except Exception:
        pass
    return "llama.cpp :%s" % LLAMA_PORT



def any_up(item=None):
    return any(port_states())


def all_up(item=None):
    return all(port_states())


def _ownership_note(port, kind):
    """macOS: пометка владельца порта для статуса ('' на Windows/если порт закрыт)."""
    if not is_macos() or not port_open(port):
        return ""
    owner = pid_by_port(port)
    if not owner:
        return ""
    return (" [own %s]" % owner) if is_own_owner(owner, kind) else (" [foreign %s]" % owner)


def tooltip_text():
    llama_up, slate_up = port_states()
    if is_macos():
        return ("Slate (control plane)\n"
                "Slate :8090 - %s%s\nEngine :%s - %s%s (model-load)"
                % ("OK" if slate_up else "stopped", _ownership_note(SLATE_PORT, "slate"),
                   LLAMA_PORT,
                   "OK" if llama_up else "stopped", _ownership_note(LLAMA_PORT, "engine")))
    return ("Slate (control plane)\n"
            "Slate :8090 - %s\nEngine :%s - %s (model-load)"
            % ("OK" if slate_up else "stopped",
               LLAMA_PORT,
               "OK" if llama_up else "stopped"))



def status_menu_text(item=None):
    llama_up, slate_up = port_states()
    prov = provider_label()
    if is_macos():
        return ("Slate :8090 %s%s | %s %s%s" % (
            "OK" if slate_up else "down", _ownership_note(SLATE_PORT, "slate"),
            prov,
            "OK" if llama_up else "down", _ownership_note(LLAMA_PORT, "engine")))
    return ("Slate :8090 %s | %s %s" % (
        "OK" if slate_up else "down",
        prov,
        "OK" if llama_up else "down"))



def _mac_template_image():
    """PNG-шаблон из install.command (tray-icon.png), если он есть."""
    if Image is None or not TRAY_ICON_PNG.exists():
        return None
    try:
        return Image.open(TRAY_ICON_PNG).convert("RGBA")
    except Exception:
        logging.exception("не прочитал %s", TRAY_ICON_PNG)
        return None


def make_icon_image(state):
    """state: 'ok' оба вверх, 'part' один, 'down' оба легли."""
    if is_macos():
        return _make_mac_icon_image(state)
    color = {"ok": (67, 209, 124, 255),
             "part": (242, 178, 52, 255),
             "down": (150, 155, 163, 255)}[state]
    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    draw.rounded_rectangle([4, 4, 60, 60], radius=14,
                           fill=(32, 36, 43, 255), outline=color, width=5)
    try:
        font = ImageFont.load_default(size=34)
    except TypeError:
        font = ImageFont.load_default()
    draw.text((32, 35), "L", fill=(255, 255, 255, 255), font=font, anchor="mm")
    return img


def _make_mac_icon_image(state):
    """Menu bar: монохромный template-глиф (цветные иконки Windows не годятся).

    Приоритет - PNG, сгенерированный installer/mac/make-icon.py; иначе рисуем
    альфа-глиф PIL-ом. PIL отсутствует -> None (main объяснит, чего не хватает).
    """
    template = _mac_template_image()
    if template is not None:
        return template
    if Image is None:
        return None
    alpha = {"ok": 255, "part": 170, "down": 110}.get(state, 170)
    ink = (0, 0, 0, alpha)
    img = Image.new("RGBA", (44, 44), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    draw.rounded_rectangle([5, 5, 39, 39], radius=10, outline=ink, width=4)
    try:
        font = ImageFont.load_default(size=24)
    except TypeError:
        font = ImageFont.load_default()
    draw.text((22, 23), "L", fill=ink, font=font, anchor="mm")
    return img


def icon_image(state):
    """Картинка для pystray или None (нет Pillow) - text-only режим невозможен."""
    if Image is None:
        return None
    return make_icon_image(state)


def state_key():
    engine_up, slate_up = port_states()
    if slate_up and engine_up:
        return "ok"
    if slate_up:
        return "part"  # control plane up, engine not loaded (normal idle)
    if engine_up:
        return "part"
    return "down"



def refresh_loop(icon):
    last = None
    while not _stop_event.is_set():
        try:
            key = state_key()
            if key != last:
                last = key
                image = icon_image(key)
                if image is not None:
                    icon.icon = image
                icon.title = tooltip_text()
                icon.update_menu()
        except Exception:
            logging.exception("refresh_loop")
        _stop_event.wait(5.0)


# --- действия меню трея ---

def notify(message):
    if _icon is not None:
        try:
            _icon.notify(message, "Slate")
        except Exception:
            logging.exception("notify: %s", message)


def act_open_slate(icon, item):
    webbrowser.open(SLATE_URL)


def act_start(icon, item):
    start_stack()
    notify("Slate started. Load a model in Slate to start the engine.")


def act_restart(icon, item):
    restart_stack()
    notify("Slate restarted. Load a model in Slate to start the engine.")


def act_restart_slate(icon, item):
    restart_slate()
    notify("Slate restarted.")


def act_stop(icon, item):
    stop_stack()
    notify("Slate and engine stopped.")



def open_path(path):
    """Открыть файл/лог системным просмотрщиком (Windows os.startfile, mac open)."""
    if is_macos():
        try:
            subprocess.Popen(["open", str(path)])
        except Exception:
            logging.exception("open %s не отработал", path)
        return
    os.startfile(str(path))


def act_open_file(path):
    def _act(icon, item):
        if path.exists():
            open_path(path)
        else:
            notify("Файла ещё нет: %s" % path)
    return _act


def act_toggle_autostart(icon, item):
    set_autostart(not autostart_enabled())
    if is_macos():
        notify("Автозапуск при входе (LaunchAgent %s): %s"
               % (TRAY_LABEL, "включён" if autostart_enabled() else "выключен"))
    else:
        notify("Автозапуск при входе в Windows: %s"
               % ("включён" if autostart_enabled() else "выключен"))
    icon.update_menu()


def act_quit(icon, item):
    _stop_event.set()
    logging.info("трей закрыт пользователем (серверы продолжают работу)")
    icon.stop()


def _acquire_posix_lock():
    """Один трей на пользователя без Windows-mutex: flock в logs/tray.lock."""
    try:
        import fcntl
    except Exception:
        logging.exception("fcntl недоступен - single instance отключён")
        return None
    try:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        handle = open(LOG_DIR / "tray.lock", "a+")
    except OSError:
        logging.exception("не открыл logs/tray.lock")
        return None
    try:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        handle.close()
        return None
    return handle


def acquire_single_instance():
    """Windows-mutex / POSIX flock: вторая копия трея не живёт параллельно."""
    if is_macos():
        return _acquire_posix_lock()
    kernel32 = ctypes.windll.kernel32
    kernel32.CreateMutexW.restype = ctypes.c_void_p
    handle = kernel32.CreateMutexW(None, False, "Local\\SlateSingleInstance")
    if not handle:
        return None
    if kernel32.GetLastError() == 183:  # ERROR_ALREADY_EXISTS
        kernel32.CloseHandle(handle)
        return None
    return handle


def build_menu():
    sep = pystray.Menu.SEPARATOR
    return pystray.Menu(
        pystray.MenuItem(status_menu_text, None, enabled=False),
        pystray.MenuItem("Open Slate (http://127.0.0.1:8090)",
                        act_open_slate, default=True),
        sep,
        pystray.MenuItem("Start Slate", act_start,
                         enabled=lambda item: not port_states()[1]),
        pystray.MenuItem("Restart Slate", act_restart_slate,
                         enabled=lambda item: port_states()[1]),
        pystray.MenuItem("Stop Slate + engine", act_stop,
                         enabled=lambda item: any_up()),
        sep,
        pystray.MenuItem("Open llama-server log", act_open_file(LLAMA_LOG)),
        pystray.MenuItem("Open Slate log", act_open_file(SLATE_LOG)),
        pystray.MenuItem(autostart_label(),
                         act_toggle_autostart,
                         checked=lambda item: autostart_enabled()),
        sep,
        pystray.MenuItem("Exit tray (services keep running)", act_quit),
    )



def on_setup(icon):
    icon.visible = True
    threading.Thread(target=refresh_loop, args=(icon,), daemon=True).start()


def missing_tray_message():
    if is_macos():
        return ("Не установлены зависимости трея (pystray + pyobjc + Pillow + psutil).\n"
                "Поставьте в pinned Python Slate:\n"
                "  pip install pystray pyobjc-framework-Cocoa "
                "pyobjc-framework-Quartz Pillow psutil\n"
                "CLI-режимы (--start-stack, --stop-stack, ...) работают и без них.\n"
                "Подробности - в logs/tray.log")
    return ("Не установлен pystray (pip install --user pystray).\n"
            "Подробности - в logs/tray.log")


def main(argv):
    global _icon, _mutex_handle
    if "--restart-slate" in argv:
        restart_slate()
        logging.info("CLI --restart-slate выполнен")
        return 0
    if "--restart-stack" in argv:
        restart_stack()
        logging.info("CLI --restart-stack выполнен")
        return 0
    if "--start-stack" in argv:
        start_stack()
        logging.info("CLI --start-stack выполнен")
        return 0
    if "--stop-stack" in argv:
        stop_stack()
        logging.info("CLI --stop-stack выполнен")
        return 0
    if pystray is None:
        show_error(missing_tray_message())
        return 2
    _mutex_handle = acquire_single_instance()
    if _mutex_handle is None:
        logging.info("трей уже запущен - вторая копия выходит")
        if "--no-autostart-stack" not in argv:
            # Обычный повторный запуск (ярлык на рабочем столе): иконка уже
            # есть, но стек может быть остановлен - просим его подняться.
            logging.info("вторая копия: стартую стек и выхожу")
            start_stack()
        return 0
    if "--no-autostart-stack" not in argv:
        start_stack()
    image = icon_image(state_key())
    if image is None:
        logging.error("Pillow не установлен - иконка трея недоступна")
        show_error("Pillow не установлен: pip install Pillow")
        return 2
    _icon = pystray.Icon("Slate", image,
                         "Slate", menu=build_menu())
    logging.info("трей запущен")
    try:
        _icon.run(setup=on_setup)
    except Exception:
        logging.exception("трей упал")
        return 1
    finally:
        _stop_event.set()
    logging.info("трей завершён штатно")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
