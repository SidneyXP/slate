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
"""
import ctypes
import logging
import os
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
    try:
        ctypes.windll.user32.MessageBoxW(None, text, "Llama tray", 0x10)
    except Exception:
        logging.error(text)


def port_open(port, timeout=0.4):
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=timeout):
            return True
    except OSError:
        return False


def pid_by_port(port):
    """PID процесса, слушающего порт, или None (netstat -ano)."""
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


def kill_pid_tree(pid):
    if not pid:
        return
    try:
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"],
                       capture_output=True, timeout=15,
                       creationflags=CREATE_NO_WINDOW)
    except Exception:
        logging.exception("taskkill %s не отработал", pid)


def process_info(pid):
    """(Name, CommandLine, ExecutablePath) процесса по PID через CIM; ('','','') при неудаче."""
    if not pid:
        return "", "", ""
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


def is_own_owner(pid, kind):
    """Наш ли процесс на порту (kind: 'slate' | 'engine').

    Чужой процесс на нашем порту нельзя ни подхватывать, ни убивать.
    Признаки: cmdline содержит slate.py / llama-server.exe И путь под нашим
    каталогом установки; для относительного запуска (slate-run.bat:
    `python -u slate.py` из monitor) интерпретатор сверяется с python.path
    и наличием monitor\\slate.py в нашей папке.
    """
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

    Чужой процесс на порту движка не убиваем.
    """
    with _op_lock:
        owner = pid_by_port(ENGINE["port"])
        logging.info("stop engine: owner pid=%s", owner)
        if owner:
            if is_own_owner(owner, "engine"):
                kill_pid_tree(owner)
            else:
                logging.error("порт %s занят чужим процессом (pid %s) - не убиваю",
                              ENGINE["port"], owner)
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


def autostart_enabled():
    return startup_vbs_path().exists()


def set_autostart(on):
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


def tooltip_text():
    llama_up, slate_up = port_states()
    return ("Slate (control plane)\n"
            "Slate :8090 - %s\nEngine :%s - %s (model-load)"
            % ("OK" if slate_up else "stopped",
               LLAMA_PORT,
               "OK" if llama_up else "stopped"))



def status_menu_text(item=None):
    llama_up, slate_up = port_states()
    prov = provider_label()
    return ("Slate :8090 %s | %s %s" % (
        "OK" if slate_up else "down",
        prov,
        "OK" if llama_up else "down"))



def make_icon_image(state):
    """state: 'ok' оба вверх, 'part' один, 'down' оба легли."""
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
                icon.icon = make_icon_image(key)
                icon.title = tooltip_text()
                icon.update_menu()
        except Exception:
            logging.exception("refresh_loop")
        _stop_event.wait(5.0)


# --- действия меню трея ---

def notify(message):
    if _icon is not None:
        try:
            _icon.notify(message, "Llama tray")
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



def act_open_file(path):
    def _act(icon, item):
        if path.exists():
            os.startfile(str(path))
        else:
            notify("Файла ещё нет: %s" % path)
    return _act


def act_toggle_autostart(icon, item):
    set_autostart(not autostart_enabled())
    notify("Автозапуск при входе в Windows: %s"
           % ("включён" if autostart_enabled() else "выключен"))
    icon.update_menu()


def act_quit(icon, item):
    _stop_event.set()
    logging.info("трей закрыт пользователем (серверы продолжают работу)")
    icon.stop()


def acquire_single_instance():
    """Windows-mutex: вторая копия трея не живёт параллельно (см. main)."""
    kernel32 = ctypes.windll.kernel32
    kernel32.CreateMutexW.restype = ctypes.c_void_p
    handle = kernel32.CreateMutexW(None, False, "Local\\LlamaTraySingleInstance")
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
        pystray.MenuItem("Autostart with Windows",
                         act_toggle_autostart,
                         checked=lambda item: autostart_enabled()),
        sep,
        pystray.MenuItem("Exit tray (services keep running)", act_quit),
    )



def on_setup(icon):
    icon.visible = True
    threading.Thread(target=refresh_loop, args=(icon,), daemon=True).start()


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
        show_error("Не установлен pystray (pip install --user pystray).\n"
                   "Подробности - в logs/tray.log")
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
    _icon = pystray.Icon("llama-tray", make_icon_image(state_key()),
                         "Llama tray", menu=build_menu())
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
