"""Внешний провайдер Strata: установка, запуск, статус. Модели — не наши."""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request

import slate_platform

# HOME — как в slate.py: SLATE_HOME или родитель каталога monitor.
HOME = os.environ.get("SLATE_HOME") or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

CONFIG_DEFAULT = {
    "provider": "llama.cpp",      # llama.cpp | strata
    "strata_exe": "",             # пусто = искать в PATH и Programs
    "strata_port": 8081,
    "strata_args": [],            # доп. аргументы launch
    "strata_autostart": False,
}

# Точки входа бандла Strata: терминальная поставка — bin/strata.cmd (несёт свой
# Python внутри), старые сборки — strata.exe; mac/linux tar — extensionless
# bin/strata. Принимаем все формы на всех платформах, ранг решает платформа.
ENTRY_NAMES = ("strata.cmd", "strata.exe", "strata.bat", "strata")
# Рантайм/данные: точку входа там не ищем (обход ~200 МБ python/ на каждый запрос).
_SKIP_DIRS = {"python", "site-packages", "lib", "dlls", "libs", "data", "docs",
              "ref", "third_party", ".git", "__pycache__", "node_modules"}


def entry_names():
    """Точки входа в порядке предпочтения текущей платформы."""
    return slate_platform.strata_entry_names()


def searched_entry_names():
    """Человеческий список «что искали» для сообщения об ошибке."""
    names = entry_names()
    return ", ".join(["bin/" + n for n in names] + list(names))


def _entry_rank(path, root):
    rel_dir = os.path.relpath(os.path.dirname(path), root)
    parts = [p.lower() for p in rel_dir.replace("\\", "/").split("/")
             if p not in ("", ".")]
    try:
        kind = entry_names().index(os.path.basename(path).lower())
    except ValueError:
        kind = len(entry_names())
    return (0 if "bin" in parts else 1, len(parts), kind, os.path.normcase(path))


def find_bundle_entry(root):
    """Лучшая точка входа в распакованном бандле: bin/strata[.cmd] или strata[.exe].

    Ищем рекурсивно: архив может распаковаться в подпапку
    (strata-terminal-<версия>/bin/strata.cmd). bin/ важнее корня, при равенстве —
    платформенный порядок entry_names (Windows: .cmd; macOS/Linux: extensionless
    bin/strata из tar.gz). "" — если ничего нет.
    """
    if not root or not os.path.isdir(root):
        return ""
    accepted = {n.lower() for n in ENTRY_NAMES}
    found = []
    for base, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d.lower() not in _SKIP_DIRS]
        for f in files:
            if f.lower() in accepted:
                found.append(os.path.join(base, f))
    if not found:
        return ""
    return sorted(found, key=lambda p: _entry_rank(p, root))[0]


def find_exe(cfg, home=None):
    """CLI Strata: явный cfg, затем наш tools/strata, затем PATH и Programs."""
    tools = os.path.join(home or HOME, "tools", "strata")
    explicit = cfg.get("strata_exe")
    if explicit and os.path.isfile(explicit):
        return explicit
    names = entry_names()
    for base in (os.path.join(tools, "bin"), tools):
        for name in names:
            cand = os.path.join(base, name)
            if os.path.isfile(cand):
                return cand
    # архив мог распаковаться в подпапку (strata-terminal-<версия>/bin/strata.cmd)
    nested = find_bundle_entry(tools)
    if nested:
        return nested
    found = shutil.which("strata")
    if found:
        return found
    programs = os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs",
                            "Strata", slate_platform.exe_name("strata"))
    return programs if os.path.isfile(programs) else ""


def config_path(monitor_dir):
    return os.path.join(monitor_dir, "provider.json")


_CREATE_NO_WINDOW = 0x08000000

# POSIX: сколько ждать добровольного выхода после SIGTERM перед SIGKILL.
POSIX_TERM_WAIT = 3.0


def _posix_kill_group(pid, sig):
    """Сигнал группе процесса (свой лидер сессии: start_new_session=True).

    Best effort: EPERM/ESRCH не пробрасываем — убийство не должно валить панель.
    """
    import signal
    signum = getattr(signal, sig) if isinstance(sig, str) else sig
    try:
        os.killpg(os.getpgid(pid), signum)
        return True
    except OSError:
        pass
    try:
        os.kill(pid, signum)
        return True
    except OSError:
        return False


def launch_log_path(home=None):
    """Лог запуска Strata (stdout+stderr вендорского CLI), append.

    Раньше поток шёл в DEVNULL, и неудачный запуск (скачивание движка, отказ
    --yes и т.п.) не оставлял следов. logs/ — runtime-каталог, дрейф-гард его
    не сравнивает.
    """
    return os.path.join(home or HOME, "logs", "strata-launch.out")


def engine_log_dir():
    """Каталог *.engine.log вендорского движка Strata.

    Windows: %LOCALAPPDATA%\\Strata\\launch (вендорский CLI пишет лог движка
    рядом с launch-json). macOS/Linux: обычные пользовательские каталоги логов
    (Library/Logs и XDG_STATE_HOME). STRATA_ENGINE_LOG_DIR — явный override
    (тесты/нестандартная установка), по умолчанию не задан.
    """
    override = os.environ.get("STRATA_ENGINE_LOG_DIR")
    if override:
        return override
    if os.name == "nt":
        base = (os.environ.get("LOCALAPPDATA")
                or os.path.join(os.path.expanduser("~"), "AppData", "Local"))
        return os.path.join(base, "Strata", "launch")
    if sys.platform == "darwin":
        return os.path.join(os.path.expanduser("~"), "Library", "Logs", "Strata", "launch")
    base = (os.environ.get("XDG_STATE_HOME")
            or os.path.join(os.path.expanduser("~"), ".local", "state"))
    return os.path.join(base, "Strata", "launch")


def _open_temp(prefix):
    """(path, handle) временного файла вывода: пайпы для внука не годятся."""
    fd, path = tempfile.mkstemp(prefix=prefix, suffix=".txt")
    try:
        os.close(fd)
        return path, open(path, "wb")
    except OSError:
        _unlink(path)
        raise


def _unlink(path):
    if not path:
        return
    try:
        os.unlink(path)
    except OSError:
        pass


def _read_text(path):
    if not path:
        return ""
    try:
        with open(path, "rb") as fh:
            data = fh.read()
    except OSError:
        return ""
    return data.decode("utf-8", "replace")


_PERSONAL_PATH_RES = (
    re.compile(r"(?i)\b[a-z]:[\\/]+Users[\\/]+[^\\/\r\n\"']+"),
    re.compile(r"/Users/[^/\r\n\"']+"),
    re.compile(r"/home/[^/\r\n\"']+"),
)


def sanitize_log_text(text):
    """Убрать из лога персональные домашние пути: C:\\Users\\<name> -> <user>.

    Логи вендора содержат полные пути модели/движка; наружу (JSON панели)
    отдаём хвост без имени пользователя, чтобы диагностика не утекала.
    """
    out = str(text or "")
    for rx in _PERSONAL_PATH_RES:
        out = rx.sub("<user>", out)
    return out


def read_log_tail(path, lines=5):
    """Последние ~lines строк файла (без хвостовых пустых), уже санитизированные."""
    text = _read_text(path)
    if not text.strip():
        return []
    rows = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    while rows and not rows[-1].strip():
        rows.pop()
    if not rows:
        return []
    return [sanitize_log_text(row) for row in rows[-max(1, int(lines)):]]


def newest_engine_log(directory=None):
    """Самый свежий *.engine.log в каталоге движка ('' — если логов нет)."""
    path = directory or engine_log_dir()

    def _mtime(p):
        try:
            return os.path.getmtime(p)
        except OSError:
            return 0.0

    try:
        names = os.listdir(path)
    except OSError:
        return ""
    cands = [os.path.join(path, name) for name in names
             if name.lower().endswith(".engine.log")
             and os.path.isfile(os.path.join(path, name))]
    if not cands:
        return ""
    return max(cands, key=lambda p: (_mtime(p), os.path.basename(p).lower()))


def engine_log_tail(home=None, engine_dir=None, lines=5):
    """Хвост диагностики запуска: logs/strata-launch.out + новый *.engine.log.

    Возвращает список строк (последние ~lines каждого источника). Используется
    load_model при неудачном старте Strata: сообщение остаётся человеческим,
    а сырой хвост едет отдельным полем engine_log_tail.
    """
    out = read_log_tail(launch_log_path(home), lines)
    engine_log = newest_engine_log(engine_dir)
    if engine_log:
        out.extend(read_log_tail(engine_log, lines))
    return out


def _pid_alive(pid):
    """Процесс ещё существует? (os.kill(pid, 0) — проверка без сигнала).

    Только POSIX: на Windows os.kill(pid, 0) завершает процесс, а ветка
    там taskkill /T /F.
    """
    if os.name == "nt":
        return True
    try:
        os.kill(int(pid), 0)
    except OSError:
        return False
    return True


def _kill_process_tree(pid):
    """Убить дерево процесса, а не только прямого ребёнка.

    Windows: cmd.exe (обёртка .cmd/.bat) умирает от обычного kill, а внук
    (python бандла Strata) остаётся жить и держит унаследованные дескрипторы;
    поэтому нужен taskkill /T /F. POSIX: свой процесс-лидер сессии (killpg):
    сначала SIGTERM, короткое ожидание, затем SIGKILL и psutil-дети. Ошибки не
    пробрасываем: убийство — best effort.
    """
    if not pid:
        return
    if slate_platform.is_windows():
        try:
            cp = subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"],
                                stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, timeout=5,
                                creationflags=_CREATE_NO_WINDOW)
            if cp.returncode == 0:
                return
        except (OSError, subprocess.SubprocessError):
            pass
    else:
        if _posix_kill_group(pid, "SIGTERM"):
            # Вендорский CLI завершается не мгновенно: даём ему шанс убрать
            # движок сам, и только потом добиваем группу.
            try:
                import signal
                deadline = time.monotonic() + POSIX_TERM_WAIT
                while time.monotonic() < deadline:
                    if not _pid_alive(pid):
                        return
                    time.sleep(0.1)
                os.killpg(os.getpgid(pid), signal.SIGKILL)
                return
            except OSError:
                pass
    try:
        import psutil
        parent = psutil.Process(pid)
        for child in parent.children(recursive=True):
            try:
                child.kill()
            except psutil.Error:
                pass
        parent.kill()
        return
    except Exception:
        pass
    try:
        os.kill(pid, 9)
    except OSError:
        pass


# Стоковый CLI v0.2.30: `--model NAME` принимает только tier/имя (Q2_0,
# Compact, Ultra...), а локальные файлы/папки — `--model-path PATH` («a folder
# of shards, or one .gguf or one .strata file»). `--model <путь>` даёт ошибку
# «There is no model called '<path>'» — живой регресс load_model.
_MODEL_VALUE_FLAGS = ("--model", "--model-path")
_MODEL_ATTACHED_PREFIXES = ("--model=", "--model-path=")


def is_local_model_path(model):
    """True, если model — путь к локальному паку, а не tier/имя стокового CLI."""
    text = str(model or "").strip()
    if not text:
        return False
    if text.lower().endswith((".strata", ".gguf")):
        return True
    if os.sep in text or (os.path.altsep and os.path.altsep in text):
        return True
    return os.path.exists(text)


def model_flag_for(model):
    """Флаг модели: локальный пак -> --model-path, tier/имя -> --model."""
    return "--model-path" if is_local_model_path(model) else "--model"


def _split_model_args(extra):
    """(модель из extra, остальные args): убрать --model/--model-path всех форм.

    Нужно и для дедупликации при запуске (аргументы могли сохраниться от старой
    версии с `--model <путь>`), и чтобы не отдать CLI два флага модели сразу.
    """
    model = ""
    rest = []
    items = [str(a) for a in extra]
    i = 0
    while i < len(items):
        text = items[i]
        low = text.strip().lower()
        if low in _MODEL_VALUE_FLAGS:
            if i + 1 < len(items):
                model = items[i + 1]
                i += 2
            else:
                i += 1
            continue
        if low.startswith(_MODEL_ATTACHED_PREFIXES):
            model = text.split("=", 1)[1] if "=" in text else ""
            i += 1
            continue
        rest.append(text)
        i += 1
    return model, rest


def load(path):
    cfg = dict(CONFIG_DEFAULT)
    try:
        with open(path, encoding="utf-8") as fh:
            cfg.update(json.load(fh) or {})
    except (OSError, ValueError):
        pass
    return cfg


def save(path, patch):
    cfg = load(path)
    cfg.update(patch or {})
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(cfg, fh, ensure_ascii=False, indent=1)
    os.replace(tmp, path)
    return cfg


class Provider:
    """CLI Strata: launch --no-tui, --status, --stop, --show-key.

    exe может быть указан явно (тесты) или найден через find_exe(cfg);
    args_prefix добавляет команды перед CLI-аргументами (фикс-пример: exe=python).
    """

    def __init__(self, cfg=None, exe=None, args_prefix=None, run=None):
        self.cfg = cfg if cfg is not None else dict(CONFIG_DEFAULT)
        self.exe = exe if exe is not None else find_exe(self.cfg)
        self.args_prefix = list(args_prefix or [])
        # run=None -> штатный путь (temp-файлы + убийство дерева по таймауту).
        # Инъекция runner'а (тесты) сохраняет старый контракт subprocess.run.
        self.run = run

    def _run(self, args, timeout=20):
        """CLI-вызов с жёстким бюджетом: timeout не может повесить панель.

        Живой регресс (Windows): strata.cmd -> cmd.exe -> python бандла (внук).
        subprocess.run(capture_output=True, timeout=N) по таймауту убивает
        только cmd.exe, а внук продолжает держать пайпы открытыми: post-kill
        communicate() ждёт EOF бесконечно, prov.status(timeout=3) висел >400 с
        и load_model не доходил до start. Поэтому stdout/stderr пишутся во
        ВРЕМЕННЫЕ ФАЙЛЫ (без пайпов), по TimeoutExpired дерево убивается
        (taskkill /T /F, POSIX — killpg/psutil), файлы читаются и только потом
        TimeoutExpired уходит наверх — try/except у вызывающих (slate._strata_probe,
        load_model, provider_key) работают как раньше.
        """
        if not self.exe:
            raise RuntimeError("strata.exe не найден — укажите путь в настройки")
        # .cmd/.bat идут тем же argv-списком, без shell=True: CreateProcess сам
        # запускает батник через системный cmd.exe (проверено на живой Windows,
        # в т.ч. путь с пробелами и exit code), поэтому аргументы CLI не меняем.
        argv = [self.exe] + self.args_prefix + list(args)
        if self.run is not None and self.run is not subprocess.run:
            # Инъекция runner'а (тесты): старый контракт capture_output.
            return self.run(argv, capture_output=True, text=True, timeout=timeout,
                            encoding="utf-8", errors="replace")
        return self._run_isolated(argv, timeout)

    def _run_isolated(self, argv, timeout):
        """subprocess с файловым захватом вывода и убийством дерева по timeout."""
        out_path = err_path = ""
        timed_out = False
        rc = None
        try:
            out_path, out_fh = _open_temp("strata-out-")
            try:
                err_path, err_fh = _open_temp("strata-err-")
            except BaseException:
                out_fh.close()
                raise
            try:
                with out_fh, err_fh:
                    popen_kwargs = {}
                    if os.name == "nt":
                        popen_kwargs["creationflags"] = _CREATE_NO_WINDOW
                    else:
                        # своя сессия: по таймауту убьём всю группу разом
                        popen_kwargs["start_new_session"] = True
                    proc = subprocess.Popen(argv, stdin=subprocess.DEVNULL,
                                            stdout=out_fh, stderr=err_fh,
                                            **popen_kwargs)
                    try:
                        rc = proc.wait(timeout=timeout)
                    except subprocess.TimeoutExpired:
                        timed_out = True
                        _kill_process_tree(proc.pid)
                        try:
                            rc = proc.wait(timeout=5)
                        except subprocess.TimeoutExpired:
                            rc = None
            finally:
                # читаем ДО raise: частичный вывод вендора — главная улика
                stdout = _read_text(out_path)
                stderr = _read_text(err_path)
        finally:
            _unlink(out_path)
            _unlink(err_path)
        if timed_out:
            raise subprocess.TimeoutExpired(argv, timeout,
                                            output=stdout, stderr=stderr)
        return subprocess.CompletedProcess(argv, rc, stdout, stderr)

    def status(self, timeout=20):
        cp = self._run(["launch", "--status", "--output", "json"], timeout)
        data = {}
        for line in (cp.stdout or "").splitlines():
            line = line.strip()
            if line.startswith("{"):
                try:
                    data = json.loads(line)
                    break
                except ValueError:
                    pass
        return {"running": bool(data.get("running") or data.get("up")),
                "model": data.get("model") or data.get("model_name") or "",
                "port": int(data.get("port") or self.cfg.get("strata_port") or 8081),
                "raw": data}

    def start(self, model=None, wait_seconds=90):
        """Launch Strata неинтерактивно и дождаться /health.

        Модель: локальный пак (.strata/.gguf/папка/путь) уходит в --model-path,
        tier/имя (Q2_0, Compact...) — в --model: стоковый CLI не знает моделей
        по пути (живой регресс: «There is no model called '<path>'»).
        --yes снимает вопрос первого запуска «скачать движок?» (сотни МБ);
        stdin=DEVNULL гарантирует, что любой вопрос не повесит поток-обработчик
        (живой load-запрос висел >240 с). stdout/stderr идут в logs/strata-launch.out
        (append): вывод вендора диагностируем, DEVNULL его скрывал.
        wait_seconds — бюджет только на этот запуск: первому (со скачиванием
        движка) load_model даёт больше времени, короткие пробы статуса
        оставляют стоковые 90 с.
        """
        if not self.exe:
            raise RuntimeError("strata.exe не найден — укажите путь в настройки")
        args = ["launch", "--no-tui", "--port", str(self.cfg.get("strata_port") or 8081)]
        extra_model, extra = _split_model_args(self.cfg.get("strata_args") or [])
        model = str(model or self.cfg.get("strata_model") or extra_model or "").strip()
        if model:
            args += [model_flag_for(model), model]
        if not any(str(a).strip().lower() == "--yes" for a in extra):
            args.append("--yes")
        args += extra
        popen_kwargs = {}
        if os.name == "nt":
            popen_kwargs["creationflags"] = _CREATE_NO_WINDOW
        # .cmd/.bat запускает CreateProcess через системный cmd.exe (shell=False).
        log_path = launch_log_path()
        log_fh = None
        try:
            try:
                os.makedirs(os.path.dirname(log_path), exist_ok=True)
                log_fh = open(log_path, "ab", buffering=0)
            except OSError:
                log_fh = None            # лог не критичен для запуска
            sink = log_fh if log_fh is not None else subprocess.DEVNULL
            subprocess.Popen([self.exe] + self.args_prefix + args,
                             stdin=subprocess.DEVNULL, stdout=sink,
                             stderr=sink, **popen_kwargs)
        finally:
            if log_fh is not None:
                log_fh.close()
        return self.wait_up(seconds=wait_seconds)

    def wait_up(self, seconds=90):
        """Ждать /health до seconds; семантика пробы не меняется.

        Бюджет — монотонное время на стене, а не число итераций. Раньше цикл
        был `for _ in range(int(seconds*2))`, и каждая итерация стоила до
        0.5 с + socket timeout пробы, т.е. стена ~4x бюджета: живой
        wait_seconds=300 шёл >380 с, клиент отменял load-запрос, а обработчик
        продолжал ждать. Теперь стена ≤ seconds + один probe timeout: спим
        только остаток до дедлайна.
        """
        deadline = time.monotonic() + max(0.0, float(seconds))
        while time.monotonic() < deadline:
            if self.health():
                return True
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            time.sleep(min(0.5, remaining))
        return False

    def stop(self):
        self._run(["launch", "--stop"], 30)
        return True

    def health(self):
        try:
            # таймаут короткий: проба локальная (127.0.0.1), а зависший порт
            # не должен съедать бюджет wait_up на каждой итерации
            with urllib.request.urlopen("http://127.0.0.1:%s/health" % (self.cfg.get("strata_port") or 8081), timeout=1.0) as r:
                return r.status == 200
        except Exception:
            return False

    def show_key(self):
        cp = self._run(["launch", "--show-key"], 15)
        lines = (cp.stdout or "").strip().splitlines()
        return lines[-1].strip() if lines else ""
