"""Внешний провайдер Strata: установка, запуск, статус. Модели — не наши."""
import json
import os
import shutil
import subprocess
import time
import urllib.request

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
# Python внутри), старые сборки — strata.exe. bin/ главнее корня.
ENTRY_NAMES = ("strata.cmd", "strata.exe")
# Рантайм/данные: точку входа там не ищем (обход ~200 МБ python/ на каждый запрос).
_SKIP_DIRS = {"python", "site-packages", "lib", "dlls", "libs", "data", "docs",
              "ref", "third_party", ".git", "__pycache__", "node_modules"}


def _entry_rank(path, root):
    rel_dir = os.path.relpath(os.path.dirname(path), root)
    parts = [p.lower() for p in rel_dir.replace("\\", "/").split("/")
             if p not in ("", ".")]
    kind = 0 if path.lower().endswith(".cmd") else 1
    return (0 if "bin" in parts else 1, len(parts), kind, os.path.normcase(path))


def find_bundle_entry(root):
    """Лучшая точка входа в распакованном бандле: bin/strata.cmd или strata.exe.

    Ищем рекурсивно: архив может распаковаться в подпапку
    (strata-terminal-<версия>/bin/strata.cmd). bin/ важнее корня, при равенстве
    — .cmd (документированный вход терминала). "" — если ничего нет.
    """
    if not root or not os.path.isdir(root):
        return ""
    found = []
    for base, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d.lower() not in _SKIP_DIRS]
        low = {f.lower(): f for f in files}
        for name in ENTRY_NAMES:
            real = low.get(name)
            if real:
                found.append(os.path.join(base, real))
    if not found:
        return ""
    return sorted(found, key=lambda p: _entry_rank(p, root))[0]


def find_exe(cfg, home=None):
    """CLI Strata: явный cfg, затем наш tools/strata, затем PATH и Programs."""
    tools = os.path.join(home or HOME, "tools", "strata")
    for cand in (cfg.get("strata_exe"),
                 os.path.join(tools, "bin", "strata.cmd"),
                 os.path.join(tools, "bin", "strata.exe"),
                 os.path.join(tools, "strata.exe")):
        if cand and os.path.isfile(cand):
            return cand
    # архив мог распаковаться в подпапку (strata-terminal-<версия>/bin/strata.cmd)
    nested = find_bundle_entry(tools)
    if nested:
        return nested
    found = shutil.which("strata")
    if found:
        return found
    programs = os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs",
                            "Strata", "strata.exe")
    return programs if os.path.isfile(programs) else ""


def config_path(monitor_dir):
    return os.path.join(monitor_dir, "provider.json")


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

    def __init__(self, cfg=None, exe=None, args_prefix=None, run=subprocess.run):
        self.cfg = cfg if cfg is not None else dict(CONFIG_DEFAULT)
        self.exe = exe if exe is not None else find_exe(self.cfg)
        self.args_prefix = list(args_prefix or [])
        self.run = run

    def _run(self, args, timeout=20):
        if not self.exe:
            raise RuntimeError("strata.exe не найден — укажите путь в настройки")
        # .cmd/.bat идут тем же argv-списком, без shell=True: CreateProcess сам
        # запускает батник через системный cmd.exe (проверено на живой Windows,
        # в т.ч. путь с пробелами и exit code), поэтому аргументы CLI не меняем.
        cp = self.run([self.exe] + self.args_prefix + args,
                       capture_output=True, text=True, timeout=timeout,
                       encoding="utf-8", errors="replace")
        return cp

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

    def start(self, model=None):
        if not self.exe:
            raise RuntimeError("strata.exe не найден — укажите путь в настройки")
        args = ["launch", "--no-tui", "--port", str(self.cfg.get("strata_port") or 8081)]
        extra = [str(x) for x in (self.cfg.get("strata_args") or [])]
        model = str(model or self.cfg.get("strata_model") or "").strip()
        if model and "--model" not in extra:
            args += ["--model", model]
        args += extra
        popen_kwargs = {}
        if os.name == "nt":
            popen_kwargs["creationflags"] = 0x08000000  # CREATE_NO_WINDOW
        # .cmd/.bat запускает CreateProcess через системный cmd.exe (shell=False).
        subprocess.Popen([self.exe] + self.args_prefix + args, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, **popen_kwargs)
        return self.wait_up()

    def wait_up(self, seconds=90):
        for _ in range(int(seconds * 2)):
            if self.health():
                return True
            time.sleep(0.5)
        return False

    def stop(self):
        self._run(["launch", "--stop"], 30)
        return True

    def health(self):
        try:
            with urllib.request.urlopen("http://127.0.0.1:%s/health" % (self.cfg.get("strata_port") or 8081), timeout=1.5) as r:
                return r.status == 200
        except Exception:
            return False

    def show_key(self):
        cp = self._run(["launch", "--show-key"], 15)
        lines = (cp.stdout or "").strip().splitlines()
        return lines[-1].strip() if lines else ""
