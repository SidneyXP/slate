#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Slate - панель статистики для llama.cpp.

Статика веб-интерфейса лежит в web/, а движок - обычный llama-server.
Slate слушает 127.0.0.1:8090 и работает обратным прокси к llama-server
на 127.0.0.1:8082, попутно собирая snapshot для /api/state/stream:

  * /metrics  llama-server  - счётчики токенов и секунд, очередь, MTP-драфт;
  * /slots    llama-server  - состояние слотов, prefix cache;
  * /props    llama-server  - модель, контекст, билд;
  * сам прокси              - журнал запросов (id, endpoint, токены, скорость);
  * NVML (nvidia-ml-py)     - загрузка GPU, мощность, температура, VRAM, частоты;
  * psutil                  - CPU, RAM, диск;
  * --log-file              - живой лог во вкладке Logs.

llama.cpp не отдаёт телеметрию по отдельным экспертам, поэтому шестиугольная карта
показывает размещение весов по байтам: заголовок GGUF (включая разделённые файлы) даёт
размеры expert / dense / embedding-тензоров, NVML - сколько реально занято в VRAM.
"""

import glob
import http.client
import json
import os
import re
import socket
import struct
import subprocess
import sys
import threading
import time
import urllib.parse
import warnings
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import slate_catalog as catalog          # noqa: E402
import slate_engines as engine_registry   # noqa: E402
import slate_platform                    # noqa: E402
import slate_settings as engine_settings  # noqa: E402
import slate_components as components    # noqa: E402

# ---------------------------------------------------------------- конфигурация

HOME = os.environ.get("SLATE_HOME") or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
components.set_home(HOME)

CONF = {
    "listen_host": "127.0.0.1",
    "listen_port": 8090,
    "upstream_host": "127.0.0.1",
    "upstream_port": 8082,
    "log_file": os.path.join(HOME, "logs", "server.log"),
    "web_dir": os.path.join(os.path.dirname(os.path.abspath(__file__)), "web"),
    "state_file": os.path.join(os.path.dirname(os.path.abspath(__file__)), "slate.state.json"),
    # llama-server берёт ключ из --api-key-file: без этого любой POST -> 401.
    # Slate подставляет его в свои запросы (/props, /slots, /metrics, /health) и в
    # инспекторе, если юзер не задал свой Authorization.
    "api_key_file": os.path.join(HOME, "api.key"),
    # вкладки Models / Settings: скачать GGUF, запустить и править .bat движка
    "models_dir": os.path.join(HOME, "models"),
    "start_bat": os.path.join(HOME, "start-engine.bat"),
    "engine_exe": slate_platform.llama_server_path(HOME),
    "settings_file": os.path.join(os.path.dirname(os.path.abspath(__file__)), "slate.settings.json"),
    # общий конструктор + per-модель профили (дополняют шаблон; параметры в шаблоне)
    "model_settings_file": os.path.join(os.path.dirname(os.path.abspath(__file__)), "model-settings.json"),
    # режим роутера: preset из активного профиля + сгенерированный router-bat
    "models_preset_file": os.path.join(os.path.dirname(os.path.abspath(__file__)), "models-preset.ini"),
    "router_bat": os.path.join(os.path.dirname(os.path.abspath(__file__)), "router-engine.bat"),
}

_API_KEY = {"value": None, "read": False, "mtime": None}


def api_key():
    """Ключ доступа к движку из файла (никогда не попадает в /api/state и логи).
    Файл перечитывается при смене mtime: выпуск нового ключа в настройках Slate
    подхватывает сразу, а llama-server применит его только после своего рестарта."""
    try:
        mtime = os.path.getmtime(CONF["api_key_file"])
    except OSError:
        mtime = None
    if not _API_KEY["read"] or mtime != _API_KEY["mtime"]:
        _API_KEY["read"], _API_KEY["mtime"] = True, mtime
        try:
            with open(CONF["api_key_file"], encoding="utf-8") as fh:
                key = fh.read().strip().splitlines()[0].strip()
            _API_KEY["value"] = key or None
        except Exception:
            _API_KEY["value"] = None
    return _API_KEY["value"]


def set_api_key(value):
    """Записать ключ в api.key (атомарно через .tmp) и обновить кэш api_key()."""
    path = CONF["api_key_file"]
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write(value + "\n")
    os.replace(tmp, path)
    _API_KEY["value"] = value or None
    _API_KEY["read"] = True
    try:
        _API_KEY["mtime"] = os.path.getmtime(path)
    except OSError:
        _API_KEY["mtime"] = None


def new_api_key():
    return os.urandom(32).hex()


# ---------------------------------------------------------------- Strata-провайдер

import slate_provider as provider   # noqa: E402

PROVIDER_CFG = provider.load(provider.config_path(os.path.dirname(os.path.abspath(__file__))))

# Правило флага модели (локальный пак -> --model-path) общее с провайдером;
# держим ссылку, чтобы подменённый в тестах slate.provider не ломал хелпер.
_STRATA_MODEL_FLAG = provider.model_flag_for
# Хвост логов запуска берём у настоящего провайдера даже когда тесты подменяют
# slate.provider целиком (как _STRATA_MODEL_FLAG выше).
_ENGINE_LOG_TAIL = provider.engine_log_tail


def _strata_engine_log_tail():
    try:
        return list(_ENGINE_LOG_TAIL() or [])
    except Exception:
        return []


def _strata_same_model(reported, target):
    """Совпадает ли model из CLI --status с загружаемым файлом.

    Полный путь сравниваем как путь (регистр/сепараторы нормализуются): другой
    каталог с тем же basename — НЕ та же модель. Голый custom-label CLI сравниваем
    с basename/stem файла без учёта регистра и расширения .strata/.gguf: вендор
    показывает «Qwen4-35B-A3B-Balanced», а файл лежит как ...-Balanced.strata.
    """
    rep = str(reported or "").strip()
    if not rep:
        return False
    if os.sep in rep or (os.path.altsep and os.path.altsep in rep):
        return (os.path.normcase(os.path.normpath(rep))
                == os.path.normcase(os.path.normpath(target)))

    def stem(name):
        base = os.path.basename(str(name or "").strip())
        low = base.casefold()
        for ext in (".strata", ".gguf"):
            if low.endswith(ext):
                return low[:-len(ext)]
        return low

    return stem(rep) == stem(target)

LLAMA_ONLY = ("/props", "/slots", "/load", "/unload", "/tokenize",
              "/embeddings", "/infill", "/v1/embeddings", "/v1/infill")


def upstream():
    """(host, port, key) активного движка. При strata — порт Strata."""
    if PROVIDER_CFG.get("provider") == "strata":
        return "127.0.0.1", int(PROVIDER_CFG.get("strata_port") or 8081), provider_key()
    return CONF["upstream_host"], CONF["upstream_port"], api_key()


def up_fetch(path, timeout=2.0):
    """Fetch через апстрим: host/port/key берутся из upstream()."""
    uh, up_port, _key = upstream()
    return fetch(uh, up_port, path, timeout)


_provider_key_t = 0.0
_provider_key = ""


def provider_key():
    global _provider_key_t, _provider_key
    now = time.time()
    if now - _provider_key_t < 60:
        return _provider_key
    key = ""
    try:
        key = provider.Provider(cfg=PROVIDER_CFG).show_key()
    except Exception:
        key = ""
    _provider_key_t, _provider_key = now, key
    return key


def llama_only_blocked(path):
    return PROVIDER_CFG.get("provider") == "strata" and str(path or "").split("?")[0] in LLAMA_ONLY


def strata_control(action):
    """Действия над Strata: запуск/остановка самой внешней программы."""
    prov = provider.Provider(cfg=PROVIDER_CFG)
    if action in ("start", "restart"):
        st = prov.status()
        if st.get("running"):
            prov.stop()
        # Первый запуск на машине без движка Strata скачивает его (сотни МБ):
        # стоковых 90 с не хватает, даём 300 с (как load_model).
        ok = prov.start(wait_seconds=300)
        st = prov.status()
        return {"ok": ok, "provider": "strata",
                "up": bool(ok and st.get("running")),
                "model": st.get("model") or ""}
    if action in ("stop", "unload"):
        prov.stop()
        return {"ok": True, "provider": "strata", "up": False, "model": ""}
    if action == "warm":
        return {"ok": True, "skipped": "Strata прогревает модель сама"}
    if action == "switch":
        return {"error": "моделями управляет Strata: `strata launch --model …`"}
    return {"error": "неизвестное действие: %s" % action}


def _strata_probe(prov):
    """(status, cli_running, health, foreign) провайдера Strata.

    foreign: порт отвечает на /health, но CLI говорит «не запущена» — это
    сторонний сервис на порту Strata, а не наша программа; трогать его нельзя.
    """
    try:
        st = prov.status(timeout=3)
    except Exception:
        st = {}
    healthy = bool(prov.health())
    cli = bool(st.get("running"))
    return st, cli, healthy, (healthy and not cli)


def provider_state():
    """Статус провайдера для api/state: имя, up, model, port."""
    name = PROVIDER_CFG.get("provider") or "llama.cpp"
    if name != "strata":
        uh, up_port = upstream()[:2]
        ok = bool(fetch(uh, up_port, "/health", 1.5))
        return {"name": name, "up": ok, "model": "", "port": up_port}
    prov = provider.Provider(cfg=PROVIDER_CFG)
    st, _cli, healthy, foreign = _strata_probe(prov)
    port = int(PROVIDER_CFG.get("strata_port") or 8081)
    if foreign:
        return {"name": "strata", "up": False, "model": "", "port": port,
                "warning": "порт %d занят сторонним процессом - Strata не запущена" % port}
    return {"name": "strata", "up": healthy,
            "model": st.get("model") or "", "port": port}


# установка Strata (пин-артефакт) и задачи установки.
# Источник правды пинов — installer/pins.json (его кладёт установщик в
# {app}\installer); встроенное зеркало живёт в slate_components.FALLBACK_PINS
# (обновляется вместе с installer/pins.json, сверяет tests/test_components.py).
_INSTALL_JOBS = components.JOBS


def provider_status():
    """GET /api/provider: config, exe, installed, running, version, model, key_set."""
    prov = provider.Provider(cfg=PROVIDER_CFG)
    exe = provider.find_exe(PROVIDER_CFG)
    version = ""
    if exe:
        try:
            cp = subprocess.run([exe, "--version"], capture_output=True, timeout=10)
            out = (cp.stdout or b"").decode("utf-8", "replace")
            version = out.strip().splitlines()[0].strip() if out.strip() else ""
        except Exception:
            version = ""
    st, _cli, healthy, foreign = _strata_probe(prov)
    return {"config": PROVIDER_CFG, "exe": exe or "", "installed": bool(exe),
            "running": healthy and not foreign, "foreign": foreign,
            "version": version,
            "model": st.get("model") or "", "key_set": bool(api_key())}


def provider_apply(obj):
    """POST /api/provider: смена конфига (требует confirm). Возвращает (status, json)."""
    global PROVIDER_CFG, _provider_key_t, _provider_key
    if not isinstance(obj, dict) or obj.get("confirm") is not True:
        return 400, {"error": {"message": "нужно подтверждение (confirm)"}}
    if obj.get("provider") not in ("llama.cpp", "strata"):
        return 400, {"error": {"message": "provider должен быть llama.cpp или strata"}}
    try:
        port = int(obj.get("strata_port", PROVIDER_CFG.get("strata_port")))
        if not (1 <= port <= 65535):
            raise ValueError
    except (TypeError, ValueError):
        return 400, {"error": {"message": "порт должен быть от 1 до 65535"}}
    exe = obj.get("strata_exe", "")
    if exe and not os.path.isfile(exe):
        return 400, {"error": {"message": "exe не найден: " + exe}}
    # предупреждение о занятом порте Strata (не блок: пользователь может
    # осознанно переиспользовать порт, например самой Strata)
    warning = ""
    if obj["provider"] == "strata":
        probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            probe.bind(("127.0.0.1", port))
        except OSError:
            warning = ("порт %d уже занят другим процессом - если это не Strata, "
                       "запуск может не удаться" % port)
        finally:
            probe.close()
    patch = {"provider": obj["provider"], "strata_port": port}
    if "strata_exe" in obj:
        patch["strata_exe"] = exe
    if "strata_args" in obj:
        patch["strata_args"] = list(obj["strata_args"] or [])
    if "strata_autostart" in obj:
        patch["strata_autostart"] = bool(obj["strata_autostart"])
    cfg_path = provider.config_path(os.path.dirname(os.path.abspath(__file__)))
    cfg = provider.save(cfg_path, patch)
    PROVIDER_CFG = cfg
    _provider_key_t, _provider_key = 0.0, ""
    return 200, {"ok": True, "config": cfg, "warning": warning}


def api_provider_install():
    """POST /api/provider/install: запускает установку Strata (пин-артефакт)."""
    rid = "provinst_%d" % int(time.time() * 1000)
    job = {"id": rid, "status": "running", "progress": 0, "message": "установка началась",
           "log": [], "kind": "install", "component": "strata", "target": "pinned"}
    _INSTALL_JOBS[rid] = job
    threading.Thread(target=_strata_install, args=(rid,), daemon=True).start()
    return {"ok": True, "job": rid}


def _strata_pins():
    """Пины Strata: HOME/installer/pins.json (источник правды), иначе встроенное зеркало."""
    arts = components.pins_for("strata", HOME).get("artifacts") or []
    return [dict(a) for a in arts] or [dict(components.FALLBACK_PINS["strata"]["artifacts"][0])]


def _strata_download(url, dest):
    """Скачать артефакт по URL (чистый Python, без PowerShell). Атомарно через .part."""
    components._download(url, dest)


def _strata_install(rid):
    """Установка Strata из пин-артефакта: локальный кэш или скачивание, SHA256, распаковка.

    Артефакт кэшируется в HOME/tools/strata-src (офлайн-повтор без сети),
    распаковка — в HOME/tools/strata (stock CLI, без патчей бинарников).
    Загрузчик общий с разделом компонентов (slate_components.fetch_verified).
    """
    job = _INSTALL_JOBS.setdefault(rid, {"id": rid, "status": "running", "progress": 0,
                                         "message": "установка началась", "log": []})
    job.update({"kind": "install", "component": "strata", "status": "running"})

    def cb(progress, message):
        job["progress"] = max(0, min(100, int(progress)))
        job["message"] = message
        job.setdefault("log", []).append(message)

    try:
        cache = os.path.join(HOME, "tools", "strata-src")
        os.makedirs(cache, exist_ok=True)
        for art in _strata_pins():
            name, url = art["file"], art["url"]
            sha = str(art.get("sha256") or "").lower()
            if not sha:
                raise RuntimeError("пин Strata без sha256: %s" % name)
            dst = os.path.join(HOME, (art.get("extract") or "tools/strata/").strip("/"))
            os.makedirs(dst, exist_ok=True)
            try:
                src = components.fetch_verified(url, sha256=sha, cache_dir=cache,
                                                archive=name, job_cb=cb,
                                                downloader=_strata_download)
            except Exception as exc:
                if "sha256" in str(exc).lower():
                    raise
                raise RuntimeError("не удалось скачать артефакт Strata %s: %s" % (url, exc))
            cb(80, "распаковка %s" % name)
            components.extract_archive(src, dst)
        target = os.path.join(HOME, "tools", "strata")
        exe = provider.find_bundle_entry(target)
        if not exe:
            raise RuntimeError(
                "после распаковки не найдена точка входа Strata: искали "
                "bin\\strata.cmd, strata.cmd и strata.exe в %s" % target)
        job.update({"status": "done", "progress": 100, "exe": exe, "message": "установлено"})
    except Exception as exc:
        job.update({"status": "failed", "error": str(exc)})


def api_components():
    """GET /api/components: реестр компонентов (latest — из часового кэша)."""
    return components.list_components(home=HOME)


def _slate_listen_port():
    conf = APP.get("conf") or CONF
    try:
        return int(conf.get("listen_port") or CONF["listen_port"])
    except (TypeError, ValueError):
        return int(CONF["listen_port"])


def _slate_update_ctx():
    """Всё, что нужно апдейтер-у: текущий argv, интерпретатор, pid и порт."""
    return {"home": HOME, "argv": list(sys.argv[1:]), "python": sys.executable,
            "port": _slate_listen_port(), "pid": os.getpid()}


def _slate_exit_soon(delay=0.6):
    """Выйти сразу после ответа клиенту: detached-апдейтер ждёт pid и порт."""
    def _bye():
        try:
            save = APP.get("save_state")
            if save:
                save()
        except Exception:
            pass
        os._exit(0)

    timer = threading.Timer(delay, _bye)
    timer.daemon = True
    timer.start()
    return timer

HIST = 60                 # окно графиков, секунд (столько же ждёт app.js)
REQ_KEEP = 200            # сколько запросов хранить в таблице Recent
LOG_KEEP = 2000           # строк буфера журнала
METRICS_EVERY = 0.25      # опрос /metrics, c
SLOTS_EVERY = 0.5         # опрос /slots, c
HW_EVERY = 1.0            # опрос NVML/psutil, c

EXPERT_RE = re.compile(r"(ffn_\w+_exps|ffn_\w+_shexp|\bexperts?\b)", re.I)
EMB_RE = re.compile(r"^(token_embd|output)\.weight$|(^|\.)ple(_|\.)|(per_layer_token_embd| embedding)", re.I)

num = lambda v: v if isinstance(v, (int, float)) and v == v and abs(v) != float("inf") else None

_warned = {}


def warn_once(key, text, every=60.0):
    """Печатать редкие повторные ошибки не чаще раза в every секунд (иначе лог забивается)."""
    now = time.time()
    if _warned.get(key, 0) + every > now:
        return
    _warned[key] = now
    print(text, flush=True)


# ------------------------------------------------------------------ GGUF

class Weights:
    """Разбор заголовка GGUF: сколько байт весов и что это за веса.

    Берём только метаданные и список тензоров - первые мегабайты файла, сами веса
    не читаем.  Размер тензора = разница выровненных смещений; у разделённого
    GGUF (...-00001-of-00002.gguf) данные продолжают смещения в следующих частях.
    """

    def __init__(self, path):
        self.path = path
        self.ok = False
        self.error = ""
        self.total = 0
        self.expert = 0
        self.emb = 0
        self.dense = 0
        self.attn_layers = 0
        self.moe_layers = 0
        self.n_layer = 0
        self.align = 32
        self.ftype = ""
        self.name = ""
        self.arch = ""
        self.has_mtp = False
        self.has_per_layer_token_embd = False
        self.reasoning_template = False
        self.chat_template = ""
        self.expert_count = 0
        self.n_kv_heads = self.n_heads = 0
        self.head_dim = self.v_dim = 0
        self.experts_per_layer = 0
        self.file_bytes = 0
        self.data_start = 0
        self.dtypes = set()                           # ggml-типы тензоров: 142 = PQ2_0 (форк PrismML)
        try:
            self._read()
        except Exception as exc:                      # файл мог уехать/не читаться
            self.error = "%s: %s" % (exc.__class__.__name__, exc)

    def _parts(self):
        """Разделённый GGUF (...-00001-of-00002.gguf): метаданные в первой части, данные - по частям."""
        m = re.search(r"-(\d+)-of-(\d+)\.gguf$", self.path, re.I)
        if not m:
            return [self.path]
        total_n = int(m.group(2))
        out = []
        for i in range(1, total_n + 1):
            p = self.path[:m.start()] + "-%05d-of-%05d.gguf" % (i, total_n)
            if os.path.exists(p):
                out.append(p)
        return out or [self.path]

    def _read(self):
        types = {0: ("B", 1), 1: ("b", 1), 2: ("H", 2), 3: ("h", 2), 4: ("I", 4), 5: ("i", 4),
                 6: ("f", 4), 7: ("?", 1), 10: ("Q", 8), 11: ("q", 8), 12: ("d", 8)}
        with open(self.path, "rb") as fh:
            if fh.read(4) != b"GGUF":
                return
            version, n_tensors, n_kv = struct.unpack("<IQQ", fh.read(4 + 8 + 8))
            self.version = version
            n_tensors, n_kv = int(n_tensors), int(n_kv)
            if n_tensors < 0 or n_tensors > 5_000_000 or n_kv > 200_000:
                return
            kv = {}
            for _ in range(n_kv):
                k = self._str(fh)
                t = struct.unpack("<I", fh.read(4))[0]
                kv[k] = self._val(fh, t, types)
            offs, names = [], []
            for _ in range(n_tensors):
                names.append(self._str(fh))
                nd = struct.unpack("<I", fh.read(4))[0]
                fh.read(8 * nd)
                self.dtypes.add(struct.unpack("<I", fh.read(4))[0])
                offs.append(struct.unpack("<Q", fh.read(8))[0])
            hdr_end = fh.tell()
        self.align = int(kv.get("general.alignment", 32) or 32)
        self.ftype = str(kv.get("general.file_type", ""))
        self.name = str(kv.get("general.name", "") or "")
        # Возможности модели - по содержимому GGUF, без привязки к семействам:
        # MTP-тензоры (*.nextn.*) и reasoning-маркеры в chat-шаблоне из метаданных.
        self.has_mtp = any("nextn" in n.lower() for n in names)
        # per_layer_token_embd.weight - тензор, который llama.cpp требует у qwen4exp;
        # его отсутствие - признак dense-экспорта Strata (см. catalog.is_strata_export).
        self.has_per_layer_token_embd = any(str(n).startswith("per_layer_token_embd") for n in names)
        self.chat_template = str(kv.get("tokenizer.chat_template") or "")
        _tt = self.chat_template.lower()
        self.reasoning_template = ("<think" in _tt or "</think" in _tt
                                     or "reasoning_content" in _tt)
        archs = {k.split(".", 1)[0] for k in kv if "." in k and not k.startswith("general.")
                 and not k.startswith("tokenizer.") and not k.startswith("local.")}
        self.arch = sorted(archs)[0] if archs else ""
        for k, v in kv.items():
            if k.endswith(".block_count"):
                self.n_layer = int(v or 0)
            elif k.endswith(".expert_count"):
                self.expert_count = int(v or 0)
        if not offs:
            return
        parts = self._parts()
        self.data_start = (hdr_end + self.align - 1) // self.align * self.align
        total_data = os.path.getsize(parts[0]) - self.data_start
        for p in parts[1:]:
            total_data += os.path.getsize(p)
        offs_sorted = sorted(offs)
        sizes = [offs_sorted[i + 1] - offs_sorted[i] for i in range(len(offs_sorted) - 1)]
        sizes.append(max(0, total_data - offs_sorted[-1]))
        pairs = sorted(zip(offs, names, sizes), key=lambda x: x[0])
        self.total = sum(sizes)
        self.file_bytes = total_data
        layers, attn = set(), set()
        self.groups = {}
        for off, name, size in pairs:
            key = re.sub(r"^blk\.\d+\.", "blk.N.", name)
            g = self.groups.setdefault(key, [0, 0])
            g[0] += 1
            g[1] += size
            m = re.search(r"blk\.(\d+)\.", name)
            if EXPERT_RE.search(name):
                self.expert += size
                if m:
                    layers.add(int(m.group(1)))
            elif EMB_RE.search(name):
                self.emb += size                       # эмбеддинги: llama.cpp держит их в RAM
            else:
                self.dense += size
                if m and re.search(r"attn_(q|k|v)", name):
                    attn.add(int(m.group(1)))
        self.moe_layers = len(layers)
        self.attn_layers = len(attn) or self.n_layer
        if not self.n_layer:
            self.n_layer = (max(layers) + 1) if layers else 0
        for k, v in kv.items():
            if k.endswith(".attention.head_count_kv"):
                self.n_kv_heads = int(v[0] if isinstance(v, list) else v)
            elif k.endswith(".attention.head_count"):
                self.n_heads = int(v[0] if isinstance(v, list) else v)
            elif k.endswith(".attention.key_length"):
                self.head_dim = int(v)
            elif k.endswith(".attention.value_length"):
                self.v_dim = int(v)
        self.ok = self.total > 0

    def kv_bytes(self, n_ctx):
        """KV-кэш: attention-слои x n_ctx x головы x (K+V) x ~1.06 байта (q8_0)."""
        n = self.attn_layers or self.n_layer
        if not (n and n_ctx):
            return 0.0
        heads = self.n_kv_heads or self.n_heads or 1
        dk = self.head_dim or 128
        dv = self.v_dim or dk
        return float(n * n_ctx * (dk + dv) * heads * 1.06)

    def measured_split(self, vram_used, kv_est, overhead=0.30 * 1024 ** 3):
        """Куда реально легли веса: llama.cpp набивает VRAM по тензорам, эмбеддинги держит в RAM.

        Считаем от измеренного NVML: в VRAM помещается vram_used минус KV минус служебное,
        из этого сначала плотные веса, затем столько экспертов, сколько влезло.
        """
        if not self.ok:
            return None
        if not vram_used or vram_used < 1.0e9:
            return None                                # модель сейчас выгружена - показывать нечего
        avail = max(0.0, (vram_used or 0) - (kv_est or 0) - overhead)
        vram_w = min(self.total - self.emb, avail)
        exp_vram = max(0.0, vram_w - self.dense)
        exp_vram = min(exp_vram, self.expert)
        ram_w = max(0.0, self.total - vram_w - exp_vram * 0)
        return {"vram": vram_w + 0.0, "ram": self.total - vram_w, "expert_vram": exp_vram,
                "expert_ram": max(0.0, self.expert - exp_vram), "emb": self.emb, "dense": self.dense,
                "kv": kv_est, "total": self.total, "measured": bool(vram_used)}

    @staticmethod
    def _str(fh):
        n = struct.unpack("<Q", fh.read(8))[0]
        return fh.read(n).decode("utf-8", "replace")

    def _val(self, fh, t, types):
        if t == 8:                                    # string
            return self._str(fh)
        if t == 9:                                    # array
            el = struct.unpack("<I", fh.read(4))[0]
            n = struct.unpack("<Q", fh.read(8))[0]
            return [self._val(fh, el, types) for _ in range(n)]
        if t in types:
            fmt, size = types[t]
            return struct.unpack("<" + fmt, fh.read(size))[0]
        raise ValueError("GGUF type %s" % t)


# --------------------------------------------------------------- upstream + metrics

ANSI = re.compile(r"\x1b\[[0-9;]*m")
LOG_RE = re.compile(r"^\s*([\d:.]+)\s+([IWED])\s+(\w+)\s*[:\s](.*)$")
LVL = {"I": "info", "W": "warn", "E": "err", "D": "debug"}
SRC = {"srv": "srv", "cmn": "eng", "grpc": "eng"}
AREA_RE = re.compile(r"^([A-Za-z_][\w.-]{0,30}):\s")   # the module a llama line names: "common_param: ..."


def fetch(host, port, path, timeout=2.0):
    """Короткий запрос к llama-server: (status, bytes). None - если сервер не отвечает."""
    try:
        conn = http.client.HTTPConnection(host, port, timeout=timeout)
        headers = {"Accept": "*/*", "Connection": "close"}
        key = upstream()[2]
        if key:
            headers["Authorization"] = "Bearer " + key
        conn.request("GET", path, headers=headers)
        resp = conn.getresponse()
        body = resp.read()
        conn.close()
        return resp.status, body
    except Exception:
        return None


def parse_prom(text):
    """Prometheus-текст -> {имя: сумма} и {имя: [(labels, value)]}. Метка сохраняется
    только у второго вида - по ней считаем acccept по позиции драфта."""
    sums, series = {}, {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        m = re.match(r"^([A-Za-z_:][\w:]*)(?:\{(.*?)\})?\s+([-\d.eE+naNfF]+)$", line)
        if not m:
            continue
        name, labels, val = m.group(1), m.group(2) or "", float(m.group(3))
        sums[name] = sums.get(name, 0.0) + val
        series.setdefault(name, []).append((labels, val))
    return sums, series


def pick(sums, *cands):
    """Первый существующий счётчик из кандидатов (имена в llama.cpp меняются между билдами)."""
    for c in cands:
        if c in sums:
            return sums[c]
    for c in cands:                                  # мягкий поиск по подстроке
        for name in sums:
            if c.strip(":").replace("_total", "") in name:
                return sums[name]
    return None


class Metrics:
    """Опрос /metrics и /slots; по разнице счётчиков - живые скорости decode/prefill."""

    PROMPT_TOK = ("llamacpp:prompt_tokens_total",)               # новые прочитанные токены (без кэша)
    PRED_TOK = ("llamacpp:tokens_predicted_total", "llamacpp:predicted_tokens_total")
    PROMPT_SEC = ("llamacpp:prompt_seconds_total",)
    PRED_SEC = ("llamacpp:tokens_predicted_seconds_total", "llamacpp:predicted_seconds_total")
    DRAFT = ("llamacpp:spec_decode_num_draft_tokens_total",)
    ACC = ("llamacpp:spec_decode_num_accepted_tokens_total",)
    STEPS = ("llamacpp:spec_decode_num_drafts_total",)
    CACHE = ("llamacpp:prompt_tokens_cached_total",)
    QUEUE = ("llamacpp:requests_deferred",)
    PROCESSING = ("llamacpp:requests_processing",)
    NMAX = ("llamacpp:n_tokens_max",)
    KV = ("llamacpp:kv_cache_usage", "llamacpp:kv_cache_cells")

    def __init__(self, conf):
        self.conf = conf
        self.lock = threading.Lock()
        self.sums = {}
        self.series = {}
        self.slots = []
        self.props = {}
        self.samples = deque(maxlen=8)               # (t, prompt_tok, pred_tok, prompt_sec, pred_sec)
        self.dec_tps = None
        self.pref_tps = None
        self.d_dec = self.d_pref = 0.0
        self.active = False
        self.queue = 0
        self.kv = None
        self.drafts = 0.0
        self.accepted = 0.0
        self.steps = 0.0
        self.processing = 0
        self.nmax = 0.0
        self.cache_hit = 0.0
        self.last_err = None
        self._child_port = None
        self._child_t = 0.0

    def poll(self):
        got = False
        m = fetch(*upstream()[:2], "/metrics", 1.5)
        if m and m[0] == 200:
            s, ser = parse_prom(m[1].decode("utf-8", "replace"))
            with self.lock:
                self.sums, self.series = s, ser
            got = True
        sl = fetch(*upstream()[:2], "/slots", 1.5)
        if sl and sl[0] == 200:
            try:
                with self.lock:
                    self.slots = json.loads(sl[1].decode("utf-8", "replace"))
            except Exception:
                pass
        else:
            # router-режим: /slots на роутере требует имя модели (400) -
            # берём слоты/метрики напрямую у child-процесса загруженной модели
            now0 = time.time()
            if not self._child_port or now0 - self._child_t > 5:
                self._child_port = router_child_port()
                self._child_t = now0
            if self._child_port:
                csl = fetch(*upstream()[:2], str(self._child_port), "/slots", 1.5)
                if csl and csl[0] == 200:
                    try:
                        with self.lock:
                            self.slots = json.loads(csl[1].decode("utf-8", "replace"))
                    except Exception:
                        pass
                cm = fetch(*upstream()[:2], str(self._child_port), "/metrics", 1.5)
                if cm and cm[0] == 200:
                    s, ser = parse_prom(cm[1].decode("utf-8", "replace"))
                    with self.lock:
                        self.sums, self.series = s, ser
                    got = True
        if not got:
            self.last_err = (sl[1][:120].decode("utf-8", "replace") if sl and sl[0] != 200 else "unreachable")

    def thread(self):
        while True:
            self.poll()
            self._rates()
            time.sleep(METRICS_EVERY)

    def _rates(self):
        with self.lock:
            s = self.sums
            pt, dt = pick(s, *self.PROMPT_TOK), pick(s, *self.PRED_TOK)
            ps, ds = pick(s, *self.PROMPT_SEC), pick(s, *self.PRED_SEC)
            self.queue = int(pick(s, *self.QUEUE) or 0)
            self.processing = int(pick(s, *self.PROCESSING) or 0)
            self.nmax = pick(s, *self.NMAX) or 0.0
            self.kv = pick(s, *self.KV)
            self.drafts = pick(s, *self.DRAFT) or 0.0
            self.accepted = pick(s, *self.ACC) or 0.0
            self.steps = pick(s, *self.STEPS) or 0.0
            self.cache_hit = pick(s, *self.CACHE) or 0.0
        if pt is None or dt is None:
            return
        now = time.time()
        self.samples.append((now, pt, dt, ps or 0.0, ds or 0.0))
        base = None
        for row in self.samples:                    # окно ~1 с, но не меньше пары миллисекунд
            if now - row[0] >= 0.9:
                base = row
        if base is None and len(self.samples) > 1:
            base = self.samples[0]
        if base is None:
            return
        dt_wall = max(1e-3, now - base[0])
        d_pt, d_dt = pt - base[1], dt - base[2]
        d_ps, d_ds = (ps or 0.0) - base[3], (ds or 0.0) - base[4]
        self.dec_tps = d_dt / d_ds if d_ds > 0.05 else d_dt / dt_wall
        self.pref_tps = d_pt / d_ps if d_ps > 0.05 else d_pt / dt_wall
        self.d_dec, self.d_pref = d_dt, d_pt
        self.active = (d_dt > 0) or (d_pt > 0)


# ------------------------------------------------------------------- hardware

THROTTLE = {1: "простой", 2: "лимит часов приложения", 4: "лимит мощности (программный)", 8: "аппаратное замедление", 16: "синхронизация с GPU",
            32: "тепловой троттлинг (программный)", 64: "тепловой троттлинг (аппаратный)", 128: "power brake (питание)", 256: "лимит часов дисплея", 512: "лимит платы", 1024: "политика надёжности"}


class Hardware:
    """NVML + psutil: загрузка GPU и системные метрики."""

    def __init__(self):
        self.lock = threading.Lock()
        self.gpus = []
        self.hist = []
        self.static = {"gpus": [], "cpu_name": "", "driver": "", "cuda": ""}
        self.ram_used = self.ram_total = 0
        self.cpu = 0.0
        self.disk_read_mb = 0.0
        self.disk_hist = []
        self.ram_parts = None
        self.weights = None                          # объект Weights для разнесения по tier'ам
        self.proc_rss = 0
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", FutureWarning)   # pynvml vs nvidia-ml-py
                import pynvml as nv
                nv.nvmlInit()
            self.nv = nv
            self.nv_ok = True
        except Exception:
            self.nv, self.nv_ok = None, False
        try:
            import psutil
            self.ps = psutil
        except Exception:
            self.ps = None
        self.prev_io = None
        self.prev_t = time.time()
        self.split = None
        self.kv_bytes = 0.0
        self._init_gpus()

    def _init_gpus(self):
        if self.ps:
            # имя CPU собираем всегда, даже без NVML (mac/Linux без NVIDIA-карт)
            try:
                self.static["cpu_name"] = self._cpu_name()
            except Exception:
                pass
        if not self.nv_ok:
            return
        nv = self.nv
        try:
            n = nv.nvmlDeviceGetCount()
        except Exception:
            self.nv_ok = False
            return
        self.static["driver"] = str(nv.nvmlSystemGetDriverVersion())
        try:
            cv = nv.nvmlSystemGetCudaDriverVersion_v2()
            self.static["cuda"] = "%d.%d" % (cv // 1000, cv % 1000)
        except Exception:
            pass
        for i in range(n):
            h = nv.nvmlDeviceGetHandleByIndex(i)
            self.static["gpus"].append({"index": i, "name": str(nv.nvmlDeviceGetName(h))})
            self.hist.append({"index": i, "util": [None] * HIST, "power": [None] * HIST, "temp": [None] * HIST,
                              "mem_used": [None] * HIST, "pcie_rx_mb": [None] * HIST, "pcie_tx_mb": [None] * HIST})

    @staticmethod
    def _cpu_name():
        try:
            out = subprocess.run(["reg", "query", r"HKLM\HARDWARE\DESCRIPTION\System\CentralProcessor\0",
                                  "/v", "ProcessorNameString"], capture_output=True, text=True, timeout=5).stdout
            m = re.search(r"ProcessorNameString\s+REG_SZ\s+(.+)", out)
            if m:
                return m.group(1).strip()
        except Exception:
            pass
        try:                                        # macOS
            out = subprocess.run(["sysctl", "-n", "machdep.cpu.brand_string"],
                                 capture_output=True, text=True, timeout=5).stdout
            if out.strip():
                return out.strip()
        except Exception:
            pass
        try:                                        # Linux
            with open("/proc/cpuinfo", encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    if line.startswith("model name"):
                        return line.split(":", 1)[1].strip()
        except Exception:
            pass
        return ""

    def _push(self, row, key, val):
        row[key] = (row[key] + [val])[-HIST:]

    def sample(self):
        now = time.time()
        gpus = []
        with self.lock:
            if self.nv_ok:
                nv = self.nv
                for i, meta in enumerate(self.static["gpus"]):
                    h = nv.nvmlDeviceGetHandleByIndex(i)
                    g = {"index": i}
                    try:
                        g["util"] = float(nv.nvmlDeviceGetUtilizationRates(h).gpu)
                    except Exception:
                        pass
                    try:
                        g["temp"] = float(nv.nvmlDeviceGetTemperature(h, nv.NVML_TEMPERATURE_GPU))
                    except Exception:
                        pass
                    try:
                        g["power"] = nv.nvmlDeviceGetPowerUsage(h) / 1000.0
                        g["power_limit"] = nv.nvmlDeviceGetEnforcedPowerLimit(h) / 1000.0
                    except Exception:
                        pass
                    try:
                        mi = nv.nvmlDeviceGetMemoryInfo(h)
                        g["mem_used"], g["mem_total"] = float(mi.used), float(mi.total)
                    except Exception:
                        pass
                    for key, const in (("sm_clock", "NVML_CLOCK_SM"), ("mem_clock", "NVML_CLOCK_MEM")):
                        try:
                            g[key] = float(nv.nvmlDeviceGetClockInfo(h, getattr(nv, const)))
                        except Exception:
                            pass
                    try:
                        bits = nv.nvmlDeviceGetCurrentClocksThrottleReasons(h)
                        _parts = [v for b, v in THROTTLE.items() if bits & b]
                        _rest = bits & ~sum(THROTTLE)
                        if _rest:
                            _parts.append("0x%x" % _rest)
                        g["throttle"] = " + ".join(_parts)
                    except Exception:
                        pass
                    try:
                        g["pcie_gen"] = nv.nvmlDeviceGetCurrPcieLinkGeneration(h)
                        g["pcie_width"] = nv.nvmlDeviceGetCurrPcieLinkWidth(h)
                    except Exception:
                        pass
                    for key, which in (("pcie_rx_mb", "NVML_PCIE_UTIL_RX_BYTES"), ("pcie_tx_mb", "NVML_PCIE_UTIL_TX_BYTES")):
                        try:
                            g[key] = nv.nvmlDeviceGetPcieThroughput(h, getattr(nv, which)) / 1024.0
                        except Exception:
                            g[key] = None
                    g["vram_parts"] = self._vram_parts(g)
                    row = self.hist[i]
                    for key in ("util", "power", "temp", "mem_used", "pcie_rx_mb", "pcie_tx_mb"):
                        self._push(row, key, g.get(key))
                    gpus.append(g)
            self.gpus = gpus
            if self.weights and self.weights.ok and gpus:
                used = sum(g.get("mem_used") or 0 for g in gpus)
                self.split = self.weights.measured_split(used, self.kv_bytes)
            if self.ps:
                self.cpu = self.ps.cpu_percent()
                vm = self.ps.virtual_memory()
                self.ram_total, self.ram_used = float(vm.total), float(vm.total - vm.available)
                io = self.ps.disk_io_counters()
                if io is not None:
                    if self.prev_io is not None:
                        d = (io.read_bytes - self.prev_io.read_bytes) / max(0.2, now - self.prev_t) / 1024 ** 2
                        self.disk_read_mb = max(0.0, d)
                    self.prev_io, self.prev_t = io, now
                    self.disk_hist = (self.disk_hist + [self.disk_read_mb])[-HIST:]
                self.proc_rss = self._server_rss()
                self.ram_parts = self._ram_parts()

    def _server_rss(self):
        if not self.ps:
            return 0
        for p in self.ps.process_iter(["name"]):
            try:
                if (p.info["name"] or "").lower().startswith("llama-server"):
                    return p.memory_info().rss
            except Exception:
                pass
        return 0

    def _vram_parts(self, g):
        """Experts / KV / Other в VRAM: эксперты - из GGUF, KV - по n_ctx и форме модели."""
        w, sp = self.weights, self.split
        if not w or not w.ok or not sp or not g.get("mem_used"):
            return None
        used = g["mem_used"]
        experts = min(sp["expert_vram"], used)
        kv = min(self.kv_bytes, max(0.0, used - experts))
        return {"experts": experts, "kv": kv, "other": max(0.0, used - experts - kv)}

    def _ram_parts(self):
        w = self.weights
        if not w or not w.ok:
            return None
        sp = self.split
        exp = sp["expert_ram"] if sp else 0
        return {"experts": exp, "other": max(0.0, self.ram_used - exp), "page_cache": self.proc_rss}

    def set_weights(self, weights, n_ctx=0):
        self.weights = weights
        self.kv_bytes = weights.kv_bytes(n_ctx) if weights.ok else 0.0
        self.split = None

    def thread(self):
        while True:
            try:
                self.sample()
            except Exception as exc:
                warn_once("hw", "hardware: %s: %s" % (exc.__class__.__name__, exc))
            time.sleep(HW_EVERY)


# ----------------------------------------------------------------------- logs

class Logs:
    """Хвост --log-file от llama-server + SSE-раздача с курсором."""

    def __init__(self, path):
        self.path = path
        self.lock = threading.Lock()
        self.buf = deque(maxlen=LOG_KEEP)
        self.next_id = 1
        self.instance = "%016x" % (int(time.time() * 1000) & 0xFFFFFFFFFFFFFFFF)
        self.offset = 0
        self.partial = b""
        self.reset = True
        self.dropped = False

    def _emit(self, raw):
        raw = ANSI.sub("", raw).strip()
        if not raw:
            return
        m = LOG_RE.match(raw)
        if m:
            lvl, src, msg = LVL.get(m.group(2), "info"), SRC.get(m.group(3), m.group(3)), m.group(4)
            ts_rel = m.group(1)
        else:
            lvl, src, msg, ts_rel = "info", "srv", raw, ""
        am = AREA_RE.match(msg.lstrip())
        area = am.group(1) if am else ""
        with self.lock:
            if len(self.buf) == LOG_KEEP:
                self.dropped = True
            self.buf.append({"id": self.next_id, "t": time.time(), "ts_rel": ts_rel,
                             "src": src, "lvl": lvl, "msg": msg, "area": area})
            self.next_id += 1

    def tail(self, first=False):
        try:
            size = os.path.getsize(self.path)
        except OSError:
            return
        with self.lock:
            if size < self.offset:                       # ротация или перезапуск сервера
                self.offset, self.partial, self.reset = 0, b"", True
            start = self.offset
            if first and size > 400_000:
                start = size - 400_000
            if size == start:
                return
            self.offset = start
        # читаем байты: смещение и размер файла байтовые, а UTF-8-строка
        # читалась бы символами и неполная строка дублировалась на следующем тике
        with open(self.path, "rb") as fh:
            fh.seek(self.offset)
            data = fh.read(size - self.offset)
            self.offset = fh.tell()
        if not data:
            return
        self.partial += data
        if b"\n" not in self.partial:
            return
        lines = self.partial.split(b"\n")
        self.partial = lines.pop()                       # недописанный хвост ждёт следующего тика
        for raw in lines:
            self._emit(raw.decode("utf-8", "replace"))

    def since(self, after):
        with self.lock:
            lines = [x for x in self.buf if x["id"] > (after or 0)]
            reset, self.reset = self.reset, False
            dropped, self.dropped = self.dropped, False
            return {"instance_id": self.instance, "lines": lines, "next": self.next_id - 1,
                    "reset": reset, "dropped": dropped}

    def thread(self):
        self.tail(first=True)
        while True:
            try:
                self.tail()
            except Exception as exc:
                warn_once("logs", "logs: %s: %s (файл %s)" % (exc.__class__.__name__, exc, self.path))
            time.sleep(0.2)


# ------------------------------------------------------------------ requests

class Requests:
    """Журнал запросов через прокси: id, endpoint, токены, скорость, длительность, причина конца."""

    def __init__(self):
        self.lock = threading.Lock()
        self.log = []
        self.running = {}
        self.seq = 0
        self.started = time.time()
        self.t = {"requests": 0, "prompt": 0.0, "reused": 0.0, "written": 0.0, "prompt_ms": 0.0, "decode_ms": 0.0}
        self.best_dec = None
        self.best_pre = None
        self.cost = {}

    def begin(self, path, api, slot, prompt_est):
        with self.lock:
            self.seq += 1
            rid = "r_%04d" % self.seq
            self.running[rid] = {"id": rid, "path": path, "api": api, "slot": slot, "t0": time.time(),
                                 "prompt": prompt_est, "first": None, "last": None, "chunks": 0}
            return rid

    def touch(self, rid, tokens=1):
        with self.lock:
            info = self.running.get(rid)
            if not info:
                return
            now = time.time()
            info["last"] = now
            info["chunks"] += tokens
            if info["first"] is None:
                info["first"] = now

    def finish(self, rid, usage=None, timings=None, finish=None, error=None):
        """usage/timings - из тела ответа llama-server; для stream их может не быть -
        тогда токены считаем по чанкам, а время по стенклоку прокси."""
        with self.lock:
            info = self.running.pop(rid, None)
            if not info:
                return None
            now = time.time()
            usage, timings = usage or {}, timings or {}
            prompt = usage.get("prompt_tokens") or info["prompt"] or timings.get("prompt_n") or 0
            reused = (usage.get("prompt_tokens_details") or {}).get("cached_tokens") or 0
            written = usage.get("completion_tokens") or info["chunks"] or timings.get("predicted_n") or 0
            ttft = timings.get("ttft_ms") or ((info["first"] - info["t0"]) * 1000 if info["first"] else None)
            dec_ms = timings.get("predicted_ms") or \
                ((info["last"] - (info["first"] or info["t0"])) * 1000 if info["last"] else 0)
            pr_ms = timings.get("prompt_ms")
            rate = timings.get("predicted_per_second")
            if not rate and dec_ms and written:
                rate = written / (dec_ms / 1000.0)
            pre_rate = timings.get("prompt_per_second")
            if not pre_rate and pr_ms and prompt - reused > 0:
                pre_rate = (prompt - reused) / (pr_ms / 1000.0)
            row = {"id": rid, "time": info["t0"], "slot": info["slot"], "path": info["path"], "api": info["api"],
                   "prompt_tokens": prompt, "reused": reused, "prompt_ms": pr_ms, "output_tokens": written,
                   "decode_tok_s": rate, "prefill_tok_s": pre_rate, "duration_s": now - info["t0"],
                   "ttft_s": ttft / 1000.0 if ttft else None, "finish": finish or ("error" if error else "stop"),
                   "draft_len": None, "drafts_accepted": timings.get("draft_n_accepted"),
                   "drafts_offered": timings.get("draft_n")}
            self.log.insert(0, row)
            del self.log[REQ_KEEP:]
            self.t["requests"] += 1
            self.t["prompt"] += prompt
            self.t["reused"] += min(reused, prompt)
            self.t["written"] += written
            self.t["prompt_ms"] += pr_ms or 0
            self.t["decode_ms"] += dec_ms or 0
            if rate and (not self.best_dec or rate > self.best_dec["tok_s"]):
                self.best_dec = {"tok_s": rate, "id": rid, "output_tokens": written, "time": info["t0"]}
            if pre_rate and (not self.best_pre or pre_rate > self.best_pre["tok_s"]):
                self.best_pre = {"tok_s": pre_rate, "id": rid, "read_tokens": prompt - reused, "time": info["t0"]}
            return row

    def snapshot(self):
        with self.lock:
            return list(self.log[:60]), dict(self.t), dict(self.best_dec or {}), dict(self.best_pre or {}), \
                len(self.running), dict(self.cost), self.started, [dict(v) for v in self.running.values()]


    def live(self):
        """Живые скорость и фаза по незакрытым запросам прокси.

        Нужно потому, что llama.cpp обновляет llamacpp:* счётчики только по завершении
        задачи, а героем вкладки должен быть текущий tok/s. Токены считаем по SSE-чанкам,
        prompt - оценка по длине тела (4 символа на токен), поэтому prefill во время
        чтения приблизительный.
        """
        with self.lock:
            infos = [dict(v) for v in self.running.values()]
        now = time.time()
        # протухшие записи: поток прокси мог зависнуть на мёртвом клиенте/апстриме,
        # а запись осталась - без токенов и без активности дольше 10 мин она не живая:
        # иначе состояние навсегда "reading/generating" и кнопки управления мертвы
        infos = [i for i in infos if now - max(i["t0"], i["last"] or 0) <= 600]
        if not infos:
            return None
        dec = pre = None
        gen = 0
        state = "reading"
        for i in infos:
            toks, t0, first = i["chunks"], i["t0"], i["first"]
            gen += toks
            if first:
                state = "generating"
                d = toks / max(0.15, now - first)
                dec = d if dec is None else max(dec, d)
                p = (i["prompt"] or 0) / max(0.05, first - t0)
                pre = p if pre is None else max(pre, p)
        return {"dec": dec, "pre": pre, "state": state, "generated": gen,
                "elapsed": now - min(i["t0"] for i in infos)}


# ------------------------------------------------------------------- monitor


class Transcripts:
    """Записи для страницы /api-monitor: что модель получила, что подумала и что ответила.

    Формат /api/monitor (monitor.js читает те же поля). Тексты
    обрезаются на CAP символов на поле, хранится последних KEEP записей.
    """

    KEEP = 30
    CAP = 40_000

    def __init__(self):
        self.lock = threading.Lock()
        self.rec = {}
        self.order = deque(maxlen=self.KEEP)

    # ------------------------------------------------------------- запись
    def begin(self, rid, path, api, body, model, stream, fmt):
        if not model:
            model = (APP.get("state").display_name() if APP.get("state") else "") or "llama.cpp"
        raw = ""
        tools = []
        try:
            obj = json.loads(body.decode("utf-8", "replace"))
            raw = json.dumps(obj, ensure_ascii=False)
            for t in obj.get("tools") or []:
                fn = t.get("function") or t
                params = []
                props = ((fn.get("parameters") or {}).get("properties")) or {}
                need = set((fn.get("parameters") or {}).get("required") or [])
                for name, spec in props.items():
                    params.append({"name": name, "type": (spec or {}).get("type", ""),
                                   "required": name in need, "description": (spec or {}).get("description", "")})
                tools.append({"name": fn.get("name", ""), "description": fn.get("description", ""), "params": params})
        except Exception:
            raw = (body or b"")[:self.CAP].decode("utf-8", "replace")
        rec = {"id": rid, "path": path, "api": api, "model": model, "state": "queued", "started_at": time.time(),
               "stream": bool(stream), "response_format": fmt, "tools": tools, "wallclock_s": None,
               "input": raw[:self.CAP], "input_truncated": len(raw) > self.CAP,
               "output": "", "reasoning": "", "calls": {}, "http_status": None, "usage": None, "timings": None,
               "first_token_s": None, "response": None, "response_truncated": False, "error": None}
        with self.lock:
            self.rec[rid] = rec
            self.order.append(rid)
            while len(self.rec) > self.KEEP:
                self.rec.pop(self.order.popleft(), None)
        return rec

    def note(self, rid, content=None, reasoning=None, calls=None, tokens=1):
        with self.lock:
            rec = self.rec.get(rid)
            if not rec:
                return
            if rec["state"] == "queued":
                rec["state"] = "generating"
                if rec["first_token_s"] is None:
                    rec["first_token_s"] = time.time() - rec["started_at"]
            if content:
                rec["output"] = (rec["output"] + content)[:self.CAP * 2]
            if reasoning:
                rec["reasoning"] = (rec["reasoning"] + reasoning)[:self.CAP * 2]
            for c in calls or []:
                i = c.get("index", 0)
                tgt = rec["calls"].setdefault(i, {"id": "", "name": "", "arguments": ""})
                if c.get("id"):
                    tgt["id"] = c["id"]
                fn = c.get("function") or {}
                if fn.get("name"):
                    tgt["name"] += fn["name"]
                if fn.get("arguments"):
                    tgt["arguments"] += fn["arguments"]

    def status(self, rid, code):
        with self.lock:
            if rid in self.rec:
                self.rec[rid]["http_status"] = code

    def finish(self, rid, usage=None, timings=None, error=None, response=None, first=None, status=None):
        with self.lock:
            rec = self.rec.get(rid)
            if not rec:
                return
            rec["usage"] = usage or rec["usage"]
            rec["timings"] = timings or rec["timings"]
            if status is not None:
                rec["http_status"] = status
            if first is not None and rec["first_token_s"] is None:
                rec["first_token_s"] = first
            if response is not None:
                rec["response"] = response[:self.CAP]
                rec["response_truncated"] = len(response) > self.CAP
            if error:
                rec["state"] = "error"
                rec["error"] = error if isinstance(error, dict) else {"message": str(error)}
            else:
                rec["state"] = "completed"
            rec["wallclock_s"] = time.time() - rec["started_at"]

    # ------------------------------------------------------------- выдача
    @staticmethod
    def _row(rec, now):
        return {k: rec.get(k) for k in ("id", "path", "api", "model", "state", "started_at", "first_token_s",
                                         "http_status", "stream", "usage", "timings", "response_format")} | {
            "wallclock_s": rec.get("wallclock_s", now - rec["started_at"])}

    def list(self):
        now = time.time()
        with self.lock:
            rows = [self._row(self.rec[r], now) for r in reversed(self.order) if r in self.rec]
            return {"requests": rows, "capacity": self.KEEP,
                    "in_flight": sum(1 for x in rows if x["state"] in ("queued", "generating"))}

    def get(self, rid):
        now = time.time()
        with self.lock:
            rec = self.rec.get(rid)
            if not rec:
                return None
            d = dict(rec)
            d["tool_calls"] = [v for _, v in sorted(d.pop("calls", {}).items())]
            d["response_truncated"] = (rec.get("response") or "") != "" and len(rec["response"]) >= self.CAP
            d["output_truncated"] = len(d["output"]) > self.CAP
            d["reasoning_truncated"] = len(d["reasoning"]) > self.CAP
            d["output"] = d["output"][:self.CAP]
            d["reasoning"] = d["reasoning"][:self.CAP]
            for c in d["tool_calls"]:
                c["arguments"] = c["arguments"][:self.CAP]
            d["tool_calls_truncated"] = any(len(c["arguments"]) >= self.CAP for c in d["tool_calls"])
            d["wallclock_s"] = d.get("wallclock_s", now - d["started_at"])
            return d

    def clear(self):
        with self.lock:
            keep = [r for r, v in self.rec.items() if v["state"] in ("queued", "generating")]
            self.rec = {r: self.rec[r] for r in keep}
            self.order = deque(keep, maxlen=self.KEEP)


# ------------------------------------------------------------------- state

def state_read(path):
    """slate.state.json: то, что переживает перезапуск Slate (итоги, цены, имя модели)."""
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:
        return {}


def state_write(path, patch):
    data = state_read(path)
    data.update(patch)
    try:
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=1)
    except Exception:
        pass


class State:
    """Собирает один snapshot вида, который ждёт app.js из /api/state/stream."""

    def __init__(self, conf, metrics, hw, reqs):
        self.conf, self.m, self.hw, self.r = conf, metrics, hw, reqs
        self.dec_hist = [None] * HIST
        self.pre_hist = [None] * HIST
        self.slot_hist = [[None] * HIST]
        self.weights = None
        self.props = {}
        self.props_t = 0.0
        self.server_start = time.time()
        self.live_dec = None
        self.loaded = False
        self.loading = False
        self.reachable = False
        self.known = state_read(conf["state_file"]).get("model", {}) or {}

    def _refresh_meta_strata(self):
        """В режиме strata /props не существует: модель из Provider.status()."""
        prov = provider.Provider(cfg=PROVIDER_CFG)
        try:
            self.reachable = bool(prov.health())
            st = prov.status()
        except Exception:
            self.reachable = False
            st = {}
        self.props = {"model_path": "", "model_alias": (st.get("model") or "")}
        self.loading = False
        self.loaded = bool(self.reachable)
        self.remember()

    def refresh_meta(self):
        now = time.time()
        if now - self.props_t < 5:
            return
        self.props_t = now
        if PROVIDER_CFG.get("provider") == "strata":
            self._refresh_meta_strata()
            return
        got = fetch(*upstream()[:2], "/props", 1.5)
        if got and got[0] == 200:
            try:
                self.props = json.loads(got[1].decode("utf-8", "replace"))
                self.reachable = True
            except Exception:
                self.props = {}
            mp = str(self.props.get("model_path") or "")
            if not mp or mp.lower() == "none" or mp.lower().endswith(".exe"):
                # router /props не знает модель: спрашиваем child загруженной
                cp = router_child_port()
                if cp:
                    cg = fetch(*upstream()[:2], str(cp), "/props", 1.5)
                    if cg and cg[0] == 200:
                        try:
                            self.props = json.loads(cg[1].decode("utf-8", "replace"))
                        except Exception:
                            pass
        else:
            # прошлые /props остаются в памяти - но выводить их как нынешние нельзя:
            # шапка рисует "Answering" по устаревшим данным, когда движок уже лёг
            self.reachable = False
        h = fetch(*upstream()[:2], "/health", 1.5)
        txt = ""
        if h:
            try:
                txt = json.loads(h[1].decode("utf-8", "replace")).get("status", "")
            except Exception:
                txt = h[1].decode("utf-8", "replace")[:80]
        self.loading = "loading" in txt.lower()
        self.loaded = bool(self.reachable and self.props) and not self.loading
        if self.props.get("model_path") and str(self.props["model_path"]).lower() not in ("none",) \
                and not str(self.props["model_path"]).lower().endswith(".exe") \
                and (self.weights is None or not self.weights.ok
                     or self.weights.path != self.props["model_path"]):
            path = self.props["model_path"]
            if os.path.exists(path):
                self.weights = Weights(path)
                n_ctx = int(self.props.get("n_ctx") or (self.props.get("default_generation_settings") or {})
                            .get("n_ctx") or 0)
                self.hw.set_weights(self.weights, n_ctx)
        self.remember()

    def display_name(self):
        """Короткое имя модели для шапки: general.name из GGUF, иначе alias, иначе имя файла.

        Пока движок ещё не отвечает /props (первый запрос после старта или при
        --lazy-mode), берём модель из сохранённых настроек запуска — то есть ту,
        что выбрана в поле «Модель». Имя из slate.state.json (прошлый запуск) —
        только если файл той модели ещё на диске: иначе шапка показывала бы
        удалённую Qwen4 вместо выбранной Bonsai.
        """
        if self.weights and self.weights.name:
            return self.weights.name
        if time.time() - getattr(self, "_rn_t", 0.0) > 5:
            self._rn_t = time.time()
            self._rn = ""
            for x in router_models_list(timeout=1.0) or []:
                if not isinstance(x, dict) or _model_status(x) != "loaded":
                    continue
                args = (x.get("status") or {}).get("args") or []
                for i, a in enumerate(args):
                    if a == "--model" and i + 1 < len(args):
                        self._rn = re.sub(r"\.gguf$", "", os.path.basename(str(args[i + 1])), flags=re.I)
                        break
        if getattr(self, "_rn", ""):
            return self._rn
        # имя загруженной модели роутера (выше) приоритетнее alias сервера
        alias = self.props.get("model_alias") or ""
        if alias and not alias.lower().endswith(".gguf"):
            return alias
        known = str(self.known.get("path") or "")
        if known and not os.path.isfile(known):
            known = ""                                # файл убран с диска: имя уже неправда
        path = alias or self.props.get("model_path") or self._configured_model() or known or ""
        if not path:
            return (self.known.get("name") or "") if known else ""
        return re.sub(r"(-\d+-of-\d+)?\.gguf$", "", os.path.basename(path), flags=re.I)

    def _configured_model(self):
        """Путь модели из настроек запуска (её видно в поле «Модель» интерфейса)."""
        now = time.time()
        if now - getattr(self, "_cfg_t", 0.0) > 5:
            self._cfg_t = now
            try:
                self._cfg = str(bat_values().get("model") or "")
            except Exception:
                self._cfg = ""
        return getattr(self, "_cfg", "")

    def active_path(self):
        """Путь, который движок держит прямо сейчас. После stop/unload —
        пусто, даже если props остались от прошлого запуска."""
        if not self.reachable:
            return ""
        path = str((self.props or {}).get("model_path") or "")
        if not path or path.lower() == "none" or path.lower().endswith(".exe"):
            return ""
        return path

    def remember(self):
        """Сохранить путь и имя модели, чтобы шапка не пустела во время загрузки."""
        name, path = self.display_name(), self.props.get("model_path") or ""
        if not name or (self.known.get("name") == name and self.known.get("path") == path):
            return
        self.known = {"name": name, "path": path}
        state_write(self.conf["state_file"], {"model": self.known})

    def _push(self, arr, val):
        return (arr + [val])[-HIST:]

    def _accept_pos(self):
        """Приёмка по позиции драфта: llama.cpp отдаёт accepted по позициям, делим на позицию 0."""
        for name, ser in self.m.series.items():
            if "accepted_tokens_per_pos" not in name:
                continue
            vals = []
            for labels, val in sorted(ser, key=lambda x: x[0]):
                m = re.search(r'(?:position|pos)="(\d+)"', labels)
                vals.append((int(m.group(1)) if m else len(vals), val))
            if not vals:
                continue
            top = max(v for _, v in vals) or 1.0
            out = [0.0] * (max(i for i, _ in vals) + 1)
            for i, v in vals:
                out[i] = v / top
            return out
        return None

    def _slots(self):
        with self.m.lock:
            raw = list(self.m.slots)
            sums = dict(self.m.sums)
        inflight = self.r.snapshot()[7]
        runs = {x["id"]: x for x in inflight}
        total = int(self.props.get("total_slots", len(raw) or 1) or 1)
        out = []
        for s in raw:
            params = (s.get("params") or {})
            cache = s.get("n_prompt_tokens_cache")
            if cache is None:
                cache = max(0, (s.get("n_prompt_tokens") or 0) - (s.get("n_prompt_tokens_processed") or 0))
            gen = s.get("n_prompt_tokens", 0) or 0
            run = s.get("is_processing")
            cur = None
            for rid, info in runs.items():
                if info.get("slot") in (s.get("id"), None):
                    cur = info
                    break
            written = (cur or {}).get("chunks") or 0
            # у llama.cpp n_prompt_tokens = размер контекста слота; сам промпт - это
            # прочитанные заново + взятые из кэша токены текущего задания
            prompt_now = (s.get("n_prompt_tokens_processed") or 0) + (cache or 0)
            prompt_total = gen if gen else written
            row = {"id": s.get("id", len(out)), "is_processing": bool(run),
                   "state": "prefill" if (run and self.m.d_pref > 0 and self.m.d_dec <= 0) else "decode",
                   "api": (cur or {}).get("api"), "path": (cur or {}).get("path"),
                   "started": (cur or {}).get("t0"), "tok_s": self.live_dec if run else None,
                   "generated": written, "max_tokens": params.get("n_predict") or params.get("max_tokens"),
                   "n_ctx": s.get("n_ctx") or self.props.get("n_ctx"),
                   "ctx_used": prompt_total, "prompt_tokens": (prompt_now if run else None) or (gen if not run else None),
                   "reused": cache, "n_prompt_tokens_processed": s.get("n_prompt_tokens_processed"),
                   "draft_len": (self.m.drafts / self.m.steps) if self.m.steps else None,
                   "drafts_offered": self.m.drafts, "drafts_accepted": self.m.accepted,
                   "accept_pos": self._accept_pos(), "accept_hist": self.slot_hist[len(out) % len(self.slot_hist)]}
            out.append(row)
        while len(out) < total:
            out.append({"id": len(out), "is_processing": False, "state": "decode", "n_ctx": self.props.get("n_ctx")})
        return out

    def build(self):
        self.refresh_meta()
        now = time.time()
        m = self.m
        with m.lock:
            sums = dict(m.sums)
        total = int(self.props.get("total_slots", 1) or 1)
        rows, t, best_dec, best_pre, queued, cost, started, inflight = self.r.snapshot()
        # очередь: всё, что пришло через прокси, кроме того, что сейчас в слоте
        qrows = []
        for x in sorted(inflight, key=lambda v: v["t0"])[1:]:
            qrows.append({"api": x.get("api") or "openai", "prompt_tokens": x.get("prompt") or 0,
                          "waited_s": max(0.0, now - x["t0"])})
        plive = self.r.live()
        if plive and plive["dec"] is not None:
            dec = round(plive["dec"], 1)
        elif m.active and num(m.dec_tps):
            dec = round(m.dec_tps, 1)
        else:
            dec = None
        if plive and plive["pre"] is not None and plive["state"] == "reading":
            pre = round(plive["pre"], 1)
        elif m.active and num(m.pref_tps):
            pre = round(m.pref_tps, 1)
        else:
            pre = None
        self.live_dec = dec
        slots = self._slots()
        active = sum(1 for s in slots if s["is_processing"])
        if self.loading:
            state = "loading"
        elif plive:
            state = plive["state"]
        elif not self.reachable and not m.processing:
            state = "offline"          # движок не отвечает: цифры из прошлых /props показывать нельзя
            dec = pre = None
        elif m.d_pref > 0 and m.d_dec <= 0:
            state = "reading"
        elif m.d_dec > 0 or m.processing > 0:
            state = "generating"
        else:
            state = "idle"
        self.dec_hist = self._push(self.dec_hist, dec)
        self.pre_hist = self._push(self.pre_hist, pre)
        if not self.slot_hist or len(self.slot_hist) < total:
            self.slot_hist = [[None] * HIST for _ in range(max(1, total))]
        for i in range(len(self.slot_hist)):
            self.slot_hist[i] = self._push(self.slot_hist[i], dec)

        eng = {"model": self.display_name(), "version": self.props.get("build_info") or "",
               "commit": self.props.get("build_info") or ""}
        sp = self.hw.split or {}
        # эти цифры описывают ЗАГРУЖЕННЫЙ процесс, а не конфиг: без ответа движка
        # показывать их нельзя - и bus(), и whyNot() начнут врать про "decode"
        if self.weights and self.weights.ok and sp and self.reachable:
            eng["gpu_weight_bytes"] = sp["vram"]
            eng["host_weight_bytes"] = max(0.0, sp["ram"] - sp["emb"])   # что не влезло в VRAM
            eng["host_embedding_bytes"] = sp["emb"]                      # эмбеддинги llama.cpp держит в RAM
            total_experts = self.weights.moe_layers * (self.weights.expert_count or 1)
            per = self.weights.expert / total_experts if total_experts else 0
            eng["expert_total"] = total_experts or None
            eng["expert_slots"] = int(sp["expert_vram"] / per) if per else None

        conv = {"parked": 0, "bytes": 0, "evictions": 0, "refused": 0}
        totals = {"requests": t["requests"], "prompt": t["prompt"], "reused": t["reused"], "written": t["written"],
                  "prompt_ms": t["prompt_ms"], "decode_ms": t["decode_ms"], "since": self.server_start}
        totals.update(cost)
        # у llama.cpp нет /load и /unload (есть только /models/load роутера), поэтому
        # models = []: страница не рисует кнопки Unload/Load, которых сервер не выполняет
        models = []
        return {
            "live": {"state": state, "tok_s": dec, "prefill_tok_s_mean": pre,
                     "phase": "answering" if state == "generating" else "thinking" if state == "reading" else None,
                     "queued": max(m.queue, len(qrows)), "queue": qrows,
                     "slots": {"total": total, "active": active or m.processing or (1 if plive else 0)},
                     "generated": (plive or {}).get("generated", 0),
                     "elapsed_s": (plive or {}).get("elapsed", 0),
                     "load": {"percent": None, "kind": "weights"} if self.loading else None},
            "engine": eng,
            "history": {"tok_s": self.dec_hist, "prefill_tok_s_mean": self.pre_hist,
                        "slot_tok_s": self.slot_hist, "gpus": self.hw.hist},
            "requests": rows,
            "best": {"decode": best_dec or None, "prefill": best_pre or None},
            "slots": slots,
            "conversation": conv,
            "totals": totals,
            "experts_map": None,
            "hardware": {"gpus": self.hw.gpus, "cpu": self.hw.cpu, "ram_used": self.hw.ram_used,
                         "ram_total": self.hw.ram_total, "ram_parts": self.hw.ram_parts,
                         "disk_hist": self.hw.disk_hist, "disk_read_mb": self.hw.disk_read_mb},
            "hardware_static": self.hw.static,
            "models": models,
            "startup": {"state": "ready", "checked": 1, "total": 1, "failed": []},
            "server": {"upstream": "%s:%s" % tuple(upstream()[:2]),
                       "metrics": bool(sums), "note": "Slate / llama.cpp"},
            "provider": provider_state(),
        }


class Broadcaster:
    """Один снимок в секунду расходуется на всех клиентов SSE."""

    def __init__(self):
        self.lock = threading.Lock()
        self.clients = []

    def add(self, client):
        with self.lock:
            if len(self.clients) >= 8:                 # не больше восьми клиентов
                return False
            self.clients.append(client)
        return True

    def remove(self, client):
        with self.lock:
            if client in self.clients:
                self.clients.remove(client)

    def emit(self, payload):
        with self.lock:
            targets = list(self.clients)
        for c in targets:
            try:
                c.send(payload)
            except Exception:
                self.remove(c)




# --------------------------------------------------------------------- proxy

PROXY_PREFIX = ("/v1/", "/completion", "/completions", "/infill", "/tokenize", "/detokenize", "/embeddings",
                "/health", "/props", "/slots", "/metrics", "/load", "/unload", "/models", "/admin", "/api/anthropic")
UI_REWRITE = {"/v1/load": "/load", "/v1/unload": "/unload"}
TYPES = {".html": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8", ".js": "text/javascript; charset=utf-8",
         ".svg": "image/svg+xml", ".png": "image/png", ".woff2": "font/woff2", ".json": "application/json",
         ".txt": "text/plain; charset=utf-8"}


class Sse:
    """Обёртка над соединением: один клиент SSE, блокировка на запись."""

    def __init__(self, handler):
        self.h = handler
        self.lock = threading.Lock()

    def send(self, payload):
        with self.lock:
            self.h.wfile.write(payload)
            self.h.wfile.flush()


def merge_stream_options(raw):
    """llama.cpp отдаёт usage/timings в stream только по просьбе; просим сами, чтобы
    журнал запросов был точным. Если клиент уже задал stream_options - не трогаем."""
    try:
        body = json.loads(raw.decode("utf-8"))
    except Exception:
        return raw, False
    if not isinstance(body, dict) or not body.get("stream"):
        return raw, False
    so = body.get("stream_options") or {}
    if isinstance(so, dict) and (so.get("include_usage") or so.get("include_timings")):
        return raw, True
    if isinstance(so, dict):
        so = dict(so)
    else:
        so = {}
    so.setdefault("include_usage", True)
    so.setdefault("include_timings", True)
    body["stream_options"] = so
    return json.dumps(body).encode("utf-8"), True


def sse_scan(buf):
    """По строке (или куску) SSE: usage, timings, finish_reason, число токенов-дельт и тексты."""
    out = {"usage": None, "timings": None, "finish": None, "tokens": 0,
           "content": "", "reasoning": "", "calls": []}
    for line in buf.split(b"\n"):
        if not line.startswith(b"data:"):
            continue
        payload = line[5:].strip()
        if not payload or payload == b"[DONE]":
            continue
        try:
            obj = json.loads(payload)
        except Exception:
            continue
        if obj.get("usage"):
            out["usage"] = obj["usage"]
        for key in ("timings", "timing"):
            if obj.get(key):
                out["timings"] = obj[key]
        if obj.get("error"):
            out["finish"] = "error"
            out["error"] = obj["error"]
        for ch in obj.get("choices") or []:
            if ch.get("finish_reason"):
                out["finish"] = ch["finish_reason"]
            delta = ch.get("delta") or ch.get("message") or {}
            if isinstance(delta.get("content"), str):
                out["content"] += delta["content"]
            if isinstance(delta.get("reasoning_content"), str):
                out["reasoning"] += delta["reasoning_content"]
            for c in delta.get("tool_calls") or []:
                out["calls"].append(c)
            if delta.get("content") or delta.get("reasoning_content") or delta.get("tool_calls"):
                out["tokens"] += 1
    return out


def estimate_prompt(body):
    """Приблизительная оценка prompt-токенов до ответа сервера (4 символа на токен)."""
    if not body:
        return 0
    chars = 0
    try:
        obj = json.loads(body.decode("utf-8"))
    except Exception:
        return len(body) // 4
    msgs = obj.get("messages") or obj.get("prompt")
    if isinstance(msgs, str):
        chars = len(msgs)
    elif isinstance(msgs, list):
        for m in msgs:
            c = m.get("content") if isinstance(m, dict) else m
            if isinstance(c, str):
                chars += len(c)
            elif isinstance(c, list):
                chars += sum(len(p.get("text", "")) for p in c if isinstance(p, dict))
            chars += len(json.dumps(m.get("tool_calls") or "")) if isinstance(m, dict) else 0
    chars += len(obj.get("tools") or "") * 40
    return chars // 4


class Dechunk:
    """Разбор chunked-фрейминга: feed(сырые байты) -> байты тела, done -> последний чанк.

    Клиенту мы отдаём сырые байты как есть (фрейминг сохраняется), а для статистики
    тело нужно видеть целиком - отсюда отдельный мини-парсер.
    """

    def __init__(self):
        self.buf = b""
        self.need = 0
        self.state = "size"
        self.done = False

    def feed(self, data):
        out = bytearray()
        self.buf += data
        while not self.done:
            if self.state == "size":
                i = self.buf.find(b"\r\n")
                if i < 0:
                    break
                line, self.buf = self.buf[:i], self.buf[i + 2:]
                try:
                    n = int(line.split(b";")[0], 16)
                except ValueError:
                    self.done = True
                    break
                if n == 0:
                    self.state = "trail"
                    continue
                self.need, self.state = n, "data"
            elif self.state == "data":
                take = min(self.need, len(self.buf))
                out += self.buf[:take]
                self.buf = self.buf[take:]
                self.need -= take
                if self.need:
                    break
                self.state = "crlf"
            elif self.state == "crlf":
                if len(self.buf) < 2:
                    break
                self.buf = self.buf[2:]
                self.state = "size"
            else:                                        # трейлеры до пустой строки
                i = self.buf.find(b"\r\n")
                if i < 0:
                    break
                if i == 0:
                    self.buf = self.buf[2:]
                    self.done = True
                else:
                    self.buf = self.buf[i + 2:]
        return bytes(out)


class LineScanner:
    """Целые строки из потока, пришедшего кусками произвольной длины."""

    def __init__(self):
        self.pending = b""

    def feed(self, data):
        data = self.pending + data
        i = data.rfind(b"\n")
        if i < 0:
            self.pending = data[-65536:]
            return []
        self.pending = data[i + 1:]
        return [ln for ln in data[:i].split(b"\n") if ln.startswith(b"data:")]


def req_meta(body):
    """Из тела запроса: model, stream, response_format - то, что показывает transcript."""
    try:
        obj = json.loads(body.decode("utf-8")) if body else {}
    except Exception:
        return None, False, None
    fmt = obj.get("response_format")
    if isinstance(fmt, dict):
        fmt = fmt.get("type")
    return obj.get("model"), bool(obj.get("stream")), fmt


class Proxy:
    """Прямая передача запроса в llama-server и ответа клиенту, с разбором статистики."""

    def __init__(self, conf, reqs, trans=None):
        self.conf, self.r, self.t = conf, reqs, trans or Transcripts()

    def _llama_only_block(self, handler, path):
        handler._json({"error": {"message": "Провайдер Strata не поддерживает %s: это ручка llama.cpp" % path}}, 501)

    def handle(self, handler, path, body):
        up_path = UI_REWRITE.get(path, path)
        if llama_only_blocked(up_path):
            return self._llama_only_block(handler, up_path)
        tracked = handler.command in ("POST", "PUT") and (
            up_path.startswith("/v1/") or up_path in ("/completion", "/completions", "/v1/messages"))
        api = "anthropic" if up_path.startswith("/v1/messages") else ("openai" if up_path.startswith("/v1/") else "native")
        rid = None
        if tracked:
            model = stream = fmt = None
            if up_path in ("/v1/chat/completions", "/completions", "/v1/completions"):
                body, _ = merge_stream_options(body) if body else (body, False)
                model, stream, fmt = req_meta(body)
            rid = self.r.begin(up_path, api, 0, estimate_prompt(body))
            if self.conf.get("transcripts", True):
                self.t.begin(rid, up_path, api, body, model, stream, fmt)
        host, port = upstream()[:2]
        try:
            sock = socket.create_connection((host, port), timeout=1800)
            sock.sendall(self.build_request(handler, up_path, body))
            status, headers, rest = self.read_head(sock)
        except Exception as exc:
            if rid:
                self.r.finish(rid, error=str(exc))
                self.t.finish(rid, error=str(exc))
                rid = None
            return self.bad_gateway(handler, exc, host, port)
        # фрейминг сохраняем: chunked уходит клиенту сырьём, поэтому первые токены
        # долетают сразу, а не когда наберётся буфер
        handler.send_response_only(status)
        cl = chunked = None
        for name, val in headers:
            low = name.lower()
            if low in ("connection", "proxy-connection"):
                continue
            if low == "content-length":
                cl = int(val)
            if low == "transfer-encoding" and "chunked" in val.lower():
                chunked = True
            handler.send_header(name, val)
        handler.send_header("Connection", "close")
        handler.end_headers()
        handler.wfile.flush()
        handler.close_connection = True
        try:
            if chunked:
                self.pump_chunked(handler, sock, rest, rid, status)
            elif cl is not None:
                self.pump_length(handler, sock, rest, cl, rid, status)
            else:
                self.pump_eof(handler, sock, rest, rid, status)
        except (BrokenPipeError, ConnectionResetError):
            if rid and rid in self.r.running:
                self.r.finish(rid, finish="disconnect")
                self.t.finish(rid, error="клиент отключился")
        except Exception as exc:
            if rid and rid in self.r.running:
                self.r.finish(rid, error=str(exc))
                self.t.finish(rid, error=str(exc))
            raise
        finally:
            try:
                sock.close()
            except Exception:
                pass
            if rid and rid in self.r.running:
                self.r.finish(rid, error="поток оборвался")
                self.t.finish(rid, error="поток оборвался")

    def build_request(self, handler, up_path, body):
        """llama.cpp (cpp-httplib) требует Host: без него отвечает 400 с пустым телом."""
        lines = ["%s %s HTTP/1.1" % (handler.command, up_path)]
        host = handler.headers.get("Host") or "%s:%s" % tuple(upstream()[:2])
        lines.append("Host: " + host)
        sent_auth = False
        for k, v in handler.headers.items():
            if k.lower() in ("host", "connection", "accept-encoding", "content-length", "proxy-connection"):
                continue
            if k.lower() == "authorization":
                sent_auth = True
            lines.append("%s: %s" % (k, v))
        # клиент может прийти без ключа (старые скрипты, браузер Slate) - тогда
        # подставляем свой из файла; присланный клиентом ключ не перетираем
        key = upstream()[2]
        if key and not sent_auth:
            lines.append("Authorization: Bearer " + key)
        if body:
            lines.append("Content-Length: %d" % len(body))
        lines.append("Connection: close")
        return ("\r\n".join(lines) + "\r\n\r\n").encode("latin-1", "replace") + (body or b"")

    @staticmethod
    def read_head(sock):
        buf = b""
        while b"\r\n\r\n" not in buf:
            chunk = sock.recv(65536)
            if not chunk:
                raise RuntimeError("llama-server закрыл соединение без ответа")
            buf += chunk
        blob, rest = buf.split(b"\r\n\r\n", 1)
        head = blob.split(b"\r\n")
        status = int(head[0].split(b" ")[1])
        headers = []
        for ln in head[1:]:
            k, _, v = ln.partition(b":")
            headers.append((k.decode("latin-1", "replace").strip(), v.decode("latin-1", "replace").strip()))
        return status, headers, rest

    @staticmethod
    def bad_gateway(handler, exc, host, port):
        msg = json.dumps({"error": {"message": "llama-server недоступен (%s): %s:%s" %
                                    (exc.__class__.__name__, host, port), "type": "proxy_error"}}).encode()
        handler.send_response(502)
        handler.send_header("Content-Type", "application/json")
        handler.send_header("Content-Length", str(len(msg)))
        handler.send_header("Connection", "close")
        handler.end_headers()
        handler.wfile.write(msg)
        handler.close_connection = True

    def harvest(self, body, rid, acc):
        """Разбор куска тела (уже без chunked-фрейминга): статика запроса + transcript."""
        for line in acc["scan"].feed(body):
            ev = sse_scan(line)
            if ev["usage"] is not None:
                acc["usage"] = ev["usage"]
            if ev["timings"] is not None:
                acc["timings"] = ev["timings"]
            if ev["finish"] is not None:
                acc["finish"] = ev["finish"]
            if ev.get("error"):
                acc["error"] = ev["error"]
            if rid and ev["tokens"]:
                self.r.touch(rid, ev["tokens"])
            if rid and (ev["content"] or ev["reasoning"] or ev["calls"]):
                self.t.note(rid, ev["content"], ev["reasoning"], ev["calls"])

    def pump_chunked(self, handler, sock, rest, rid, status=None):
        dec, acc = Dechunk(), self._acc(rid)
        raw = bytearray()
        data = rest
        try:
            while True:
                if data:
                    handler.wfile.write(data)
                    handler.wfile.flush()
                    body = dec.feed(data)
                    if body:
                        if len(raw) < 4_000_000:
                            raw += body
                        self.harvest(body, rid, acc)
                if dec.done:
                    break
                data = sock.recv(65536)
                if not data:
                    break
        finally:
            # chunked-JSON (router без стрима): usage/timings лежат в теле, не в SSE
            if rid and acc["usage"] is None and raw and b"data:" not in bytes(raw[:2048]):
                self.finish_body(rid, bytes(raw), status)
            else:
                self.end(rid, acc, status)

    def end(self, rid, acc, status=None):
        """Записать завершение запроса и в журнал, и в transcript."""
        if not rid:
            return
        self.r.finish(rid, acc["usage"], acc["timings"], acc["finish"], acc.get("error"))
        self.t.finish(rid, acc["usage"], acc["timings"], error=acc.get("error"), status=status)

    def pump_length(self, handler, sock, rest, cl, rid, status=None):
        got, body = len(rest), bytearray(rest)
        handler.wfile.write(rest)
        try:
            while got < cl:
                data = sock.recv(min(65536, cl - got))
                if not data:
                    break
                handler.wfile.write(data)
                handler.wfile.flush()
                got += len(data)
                if rid and len(body) < 4_000_000:
                    body += data
        finally:
            handler.wfile.flush()
            if rid:
                self.finish_body(rid, bytes(body), status)

    def pump_eof(self, handler, sock, rest, rid, status=None):
        body = bytearray(rest)
        handler.wfile.write(rest)
        try:
            while True:
                data = sock.recv(65536)
                if not data:
                    break
                handler.wfile.write(data)
                handler.wfile.flush()
                if rid and len(body) < 4_000_000:
                    body += data
        finally:
            handler.wfile.flush()
            if rid:
                self.finish_body(rid, bytes(body), status)

    def finish_body(self, rid, body, status=None):
        """Не-стримовый ответ: usage/timings/finish из JSON (или из SSE-строк) + transcript."""
        acc = self._acc(rid)
        if b"data:" in body[:2048]:
            self.harvest(body, rid, acc)
            if rid:
                self.close(rid, acc, status)
            return
        try:
            obj = json.loads(body.decode("utf-8", "replace"))
        except Exception:
            obj = {}
        choice = (obj.get("choices") or [{}])[0]
        msg = choice.get("message") or choice.get("delta") or {}
        usage = obj.get("usage")
        timings = obj.get("timings") or obj.get("timing_stats")
        finish = choice.get("finish_reason")
        err = obj.get("error")
        if err:
            finish = "error"
        if rid:
            self.t.note(rid, msg.get("content"), msg.get("reasoning_content"), msg.get("tool_calls"))
            self.t.finish(rid, usage, timings, error=err, status=status,
                          response=body.decode("utf-8", "replace"))
            self.r.finish(rid, usage, timings, finish, err)

    def _acc(self, rid):
        return {"scan": LineScanner(), "usage": None, "timings": None, "finish": None,
                "seen": 0, "error": None, "rid": rid}


def sse_format(obj):
    return ("data: " + json.dumps(obj, separators=(",", ":"), default=float) + "\n\n").encode("utf-8")


# ------------------------------------------------------- settings/catalog helpers

def machine_info():
    hw = APP.get("hw")
    vram, gpu_name, ram = 0, "", 0
    if hw is not None:
        ram = int(hw.ram_total or 0)
        if hw.gpus:
            vram = float(hw.gpus[0].get("mem_total") or 0)
        static = hw.static or {}
        if static.get("gpus"):
            gpu_name = static["gpus"][0].get("name") or ""
    gpu_count = 0
    if hw is not None:
        gpu_count = len((hw.static or {}).get("gpus") or []) or len(hw.gpus or [])
    return {"vram_bytes": vram, "ram_bytes": ram, "gpu_name": gpu_name, "gpu_count": gpu_count,
            "cpu_name": (hw.static.get("cpu_name") if hw else "") or "",
            "models_dir": APP["conf"]["models_dir"],
            "disk": catalog.disk_free(APP["conf"]["models_dir"])}


def hardware_profile():
    """Полный профиль машины для мастера установки: CPU/RAM/GPU/диск."""
    hw = APP.get("hw")
    gpus = []
    if hw is not None:
        sampled = {g.get("index"): g for g in (hw.gpus or [])}
        for meta in (hw.static or {}).get("gpus") or []:
            s = sampled.get(meta.get("index")) or {}
            gpus.append({"name": meta.get("name") or "", "vram_bytes": float(s.get("mem_total") or 0)})
        if not gpus and sampled:
            gpus = [{"name": "", "vram_bytes": float(g.get("mem_total") or 0)} for g in sampled.values()]
    logical = physical = 0
    ram_total = ram_avail = 0
    try:
        import psutil
        logical = psutil.cpu_count(logical=True) or 0
        physical = psutil.cpu_count(logical=False) or 0
        vm = psutil.virtual_memory()
        ram_total, ram_avail = float(vm.total), float(vm.available)
    except Exception:
        pass
    if hw is not None and hw.ram_total:
        ram_total = float(hw.ram_total)
    free_max = 0.0
    if hw is not None:
        for g in (hw.gpus or []):
            if g.get("mem_total") and g.get("mem_used") is not None:
                free_max = max(free_max, float(g["mem_total"]) - float(g["mem_used"]))
    import slate_setup
    running = slate_setup.engine_running()
    return {"cpu_name": (hw.static.get("cpu_name") if hw else "") or "",
            "cpu_logical": logical, "cpu_physical": physical,
            "vram_free_max": free_max, "engine_running": running,
            "ram_bytes": ram_total, "ram_available": ram_avail or max(0.0, ram_total - float(hw.ram_used or 0)) if hw else ram_avail,
            "gpus": gpus, "gpu_count": len(gpus),
            "vram_max": max([g["vram_bytes"] for g in gpus], default=0),
            "vram_total": sum(g["vram_bytes"] for g in gpus),
            "driver": (hw.static.get("driver") if hw else "") or "",
            "cuda": (hw.static.get("cuda") if hw else "") or "",
            "disk": catalog.disk_free(APP["conf"]["models_dir"]),
            "models_dir": APP["conf"]["models_dir"]}


def _series_total_size(path):
    """Суммарный размер серии GGUF рядом с path (все шарды)."""
    d, base = os.path.dirname(path), catalog.series_of(os.path.basename(path))
    total = 0
    try:
        for name in os.listdir(d):
            if catalog.series_of(name).lower() == base.lower() and name.lower().endswith(".gguf"):
                total += os.path.getsize(os.path.join(d, name))
    except OSError:
        pass
    return total or (os.path.getsize(path) if os.path.exists(path) else 0)


def model_meta_local(path):
    """Метаданные локальной модели для recommend(): заголовок GGUF + размеры серии."""
    w = Weights(path)
    meta = {"size": _series_total_size(path), "expert_bytes": 0, "dense_bytes": 0, "emb_bytes": 0,
            "n_layer": 0, "moe_layers": 0, "kv_per_token_q8": 0, "ctx_max": 0,
            "is_moe": False, "arch": "", "name": os.path.basename(path), "quant": catalog.quant_of(path),
            "has_mtp": False, "reasoning_template": False}
    if w.ok:
        meta.update({"has_mtp": bool(getattr(w, "has_mtp", False)),
                     "reasoning_template": bool(getattr(w, "reasoning_template", False))})
        meta.update({"expert_bytes": w.expert, "dense_bytes": w.dense, "emb_bytes": w.emb,
                     "n_layer": w.n_layer, "moe_layers": w.moe_layers,
                     "kv_per_token_q8": w.kv_bytes(1), "is_moe": bool(w.expert_count),
                     "arch": w.arch if w.arch not in ("quantize", "") else "",
                     "name": w.name or meta["name"]})
    return meta


def model_meta_remote(repo, series="", quant=""):
    d = catalog.detail(repo)
    groups = d.get("groups") or []
    g = next((x for x in groups if series and x["series"] == series), None)
    if g is None and quant:
        g = next((x for x in groups if (x.get("quant") or "").lower() == quant.lower()
                  and not re.search(r"-mtp(\.|_)|eagle", x["series"], re.I)), None)
    if g is None:
        g = max(groups, key=lambda x: x["total_size"]) if groups else None
    hay = (" ".join(d.get("tags") or []) + " " + (d.get("arch") or "")).lower()
    is_moe = "moe" in hay or "mixtral" in hay or "gpt-oss" in hay
    meta = {"size": (g or {}).get("total_size") or d.get("gguf_total") or 0,
            "expert_bytes": 0, "dense_bytes": 0, "emb_bytes": 0, "n_layer": 0, "moe_layers": 0,
            "kv_per_token_q8": 0, "ctx_max": d.get("context_length") or 0,
            "is_moe": is_moe, "arch": d.get("arch") or "", "name": repo,
            "quant": (g or {}).get("quant") or "", "series": (g or {}).get("series") or "",
            # Удалённая модель: тензоры GGUF не качаем - консервативно без MTP,
            # reasoning - только по тегу репозитория.
            "has_mtp": False, "reasoning_template": bool("reason" in hay)}
    return meta, d


def local_model_for_remote(repo, meta, d, models_dir):
    """Путь к локальному GGUF выбранной серии, если она уже скачана ('' если нет).

    Серия считается скачанной только когда все её файлы лежат в каталоге
    репозитория models/<dir> (недокачанная серия - не модель). Возвращает путь
    первого файла серии (шард 00001): мастер настраивает --model на него,
    остальные шарды движок найдёт сам по имени.
    """
    if not repo or not models_dir:
        return ""
    series = str(meta.get("series") or "")
    files = []
    for g in d.get("groups") or []:
        if series and g.get("series") == series:
            files = g.get("files") or []
            break
    if not files:
        return ""
    dest = catalog._dest_dir(models_dir, repo)
    paths = [os.path.join(dest, str(f.get("name") or "")) for f in files]
    if any(not p or not os.path.isfile(p) for p in paths):
        return ""
    return paths[0]


# Точная строка проблемы Strata-артефакта: apply/recommend принимают её как
# «принято с предупреждением» - фильтр движка Strata в мастере делает пак
# выбираемым, а запуск идёт через провайдер Strata (страница Models).
STRATA_MODEL_PROBLEM = "Модель запускается движком Strata, llama.cpp её не открывает"


def model_path_problem(path):
    """Почему файл нельзя запустить в llama.cpp ('' — можно)."""
    path = str(path or "")
    if not path or not os.path.isfile(path):
        return "файл модели не найден"
    name = os.path.basename(path)
    # .strata - не компаньон: AUX_RE ловит расширение, но падает он ниже по движку,
    # иначе пользователь получает неверное «это компаньон» вместо «это движок Strata».
    if catalog.is_aux(name) and not name.lower().endswith(".strata"):
        return "это компаньон Strata (PLE/mmproj/токенизатор), llama.cpp его не открывает"
    arch = ""
    has_ple_embd = None
    try:
        w = Weights(path)
        arch = w.arch or ""
        has_ple_embd = getattr(w, "has_per_layer_token_embd", None)
    except Exception:
        pass
    if catalog.engine_of(name, arch, has_per_layer_token_embd=has_ple_embd) != "llama.cpp":
        return STRATA_MODEL_PROBLEM
    return ""



def engine_for_model(path="", arch="", has_per_layer_token_embd=None):
    """Engine that can run a model path/artifact: 'llama.cpp', 'strata' or 'unknown'."""
    return catalog.engine_of(name=os.path.basename(str(path or "")), arch=arch, path=str(path or ""),
                             has_per_layer_token_embd=has_per_layer_token_embd)


# ------------------------------------- совместимость модели с движком (кванты)

# Таблица «квант -> движок» живёт в реестре (slate_engines: ggml_types и quants):
# здесь только отображение ggml-типа на имя кванта и решение, что предложить.
# Тип 142 (PQ2_0) — приватный тип форка PrismML: upstream отвергает файл в
# gguf_init_from_reader («tensor ... has invalid ggml type 142»), ещё до весов.
STD_GGML_TYPE_NAMES = {41: "Q1_0", 42: "Q2_0", 43: "Q3_0"}
_PRISM_PROBE = {}                     # (каталог сборки, имена типов) -> (время, True/False/None)


def engine_type_names(engines=None):
    """ggml-тип -> имя кванта: типы и кванты движка в реестре идут парами."""
    out = dict(STD_GGML_TYPE_NAMES)
    for eng in (engines if engines is not None else engine_registry.ENGINES):
        types = [int(t) for t in (eng.get("ggml_types") or ())]
        quants = [str(q) for q in (eng.get("quants") or ())]
        if len(types) == len(quants):
            out.update(dict(zip(types, quants)))
    return out


GGML_TYPE_NAMES = engine_type_names()


def engine_type_claims(engines=None):
    """ggml-тип -> id движка, который его читает (первый по порядку реестра)."""
    out = {}
    for eng in (engines if engines is not None else engine_registry.ENGINES):
        for t in eng.get("ggml_types") or ():
            out.setdefault(int(t), eng["id"])
    return out


def prism_only_types():
    """Типы, которые читает только рабочий слот (форк PrismML), а не общий ggml."""
    serve = engine_registry.serve_engine() or {}
    names = engine_type_names()
    return {int(t): names[int(t)] for t in (serve.get("ggml_types") or ())
            if int(t) in names}


PRISM_ONLY_TYPES = prism_only_types()  # 142: PQ2_0, 143: PTQ1_0, 145: PQ2_0M


def _file_has_bytes(path, marker, chunk=4 << 20):
    """Есть ли байтовая метка в файле (читаем кусками, не тянем DLL в память целиком)."""
    keep = len(marker)
    try:
        with open(path, "rb") as fh:
            tail = b""
            while True:
                part = fh.read(chunk)
                if not part:
                    return False
                if marker in tail + part:
                    return True
                tail = part[-keep:]
    except OSError:
        return False


def _engine_bin_dir(bin_dir=""):
    """Каталог сборки рабочего слота: явный, из конфига запуска или HOME/bin."""
    if bin_dir:
        return bin_dir
    candidates = []
    try:
        candidates.append(os.path.dirname(slate_platform.llama_server_path(HOME)))
    except Exception:
        pass
    exe = str((APP.get("conf") or {}).get("engine_exe") or "")
    if exe:
        candidates.append(os.path.dirname(exe))
    candidates.append(os.path.join(HOME, "bin"))
    for cand in candidates:
        if any(os.path.isfile(os.path.join(cand, n)) for n in
               ("llama.dll", "libllama.dylib", "libllama.so")):
            return cand
    return candidates[0]


def _build_reads_literals(bin_dir, literals):
    """Есть ли имена квантов в библиотеках сборки: True/False/None (нет библиотек).

    ggml_type_name отдаёт литерал ("PQ2_0") из llm/ggml-библиотеки, поэтому имя
    есть ровно в той сборке, которая тип знает (в upstream b13146 его нет, в
    форке PrismML — есть). None — библиотек не нашли, тогда мы не блокируем
    запуск: честно сказать нечего.
    """
    key = (os.path.normcase(os.path.abspath(bin_dir)), tuple(literals))
    hit = _PRISM_PROBE.get(key)
    if hit and time.time() - hit[0] < 10:
        return hit[1]
    libs = [os.path.join(bin_dir, n) for n in
            ("llama.dll", "ggml.dll", "ggml-base.dll", "libllama.dylib", "libllama.so",
             "libggml-base.dylib", "libggml-base.so", "libggml.so")]
    libs = [p for p in libs if os.path.isfile(p)]
    if not libs:
        value = None
    else:
        value = True
        for lit in literals:
            if not any(_file_has_bytes(p, str(lit).encode("utf-8")) for p in libs):
                value = False
                break
    _PRISM_PROBE[key] = (time.time(), value)
    return value


def serve_build_reads(types, bin_dir=""):
    """Читает ли сборка рабочего слота эти ggml-типы: True/False/None (не проверить)."""
    names = [GGML_TYPE_NAMES.get(int(t), "") for t in (types or ())]
    names = [n for n in names if n]
    if not names:
        return None
    return _build_reads_literals(_engine_bin_dir(bin_dir), names)


def llama_engine_supports_prism_types(bin_dir=""):
    """Умеет ли установленная сборка llama.cpp типы PrismML (PQ2_0, ggml type 142)?

    True/False, None — если библиотек не нашли (тогда не блокируем). Проба одним
    свидетелем: имя первого типа рабочего слота из реестра (PQ2_0). Этого
    достаточно — имя типа идёт из одной таблицы ggml_type_name, и сборка,
    которая знает PTQ1_0, знает и PQ2_0.
    """
    names = [PRISM_ONLY_TYPES[t] for t in sorted(PRISM_ONLY_TYPES)] or ["PQ2_0"]
    return _build_reads_literals(_engine_bin_dir(bin_dir), names[:1])


def _sibling_q2_0(path):
    """Соседний файл той же модели в Q2_0 (его upstream-сборка читает)."""
    folder, name = os.path.dirname(path), os.path.basename(path)
    series = catalog.series_of(name)
    try:
        names = sorted(os.listdir(folder))
    except OSError:
        return ""
    for other in names:
        if other == name or not other.lower().endswith(".gguf"):
            continue
        if "Q2_0" not in other or "PQ2_0" in other or "PTQ1_0" in other:
            continue
        if series and catalog.series_of(other) != series:
            continue
        return other
    return ""


def engine_offer(engine_id, types=(), action=""):
    """Что Slate предложит для файла, которому нужен другой движок ({} — нечего).

    Запись движка из реестра + состояние на диске (installed/installable/dir) и
    решение ``action``: «switch» — движок уже установлен, его достаточно
    включить; «download» — сборки нет, её надо поставить. types/quants —
    типы тензоров файла и имена его квантов, message — фраза для UI, href —
    ссылка на «Компоненты» к этому движку.
    """
    eng = engine_registry.get(engine_id)
    if not eng:
        return {}
    try:
        state = components.engine_install_state(eng["id"], HOME)
    except Exception:
        state = {}
    try:
        installable = bool(engine_registry.supported(eng))
        dest = engine_registry.dir_path(eng, HOME)
    except Exception:
        installable, dest = False, ""
    # «установлен» — только нужная сборка: чужой exe в bin/ не считается
    installed = bool(state.get("ok"))
    action = action or ("switch" if installed else "download")
    wanted = sorted({int(t) for t in (types or ()) if str(t).strip().isdigit()})
    names = engine_type_names()
    quants = [names[t] for t in wanted if t in names]
    return {"engine": eng["id"], "title": eng["title"], "desc": eng.get("desc") or "",
            "installed": installed, "installable": installable, "dir": dest,
            "version": str(state.get("version") or ""),
            "pinned": str(state.get("pinned") or ""),
            "matches_pin": state.get("matches_pin"),
            "action": action, "types": wanted, "quants": quants,
            "quant": quants[0] if quants else "", "current": current_engine_id(),
            "href": "setup.html?engine=%s#components-card" % eng["id"],
            "message": proposal_message(action, eng, wanted, names)}


def quant_engine_offer(path="", registry=None):
    """Движок, который прочитает типы тензоров файла ({} — предлагать нечего)."""
    prop = model_engine_proposal(path, registry=registry)
    if not prop:
        return {}
    offer = engine_offer(prop["engine"], prop.get("types") or (), action=prop["action"])
    offer.update(prop)      # решение pre-flight главнее: action/installed/message
    return offer


def offer_from_engine_log(text=""):
    """Fallback: предложение по строке лога llama-server («invalid ggml type 142»)."""
    m = _GGML_BAD_TYPE_RE.search(str(text or ""))
    if not m:
        return {}
    tid = int(m.group(1))
    engine_id = engine_registry.engine_for_ggml_types([tid])
    return engine_offer(engine_id, [tid]) if engine_id else {}


def engine_proposal_for_types(types, registry=None):
    """Движок под типы тензоров и что с ним делать; None — всё совместимо.

    Основной путь предложения при загрузке: типы берутся из заголовка GGUF,
    решение — из таблицы реестра «ggml-тип -> движок» (не из текста ошибки).
    Подходящий движок выбирается по порядку реестра, поэтому при нескольких
    кандидатах ответ детерминирован. action:
      * ``switch`` — движок уже установлен, его достаточно включить;
      * ``download`` — сборки нет, её надо поставить (пин из «Компонентов»).
    Обычные ggml-типы (не закреплённые ни за одним движком) предложения не дают.
    """
    reg = registry if registry is not None else engine_registry
    engines = list(getattr(reg, "ENGINES", ()) or ())
    names = engine_type_names(engines)
    claims = engine_type_claims(engines)
    wanted = {int(t) for t in (types or ()) if str(t).strip().isdigit()} & set(claims)
    if not wanted:
        return None                      # стандартные ggml-типы: предупреждать не о чем
    target_id = str(reg.engine_for_ggml_types(wanted) or "")
    if not target_id:
        return None                      # ни один движок не читает все типы разом
    eng = reg.get(target_id) or {}
    serve = reg.serve_engine() or {}
    # Рабочий движок — из конфигурации сервера; у подменного реестра в тестах
    # конфигурации нет, поэтому там берём его слот.
    current = (current_engine_id() if reg is engine_registry
               else str(serve.get("id") or ""))
    if target_id == current:
        # Конфигурация сервера уже указывает на этот движок: таблица реестра
        # говорит, что тип он читает; проба сборки ловит подмену бинарника.
        if serve_build_reads(wanted) is not False:
            return None                  # сборка слота тип читает (или её не проверить)
        installed, action = False, "download"   # в bin/ другая сборка: нужна пиновая
    else:
        if reg is engine_registry:
            # нужная сборка, а не любой exe в каталоге движка
            installed = bool(components.engine_install_state(target_id, HOME).get("ok"))
        else:
            installed = bool(reg.installed(eng, HOME))
        action = "switch" if installed else "download"
    quants = [names[t] for t in sorted(wanted) if t in names]
    return {
        "engine": target_id,
        "title": str(eng.get("title") or target_id),
        "repo": str(reg.repo(eng) or ""),
        "action": action,
        "installed": bool(installed),
        "types": sorted(wanted),
        "quants": quants,
        "quant": quants[0] if quants else "",
        "current": current,
        "href": "setup.html?engine=%s#components-card" % target_id,
        "message": proposal_message(action, eng, sorted(wanted), names),
    }


def proposal_message(action, engine, types, names=None):
    """Фраза для UI: какой формат у модели, какой движок её читает и что делать."""
    names = names if names is not None else GGML_TYPE_NAMES
    label = ", ".join("%s (ggml type %d)" % (names.get(int(t)) or "?", int(t))
                      for t in (types or ()))
    title = str((engine or {}).get("title") or (engine or {}).get("id") or "")
    if action == "switch":
        return ("Модель написана в формате %s: её читает движок «%s», и он уже установлен — "
                "переключите Slate на него в «Компонентах»." % (label, title))
    return ("Модель написана в формате %s: такие файлы читает только движок «%s». "
            "Нужной пин-сборки у Slate нет — поставьте её в «Компонентах», и модель "
            "запустится." % (label, title))


def model_engine_proposal(path="", registry=None):
    """Предложение по движку для файла модели: заголовок GGUF, без сети и запуска."""
    try:
        types = set(getattr(Weights(path), "dtypes", ()) or ())
    except Exception:
        return None
    return engine_proposal_for_types(types, registry=registry)


def unsupported_quant_problem(path="", proposal=None):
    """Причина отказа ДО запуска движка: тип квантования, которого нет в сборке. '' — можно грузить."""
    proposal = proposal if proposal is not None else model_engine_proposal(path)
    if not proposal:
        return ""
    msg = proposal["message"]
    alt = _sibling_q2_0(path)
    if alt:
        msg += " Рядом уже есть файл, который эта сборка прочитает: %s." % alt
    return msg


_GGML_BAD_TYPE_RE = re.compile(r"invalid ggml type (\d+)", re.I)


def _last_error_line(text):
    """Самая содержательная строка лога llama-server (последняя с ошибкой)."""
    rows = [r.strip() for r in str(text or "").splitlines() if r.strip()]
    for row in reversed(rows):
        if re.search(r"\b[EW]\b|\berror\b|\bfailed\b", row, re.I):
            return re.sub(r"^\s*[\d.]+\s+[IWED]\s+\w+\s*[:\s]", "", row)[:300]
    return rows[-1][:300] if rows else ""


def explain_engine_failure(text=""):
    """Понятная причина по логу llama-server; '' — если причина не опознана.

    Fallback к pre-flight: сюда текст ошибки попадает уже от живого движка
    («tensor ... has invalid ggml type 142»), тип берём из текста, а движок,
    который его читает, — из реестра.
    """
    s = str(text or "")
    m = _GGML_BAD_TYPE_RE.search(s)
    if m:
        tid = int(m.group(1))
        name = GGML_TYPE_NAMES.get(tid) or ("ggml type %d" % tid)
        prop = engine_proposal_for_types({tid})
        if prop:
            tail = (", он уже установлен — переключите Slate на него"
                    if prop.get("action") == "switch"
                    else " — поставьте его в «Компонентах»")
            return ("llama.cpp не поддерживает тип квантования %s (ggml type %d): "
                    "его читает движок «%s»%s." % (name, tid, prop.get("title") or "", tail))
        return ("llama.cpp не поддерживает тип квантования %s (ggml type %d): этой сборке он "
                "незнаком. Возьмите эту же модель в формате, который она читает." % (name, tid))
    low = s.lower()
    if "out of memory" in low or "outofmemory" in low or "cudamalloc failed" in low:
        return ("llama.cpp не смог выделить память под модель (VRAM/RAM): уменьшите число слоёв "
                "на GPU, контекст или возьмите квантование поменьше.")
    if "failed to load model" in low or "error loading model" in low:
        line = _last_error_line(s)
        return ("llama.cpp не смог загрузить модель%s. Частая причина — тип квантования или формат, "
                "которого нет в этой сборке, либо повреждённый файл."
                % (": " + line if line else ""))
    return ""


def read_engine_log(path, tail_bytes=64 << 10, lines=12):
    """Последние строки лога движка (без чтения файла целиком)."""
    try:
        size = os.path.getsize(path)
        with open(path, "rb") as fh:
            if size > tail_bytes:
                fh.seek(size - tail_bytes)
            text = fh.read().decode("utf-8", "replace")
    except OSError:
        return []
    rows = [ANSI.sub("", r).rstrip() for r in text.splitlines() if r.strip()]
    return rows[-max(1, int(lines)):]


def _model_load_problem(path, check_exists=False):
    """Return human-readable reason why path cannot be loaded as a runnable model, else ''."""
    path = str(path or "").strip()
    if not path:
        return "model path is empty"
    name = os.path.basename(path)
    eng = engine_for_model(path)
    if eng == "llama.cpp":
        if check_exists and not os.path.isfile(path):
            return "model file not found: %s" % path
        return ""
    if eng == "strata":
        # local .strata artifact must exist; non-path ids are allowed for stock Strata CLI
        if check_exists and (path.lower().endswith(".strata") or os.path.sep in path or (os.path.altsep and os.path.altsep in path)):
            if not os.path.exists(path):
                return "model file not found: %s" % path
        return ""
    if catalog.is_aux(name):
        return "unsupported auxiliary artifact (mmproj/tokenizer/projector/etc): %s" % name
    return "unsupported model for llama.cpp/Strata: %s" % name


def plan_model_load(path, arch=""):
    """Validate and describe a model-load action (no side effects)."""
    path = os.path.normpath(str(path or "").strip())
    has_ple_embd = None
    if os.path.isfile(path) and path.lower().endswith(".gguf"):
        # Архитектура Strata из имени файла не видна: .gguf со strata-архитектурой
        # по одному имени уходил бы в llama.cpp, а load_model переворачивал бы
        # провайдера. Маршрут - по архитектуре из заголовка GGUF; так же
        # qwen4exp без per_layer_token_embd.weight - dense-экспорт Strata.
        try:
            w = Weights(path)
            if not arch:
                arch = w.arch or ""
            has_ple_embd = getattr(w, "has_per_layer_token_embd", None)
        except Exception:
            arch = arch or ""
    problem = _model_load_problem(path, check_exists=False)
    if problem:
        raise ValueError(problem)
    eng = engine_for_model(path, arch=arch, has_per_layer_token_embd=has_ple_embd)
    warnings = []
    if not os.path.exists(path) and (eng == "llama.cpp" or (eng == "strata" and path.lower().endswith(".strata"))):
        warnings.append("model file not found: %s" % path)
    conf = APP.get("conf") or {}
    llama_port = conf.get("upstream_port") or 8091
    strata_port = int((PROVIDER_CFG or {}).get("strata_port") or 8081)
    plan = {
        "ok": True,
        "engine": eng,
        "path": path,
        "model": path,
        "port": llama_port if eng == "llama.cpp" else strata_port,
        "warnings": warnings,
    }
    if eng == "llama.cpp":
        vals = {}
        try:
            vals = draft_values() or bat_values()
        except Exception:
            vals = {}
        if vals:
            v = dict(vals)
            v["model"] = path
            v.setdefault("alias", os.path.splitext(os.path.basename(path))[0])
            plan["applied_settings"] = {k: v[k] for k in ("model", "ctx_size", "gpu_layers", "threads", "parallel", "alias") if k in v}
    elif eng == "strata":
        plan["applied_settings"] = {"model": path}
    return plan


def _set_provider_cfg(name, patch=None):
    global PROVIDER_CFG, _provider_key_t, _provider_key
    patch = dict(patch or {})
    patch["provider"] = name
    cfg_path = provider.config_path(os.path.dirname(os.path.abspath(__file__)))
    cfg = provider.save(cfg_path, patch)
    PROVIDER_CFG = cfg
    _provider_key_t, _provider_key = 0.0, ""
    return cfg


def _stop_llama_runtime():
    """Stop llama.cpp runtime (router or single) if running."""
    res = {"stopped": False, "mode": None}
    llama_port = (APP.get("conf") or {}).get("upstream_port") or 8091
    # Probe llama port directly (provider may currently point to strata).
    lst = None
    got = fetch("127.0.0.1", llama_port, "/models", 1.5)
    if got and got[0] == 200:
        try:
            j = json.loads(got[1].decode("utf-8", "replace") or "{}")
            data = j.get("data") or j.get("models") or []
            if isinstance(data, list) and any(isinstance(x, dict) and "status" in x for x in data):
                lst = data
        except Exception:
            lst = None
    if lst is not None:
        unloaded = []
        for x in lst:
            if isinstance(x, dict) and _model_status(x) == "loaded" and x.get("id"):
                post_json("127.0.0.1", llama_port, "/models/unload", {"model": x["id"]}, timeout=60)
                unloaded.append(x["id"])
        s = stop_engine()
        res.update({"stopped": True, "mode": "router", "unload": {"unloaded": unloaded}, "stop": s})
        return res
    running = bool(fetch("127.0.0.1", llama_port, "/health", 1.5)) or bool(engine_pids_on(llama_port))
    if running:
        s = stop_engine()
        res.update({"stopped": True, "mode": "single", "stop": s})
    return res


def _stop_strata_runtime():
    """Stop Strata runtime if running. Сторонний сервис на порту Strata не трогаем."""
    prov = provider.Provider(cfg=PROVIDER_CFG)
    st, cli_running, _healthy, foreign = _strata_probe(prov)
    if foreign:
        port = int(PROVIDER_CFG.get("strata_port") or 8081)
        return {"stopped": False, "running": False, "foreign": True,
                "warning": "порт %d занят сторонним процессом - Strata не запущена, не останавливаю" % port}
    if not cli_running:
        return {"stopped": False, "running": False}
    try:
        prov.stop()
    except Exception as exc:
        return {"stopped": False, "running": True, "model": st.get("model") or "",
                "error": str(exc) or exc.__class__.__name__}
    for _ in range(30):
        if not prov.health():
            break
        time.sleep(0.5)
    return {"stopped": True, "running": True, "model": st.get("model") or ""}


def bat_engine_exe():
    """Путь исполняемого файла движка из start-engine.bat ('' — не нашли)."""
    bat = (APP.get("conf") or {}).get("start_bat") or CONF["start_bat"]
    try:
        text, _codec = engine_settings.read_bat_text(bat)
    except Exception:
        return ""
    try:
        return engine_settings.bat_exe(text)
    except Exception:
        return ""


def current_engine_id():
    """Движок из текущей конфигурации сервера — запущен он или нет.

    .strata-модель идёт через провайдер Strata; иначе движок определяется путём
    exe в start-engine.bat/конфиге (это же значение защищает движок от удаления).
    """
    try:
        model = str((bat_values() or {}).get("model") or "")
    except Exception:
        model = ""
    if model and catalog.engine_of(path=model) == "strata":
        return "strata"
    conf = APP.get("conf") or CONF
    exe = str(conf.get("engine_exe") or "") or bat_engine_exe()
    matcher = getattr(engine_registry, "engine_for_exe", None)
    return matcher(exe, HOME) if matcher else ""


def engine_process_pids(engine_id):
    """PID процессов, запущенных из каталога движка ([] — файлы никто не держит)."""
    eng = engine_registry.get(engine_id)
    if not eng:
        return []
    root = os.path.normcase(os.path.abspath(engine_registry.dir_path(eng, HOME)))
    try:
        import psutil
    except Exception:
        return []
    pids = []
    try:
        procs = list(psutil.process_iter(["pid", "exe"]))
    except Exception:
        return []
    for proc in procs:
        try:
            info = proc.info or {}
            exe = os.path.normcase(os.path.abspath(str(info.get("exe") or "")))
        except Exception:
            continue
        if exe.startswith(root + os.sep):
            pid = int(info.get("pid") or 0)
            if pid:
                pids.append(pid)
    return sorted(set(pids))


def switch_engine(engine_id):
    """Переключить рабочий движок: exe из его каталога -> конфиг и start-engine.bat.

    Движок должен быть установлен и совпадать с пином; переключение на запущенный
    из своего каталога движок запрещено («остановите сервер»), чтобы не менять
    конфигурацию у работающего процесса. Все проверки — до записи батника:
    при отказе ничего не меняется. Новый движок применится при следующей
    загрузке модели; выбор сохраняется в start-engine.bat (main читает его exe).
    """
    eng = engine_registry.get(engine_id)
    if not eng:
        return {"ok": False, "error": "неизвестный движок: %s" % (engine_id or "(пусто)")}
    state = components.engine_install_state(eng["id"], HOME)
    if not state.get("installed"):
        return {"ok": False, "engine": eng["id"],
                "error": "движок не установлен: %s" % eng["title"]}
    if state.get("matches_pin") is False:
        return {"ok": False, "code": 409, "engine": eng["id"],
                "error": "сборка %s не соответствует пину %s (в каталоге %s): "
                         "переустановите движок" % (state.get("version") or "?",
                                                    state.get("pinned") or "?",
                                                    state.get("dir") or "")}
    if eng["id"] == current_engine_id():
        return {"ok": True, "already": True, "engine": eng["id"], "title": eng["title"],
                "exe": state.get("exe") or "", "installed": True,
                "message": "движок %s уже выбран для запуска" % eng["title"]}
    running = engine_process_pids(eng["id"])
    if running:
        return {"ok": False, "code": 409, "engine": eng["id"], "pids": running,
                "error": "движок %s сейчас запущен (pid %s): остановите сервер и повторите"
                         % (eng["title"], ", ".join(str(p) for p in running))}
    exe = state.get("exe") or engine_registry.find_exe(eng, HOME)
    conf = APP.get("conf") or CONF
    bat = conf.get("start_bat") or CONF["start_bat"]
    try:
        values = bat_values() or {}
        engine_settings.apply_bat(bat, values, confirm=True, exe=exe)
    except Exception as exc:
        return {"ok": False, "engine": eng["id"],
                "error": "не удалось записать start-engine.bat: %s" % exc}
    conf["engine_exe"] = exe
    warnings = []
    if state.get("matches_pin") is None:
        warnings.append("версию сборки прочитать не удалось: %s"
                        % (state.get("version") or "пусто"))
    return {"ok": True, "engine": eng["id"], "title": eng["title"], "exe": exe,
            "warnings": warnings,
            "message": "выбран движок %s: применится при следующей загрузке модели" % eng["title"]}


# Раздел компонентов стопает движок этим же кодом (без циклического импорта).
components.set_hooks(
    stop_llama=_stop_llama_runtime,
    stop_strata=_stop_strata_runtime,
    has_nvidia=lambda: bool(machine_info().get("gpu_count")),
    active_engine=current_engine_id,
)


def unload_model(confirm=False):
    """Stop the active engine/model cleanly."""
    if not confirm:
        return {"ok": False, "error": "confirm required"}
    llama = _stop_llama_runtime()
    strata = _stop_strata_runtime()
    stopped = bool(llama.get("stopped") or strata.get("stopped"))
    return {"ok": True, "stopped": stopped, "llama": llama, "strata": strata, "status": "stopped" if stopped else "already-stopped"}


def _strata_args_for_model(model_path):
    """Build strata CLI args for loading a specific model (stock CLI).

    Из сохранённых strata_args убираем ВСЕ формы флага модели — `--model v`,
    `--model=v`, `--model-path v`, `--model-path=v` (регистр не важен): старые
    версии писали путь в --model, и CLI отвечал «There is no model called
    '<path>'». Затем ставим один правильный флаг: локальный файл/папка —
    --model-path, tier/имя (Q2_0, Compact...) — --model.
    """
    model_path = str(model_path or "").strip()
    existing = list(PROVIDER_CFG.get("strata_args") or [])
    extras = []
    i = 0
    while i < len(existing):
        text = str(existing[i])
        low = text.strip().lower()
        if low in ("--model", "--model-path"):
            i += 2          # флаг и его значение
            continue
        if low.startswith(("--model=", "--model-path=")):
            i += 1          # склеенная форма --model=value / --model-path=value
            continue
        if text.strip():
            extras.append(text)
        i += 1
    out = []
    if model_path:
        out += [_STRATA_MODEL_FLAG(model_path), model_path]
    out += extras
    return out


def load_model(path, confirm=False):
    """Unified lifecycle: load a model by starting the matching engine.

    Always stops current/previous engine before launching target.
    """
    target = os.path.normpath(str(path or "").strip())
    if not confirm:
        return {"ok": False, "error": "confirm required", "path": target}
    # Идёт установка компонента движка (смена bin/, tools/strata): старт модели
    # подрался бы за exe/порт с job-ом. 409 на уровне API.
    busy = components.engine_job_running()
    if busy:
        return {"ok": False, "code": 409, "busy": True,
                "error": "идёт установка компонента: %s" % (busy.get("component") or "?"),
                "path": target}
    # Панель перезапускается после самообновления: старт модели raced бы выход
    # процесса и порт. 409 на уровне API (ruling Task 10).
    if components.self_update_restarting():
        return {"ok": False, "code": 409, "restarting": True,
                "error": "панель перезапускается: подождите несколько секунд",
                "path": target}
    try:
        plan = plan_model_load(target)
    except ValueError as e:
        return {"ok": False, "error": str(e), "path": target}
    problem = _model_load_problem(target, check_exists=True)
    if problem:
        return {"ok": False, "error": problem, "path": target, "engine": plan.get("engine")}
    # Несовместимое квантование: причина и предложение движка ДО старта движка
    # (иначе 90 с ожидания и «движок не ответил»). Типы тензоров берём из
    # заголовка GGUF, движок — из таблицы реестра, а не из текста ошибки.
    if plan.get("engine") == "llama.cpp":
        proposal = model_engine_proposal(target)
        quant = unsupported_quant_problem(target, proposal)
        if quant:
            res = {"ok": False, "code": 400, "error": quant, "path": target,
                   "engine": "llama.cpp", "status": "failed", "quant_unsupported": True}
            offer = quant_engine_offer(target)
            if offer:
                res["engine_offer"] = offer
            return res
    eng = plan["engine"]
    result = {"ok": False, "engine": eng, "model": target, "path": target,
              "port": plan["port"], "status": "failed", "applied_settings": plan.get("applied_settings") or {}}

    if eng == "llama.cpp":
        strata_stop = _stop_strata_runtime()
        result["stopped_strata"] = strata_stop
        if PROVIDER_CFG.get("provider") != "llama.cpp":
            _set_provider_cfg("llama.cpp")
        if is_router_engine():
            res = load_router_model(target)
            result.update({"ok": bool(res.get("ok")), "status": "loaded" if res.get("ok") else "failed",
                           "mode": res.get("mode") or "router", "id": res.get("id"),
                           "unloaded": res.get("unloaded") or [], "error": res.get("error") or ""})
        else:
            res = switch_model(target)
            result.update({"ok": bool(res.get("ok")), "status": "loaded" if res.get("ok") else "failed",
                           "mode": "single", "unloaded": bool(res.get("unloaded")),
                           "already": bool(res.get("already")),
                           "warnings": res.get("warnings") or plan.get("warnings") or [],
                           "error": res.get("error") or ""})
            if res.get("engine_log_tail"):
                result["engine_log_tail"] = res.get("engine_log_tail")
                if not result["ok"]:
                    offer = offer_from_engine_log(result["engine_log_tail"])
                    if offer:
                        result["engine_offer"] = offer
        if result["ok"]:
            result["status"] = "loaded"
        return result

    if eng == "strata":
        # Проверка владельца порта ДО остановки llama/смены конфига: чужой сервис
        # на порту Strata (CLI: not running, health: up) - чистая ошибка, не трогаем.
        try:
            prov = provider.Provider(cfg=PROVIDER_CFG)
            st, cli_running, _healthy, foreign = _strata_probe(prov)
        except Exception as exc:
            result.update({"ok": False, "status": "failed", "error": str(exc) or exc.__class__.__name__})
            return result
        if foreign:
            result.update({"ok": False, "status": "failed", "foreign": True,
                           "error": "порт %s занят сторонним процессом - Strata не запущена, запуск не выполняю"
                                    % plan["port"]})
            return result
        llama_stop = _stop_llama_runtime()
        result["stopped_llama"] = llama_stop
        try:
            _set_provider_cfg("strata", {"strata_model": target, "strata_args": _strata_args_for_model(target)})
            prov = provider.Provider(cfg=PROVIDER_CFG)
            running = cli_running
            reported = str(st.get("model") or "").strip()
            # Полный путь — только точное совпадение; голый custom-label — по
            # basename/stem файла (вендор показывает имя без пути и расширения).
            same = _strata_same_model(reported, target)
            if running and same:
                result.update({"ok": True, "status": "already-loaded", "already": True, "engine_model": st.get("model") or ""})
                return result
            if running:
                prov.stop()
                for _ in range(30):
                    if not prov.health():
                        break
                    time.sleep(0.5)
            # Первый запуск на машине без движка Strata скачивает его (сотни МБ):
            # стоковых 90 с не хватает, даём 300 с. --yes/stdin=DEVNULL в
            # Provider.start снимают интерактивный вопрос.
            ok = prov.start(model=target, wait_seconds=300)
        except Exception as exc:
            result.update({"ok": False, "status": "failed",
                           "error": str(exc) or exc.__class__.__name__,
                           "engine_log_tail": _strata_engine_log_tail()})
            return result
        st2 = {}
        try:
            st2 = prov.status(timeout=3)
        except Exception:
            pass
        result.update({"ok": bool(ok), "status": "loaded" if ok else "failed",
                       "engine_model": st2.get("model") or target,
                       "error": "" if ok else "Strata failed to start for model"})
        if not ok:
            # Сообщение выше остаётся человеческим; сырой хвост launch.out и
            # свежего engine.log едет отдельным полем для диагностики.
            result["engine_log_tail"] = _strata_engine_log_tail()
        return result

    result["error"] = "unsupported engine: %s" % eng
    return result


def _pid_alive(pid):
    """Процесс ещё существует? (os.kill(pid, 0) — проверка без сигнала).

    Только POSIX: на Windows os.kill(pid, 0) завершает процесс (TerminateProcess),
    там ветка taskkill и эта проверка не нужна.
    """
    if os.name == "nt":
        return True
    try:
        os.kill(int(pid), 0)
    except ProcessLookupError:
        return False
    except OSError:
        return True                 # EPERM: процесс есть, но чужой
    return True


def _terminate_posix(pid, kill=None, alive=None, wait_s=5.0, sleep=time.sleep):
    """POSIX-остановка: SIGTERM, ожидание, затем SIGKILL.

    Возврат: 'gone' (процесса уже нет), 'sigterm' (вышел), 'sigkill'
    (пришлось добивать), '' — сигнал отправить не удалось. kill/alive/sleep
    инъектируются тестами: на Windows-хосте сигнальной группы нет.
    """
    import signal
    kill = kill or os.kill
    alive = alive or _pid_alive
    try:
        kill(int(pid), signal.SIGTERM)
    except ProcessLookupError:
        return "gone"
    except OSError:
        return ""
    deadline = time.monotonic() + max(0.0, float(wait_s))
    while time.monotonic() < deadline:
        if not alive(pid):
            return "sigterm"
        sleep(0.1)
    if not alive(pid):
        return "sigterm"
    try:
        # На POSIX это SIGKILL; на Windows-хосте (тесты) SIGKILL нет — fallback
        # SIGTERM: ветка всё равно вызывается только при platform != nt.
        kill(int(pid), getattr(signal, "SIGKILL", signal.SIGTERM))
    except OSError:
        return "sigterm"            # SIGTERM уже ушёл: лучший достижимый способ
    return "sigkill"


def _terminate_pid(pid, platform=None, kill=None, alive=None):
    """Остановить процесс: psutil, без него — taskkill (Windows) / SIGTERM.

    Возвращает способ ('psutil' / 'taskkill' / 'sigterm' / 'sigkill' / 'gone' /
    '' при неудаче). Windows: дерево процессов убивает taskkill /T /F. POSIX:
    SIGTERM и SIGKILL-эскалация (killpg не используем — llama-server живёт в
    нашей группе). Без psutil не падаем: мастер до установки зависимостей тоже
    должен работать.
    """
    platform = platform or slate_platform.platform_name()
    try:
        import psutil
    except Exception:
        psutil = None
    if psutil is not None:
        try:
            proc = psutil.Process(pid)
            proc.terminate()
            try:
                proc.wait(timeout=8)
            except Exception:
                proc.kill()
            return "psutil"
        except psutil.NoSuchProcess:
            return "gone"
        except Exception:
            pass  # процесс недоступен/упал - пробуем системный способ ниже
    if platform == "nt":
        try:
            subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"],
                           capture_output=True, timeout=15, creationflags=0x08000000)
            return "taskkill"
        except Exception:
            return ""
    return _terminate_posix(pid, kill=kill, alive=alive)


def reset_model_identity():
    """Убрать мёртвую идентичность модели из draft и bat - дефолт «модель не выбрана».

    Если файл модели удалён вручную, draft/bat остаётся с несуществующим путём:
    движок с него никогда не стартует, а панель вечно показывает мёртвую модель.
    Сброс очищает ключи идентичности (model/hf_repo/hf_file) в slate.settings.json
    и перегенерирует start-engine.bat без модели. Остальные настройки (контекст,
    GPU, логи) не зависят от файла модели и сохраняются. True - если что-то
    перезаписано.
    """
    conf = APP["conf"]
    keys = engine_settings._IDENTITY_KEYS
    touched = False
    # 1. draft (slate.settings.json): очищаем ключи идентичности.
    try:
        with open(conf["settings_file"], encoding="utf-8") as fh:
            d = json.load(fh)
        vals = d.get("values") if isinstance(d, dict) else None
        if isinstance(vals, dict) and any(str(vals.get(k) or "").strip() for k in keys):
            for k in keys:
                vals[k] = ""
            d["values"] = vals
            with open(conf["settings_file"], "w", encoding="utf-8") as fh:
                json.dump(d, fh, ensure_ascii=False, indent=1)
            touched = True
    except Exception:
        pass
    # 2. start-engine.bat: перегенерируем без модели (шапка и остальные флаги живут).
    bat = conf["start_bat"]
    try:
        if os.path.exists(bat):
            text, _codec = engine_settings.read_bat_text(bat)
            vals, _unknown = engine_settings.parse_bat(text)
            if any(str(vals.get(k) or "").strip() for k in keys):
                for k in keys:
                    vals[k] = ""
                engine_settings.apply_bat(bat, vals, confirm=True,
                                          exe=conf.get("engine_exe") or engine_settings.EXE_DEFAULT)
                touched = True
    except Exception:
        pass
    return touched


def _is_strata_artifact(path):
    """Strata-артефакт: .strata-пак или GGUF со strata-архитектурой
    (в т.ч. qwen4exp dense-экспорт без per_layer_token_embd.weight).

    llama-server такие файлы не открывает. Отсутствующий файл - не артефакт:
    dead-file ветку restart_engine обрабатывает до этого вызова."""
    path = str(path or "").strip()
    if not path or not os.path.isfile(path):
        return False
    if path.lower().endswith(".strata"):
        return True
    try:
        w = Weights(path)
        arch = (w.arch or "").lower()
        if arch in catalog.FOREIGN_ARCH:
            return True
        return catalog.is_strata_export(arch=arch,
                                        has_per_layer_token_embd=getattr(w, "has_per_layer_token_embd", None))
    except Exception:
        return False


def restart_engine(dry_run=False):
    """Запуск/перезапуск llama-server из сохранённых настроек Slate.

    Источник правды — сохранённые настройки (draft/bat fallback), а не ручной
    запуск bat. start-engine.bat остаётся артефактом/ручным fallback, но не
    используется как control-plane запуск.
    """
    conf = APP["conf"]
    bat = conf["start_bat"]
    cur = engine_settings.current_from_process()
    plan = {"bat": bat, "old_pid": cur["pid"] if cur else None, "dry_run": bool(dry_run)}
    up_port = str(conf["upstream_port"])
    if cur and cur.get("port") and cur["port"] != up_port:
        plan["error"] = ("Запущен llama-server на порту %s, а Slate управляет %s - "
                         "это чужой/тестовый процесс (fitprobe?), его не трогаем"
                         % (cur["port"], up_port))
        return plan
    values = launch_values()
    if not values:
        plan["error"] = "Нет сохранённых настроек запуска: сначала сохраните/примените настройки"
        return plan
    exe = conf.get("engine_exe") or engine_settings.EXE_DEFAULT
    launch = engine_settings.build_launch(values, exe=exe)
    argv = launch["argv"]
    plan["command"] = launch["command"]
    plan["argv"] = argv
    plan["exe"] = exe
    plan["values_source"] = "draft" if draft_values() else "bat"
    model = str(values.get("model") or "").strip()
    hf_repo = str(values.get("hf_repo") or "").strip()
    if not hf_repo and not model:
        plan["error"] = "В настройках запуска не выбрана модель (--model/--hf-repo)"
        return plan
    if not hf_repo and model and not os.path.isfile(model):
        # Файл модели удалён вручную (или так и не доехал): не пишем и не
        # запускаем мёртвый путь. Если файл сейчас грузится - ждём загрузку;
        # иначе сбрасываем идентичность к дефолту «модель не выбрана».
        pending = download_pending_for(model)
        if pending:
            plan["error"] = ("Файл модели не найден: %s - но его грузит задача %s; "
                             "дождитесь окончания загрузки или отмените её" % (model, pending))
            return plan
        if dry_run:
            plan["would_reset"] = True
            plan["error"] = "Файл модели не найден: %s" % model
            return plan
        reset_model_identity()
        plan["error"] = ("Файл модели не найден: %s - файл, видимо, удалён вручную. "
                         "Настройки движка сброшены: выберите модель заново." % model)
        plan["model_missing"] = model
        plan["reset"] = True
        return plan
    if not hf_repo and model and _is_strata_artifact(model):
        # llama-server не открывает Strata-артефакты: честная ошибка вместо
        # 90-секундного таймаута. Запуск - через провайдер Strata (стр. Models);
        # draft/bat не трогаем: они пригодятся после перехода на Strata-провайдер.
        plan["error"] = ("Модель %s — артефакт Strata: llama-server её не открывает. "
                         "Загрузите её на странице Models — её запустит провайдер Strata" % model)
        return plan
    if not os.path.isfile(exe):
        plan["error"] = "Не найден %s: %s" % (os.path.basename(exe), exe)
        return plan
    if dry_run:
        plan["ok"] = True
        return plan
    if cur and cur.get("pid"):
        plan["terminated_via"] = _terminate_pid(cur["pid"])
    # Лог движка в файл (не DEVNULL): по нему видно причину отказа загрузки —
    # несовместимый тип квантования, OOM, битый файл. Файл начинается заново.
    log_path = os.path.join(HOME, "logs", "llama-server.out")
    log_fh = None
    try:
        os.makedirs(os.path.dirname(log_path), exist_ok=True)
        log_fh = open(log_path, "wb")
    except OSError:
        log_fh = None
    popen_kwargs = {
        "cwd": HOME,
        "stdout": log_fh if log_fh is not None else subprocess.DEVNULL,
        "stderr": subprocess.STDOUT if log_fh is not None else subprocess.DEVNULL,
    }
    if os.name == "nt":
        popen_kwargs["creationflags"] = 0x08000000  # CREATE_NO_WINDOW
    try:
        child = subprocess.Popen(argv, **popen_kwargs)
        plan["pid"] = child.pid
    except Exception as exc:
        plan["error"] = "Не удалось запустить движок: %s" % exc
        plan["ok"] = False
        return plan
    finally:
        if log_fh is not None:
            log_fh.close()                            # процесс держит свою копию дескриптора
    plan["log_path"] = log_path
    waited = 0.0
    status = ""
    while waited < 90:
        got = fetch(*upstream()[:2], "/health", 2.0)
        if got and got[0] == 200:
            try:
                status = json.loads(got[1].decode("utf-8", "replace")).get("status", "ok")
            except Exception:
                status = "ok"
            break
        # если процесс сразу умер - не ждём 90 секунд
        if child.poll() is not None and waited >= 2:
            plan["exit_code"] = child.returncode
            break
        time.sleep(1.0)
        waited += 1.0
    plan.update({"health": status, "waited_s": waited, "ok": bool(status)})
    if not status:
        tail = read_engine_log(log_path)
        if tail:
            plan["engine_log_tail"] = tail
        hint = explain_engine_failure("\n".join(tail))
        if child.poll() is not None:
            base = "llama-server завершился сразу после запуска (код %s)" % child.returncode
        else:
            base = "движок с этой моделью не ответил за 90 с"
        plan["error"] = hint or base
    return plan

def engine_pids_on(port):
    """PID llama-server, слушающего именно наш порт (--port без значения тоже наш)."""
    try:
        import psutil
    except Exception:
        return []
    out = []
    for proc in psutil.process_iter(["name", "pid", "cmdline"]):
        name = (proc.info.get("name") or "").lower()
        if not name.startswith("llama-server"):
            continue
        cmd = proc.info.get("cmdline") or []
        got = engine_settings._cmdline_port(cmd)
        if not got or str(got) == str(port):
            out.append(proc.info["pid"])
    return out


def stop_engine(dry_run=False):
    """Остановить движок, не трогая Slate: страница останется и покажет offline.

    Это же действие выгружает модель из VRAM и RAM: в llama.cpp нет ни /load,
    ни /unload (README проекта, проверено на живом сервере - 404), поэтому «выгрузить
    модель» и «остановить движок» - одна и та же операция."""
    port = APP["conf"]["upstream_port"]
    try:
        import psutil  # noqa: F401
        psutil_ok = True
    except Exception:
        psutil_ok = False
    pids = engine_pids_on(port)
    plan = {"port": port, "pids": pids, "dry_run": bool(dry_run), "stopped": False}
    if not psutil_ok:
        plan["warning"] = "psutil недоступен: поиск/остановка движка пропущены (pip install psutil)"
    if dry_run or not pids:
        return plan
    import psutil
    import time as _time
    # Роутер держит воркера-модель дочерним процессом: гасим всё дерево, иначе
    # осиротевший воркер ещё секунды висит в VRAM и блокирует старт нового роутера.
    targets = []
    for pid in pids:
        try:
            proc = psutil.Process(pid)
            targets.append(proc)
            targets.extend(proc.children(recursive=True))
        except Exception:
            pass
    plan["tree_pids"] = sorted({p.pid for p in targets})
    all_pids = plan["tree_pids"] or list(pids)
    for proc in targets:
        try:
            proc.terminate()
        except Exception as exc:
            plan.setdefault("errors", []).append("pid %s: %s" % (proc.pid, exc))
    deadline = _time.time() + 15
    while _time.time() < deadline and any(psutil.pid_exists(p) for p in all_pids):
        _time.sleep(0.5)
    for pid in all_pids:
        if psutil.pid_exists(pid):
            try:
                psutil.Process(pid).kill()
            except Exception:
                pass
    plan["stopped"] = True
    plan["alive"] = [p for p in pids if psutil.pid_exists(p)]
    return plan


def bat_values():
    """Значения из start-engine.bat ({} если файла нет или не читается)."""
    bat = APP["conf"]["start_bat"]
    if not os.path.exists(bat):
        return {}
    try:
        text, _codec = engine_settings.read_bat_text(bat)
        vals, _unknown = engine_settings.parse_bat(text)
        return vals or {}
    except Exception:
        return {}


def draft_values():
    """Сохранённые значения из slate.settings.json (черновик/последняя применённая конфигурация)."""
    try:
        with open(APP["conf"]["settings_file"], encoding="utf-8") as fh:
            d = json.load(fh)
        if isinstance(d, dict) and isinstance(d.get("values"), dict):
            return dict(d["values"])
    except Exception:
        pass
    return {}


def launch_values():
    """Единый источник значений для запуска: draft -> bat (legacy fallback)."""
    vals = draft_values()
    if vals:
        return vals
    return bat_values()

def effective_model_values(path):
    """Эффективные значения для модели: общие настройки + её per-модель профиль.

    Общие берутся из bat, но сохранённые через UI поверх (если метаданные
    свежее файла bat). Per-модель: профиль из model-settings.json; если его
    нет, а модель - та, что уже прописана в bat, берутся текущие из bat.
    Возвращает (values, has_profile)."""
    target = os.path.normpath(str(path or ""))
    bat = APP["conf"]["start_bat"]
    vals = bat_values()
    common = {k: v for k, v in vals.items() if engine_settings.is_common_key(k)}
    meta = engine_settings.load_model_meta(APP["conf"]["model_settings_file"])
    if meta.get("common"):
        # Общие ключи авторитетно берутся из метафайла (model-settings.json:common);
        # bat - только база/fallback для ключей, которых в мете ещё нет.
        common.update(meta["common"])
    profile = (meta.get("profiles") or {}).get(engine_settings.profile_key(target))
    if profile:
        per = dict(profile.get("values") or {})
        has = True
    elif engine_settings.profile_key(vals.get("model")) == engine_settings.profile_key(target):
        per = {k: v for k, v in vals.items()
               if not engine_settings.is_common_key(k) and k not in ("model", "hf_repo", "hf_file")}
        has = False
    else:
        per, has = {}, False
    eff = dict(common)
    eff.update(per)
    eff["model"] = target
    eff["hf_repo"] = ""
    eff.pop("hf_file", None)
    return eff, has


def switch_model(path):
    """Сменить модель на панели: сначала выгрузить текущую (остановить движок),
    потом записать в bat путь выбранной модели с её эффективными настройками
    и только после этого запустить движок с ней."""
    conf = APP["conf"]
    target = os.path.normpath(str(path or "").strip())
    plan = {"path": target, "old_path": "", "unloaded": False, "ok": False}
    if not target.lower().endswith(".gguf") or not os.path.isfile(target):
        plan["error"] = "файл модели не найден: %s" % (path or "")
        return plan
    models_dir = os.path.normpath(conf["models_dir"] or "")
    if models_dir:
        try:
            inside = os.path.commonpath([target.lower(), models_dir.lower()]) == models_dir.lower()
        except ValueError:
            inside = False
        if not inside:
            plan["error"] = "модель находится вне папки моделей: %s" % models_dir
            return plan
    bat = conf["start_bat"]
    if not os.path.exists(bat):
        plan["error"] = "не найден файл запуска движка: %s" % bat
        return plan
    vals = bat_values()
    plan["old_path"] = vals.get("model") or ""
    if engine_settings.profile_key(plan["old_path"]) == engine_settings.profile_key(target):
        if bool(fetch(*upstream()[:2], "/health", 2.0)):
            plan["already"] = True
            plan["ok"] = True
            return plan
        # Движок остановлен: загрузка той же модели сама запускает его
        # (отдельной кнопки запуска в UI нет). Быстрый путь допустим, только
        # если источник запуска (draft -> bat) указывает именно на эту модель:
        # черновик мог разойтись с bat («Сохранить черновик» bat не трогает).
        if engine_settings.profile_key(launch_values().get("model")) == engine_settings.profile_key(target):
            plan["already"] = True
            start_res = restart_engine(dry_run=False)
            plan["start"] = start_res
            plan["ok"] = bool(start_res.get("ok"))
            if not plan["ok"]:
                plan["error"] = start_res.get("error") or "движок с этой моделью не ответил за 90 с"
                if start_res.get("engine_log_tail"):
                    plan["engine_log_tail"] = start_res.get("engine_log_tail")
            return plan
        # Источник запуска указывает на другую модель: полный switch ниже
        # (apply_bat + draft/профиль), чтобы запустилась именно выбранная.
    new_values, has_profile = effective_model_values(target)
    plan["has_profile"] = has_profile
    _al = str(new_values.get("alias") or "").strip()
    if _al and _al.lower() not in target.lower():
        new_values.pop("alias", None)
        plan["alias_dropped"] = _al
    errors, warnings = engine_settings.validate(
        new_values, conf["upstream_port"],
        gpu_count=machine_info().get("gpu_count") or None)
    plan["warnings"] = warnings
    if errors:
        plan["error"] = "; ".join(errors)
        return plan
    # 1) выгрузка текущей модели: остановка движка (llama.cpp не умеет иначе)
    if bool(fetch(*upstream()[:2], "/health", 2.0)) \
            or engine_pids_on(conf["upstream_port"]):
        stop_res = stop_engine()
        plan["stop"] = stop_res
        if stop_res.get("alive"):
            plan["error"] = ("не удалось остановить текущую модель "
                             "(pid %s); новая не загружена"
                             % ", ".join(str(p) for p in stop_res.get("alive")))
            return plan
        plan["unloaded"] = True
    # 2) bat с новой моделью и её настройками (apply_bat оставит бэкап)
    res = engine_settings.apply_bat(bat, new_values, confirm=True, exe=conf["engine_exe"])
    plan["backup"] = res.get("backup")
    plan["changed"] = res.get("changed")
    # Сохраняем как источник правды для запуска (restart_engine читает draft).
    try:
        with open(conf["settings_file"], "w", encoding="utf-8") as fh:
            json.dump({"values": new_values, "saved_at": time.time()}, fh, ensure_ascii=False, indent=1)
        engine_settings.put_model_profile(conf["model_settings_file"], target, new_values)
    except Exception:
        pass
    # 3) запуск движка с выбранной моделью (restart_engine ждёт /health)
    start_res = restart_engine(dry_run=False)
    plan["start"] = start_res
    plan["ok"] = bool(start_res.get("ok"))
    if not plan["ok"]:
        plan["error"] = start_res.get("error") or "движок с новой моделью не ответил за 90 с"
        if start_res.get("engine_log_tail"):
            plan["engine_log_tail"] = start_res.get("engine_log_tail")
    return plan


def _preset_path():
    return (APP["conf"].get("models_preset_file")
            or os.path.join(os.path.dirname(os.path.abspath(__file__)), "models-preset.ini"))


def _sanitize_preset_id(text):
    s = re.sub(r"[^A-Za-z0-9._-]+", "-", str(text or "")).strip("-._")
    return s or "model"


def router_model_map():
    """{normpath_lower: (preset_id, model)} для основных локальных моделей.

    id пресета: alias из bat - только если он относится к этой модели
    (alias - подстрока имени/пути модели); иначе каталог+серия без шард-суффикса."""
    conf = APP["conf"]
    models_dir = conf["models_dir"] or ""
    vals = bat_values()
    active_path = os.path.normpath(vals.get("model") or "").lower()
    alias = vals.get("alias") or ""
    out, used = {}, set()
    for m in catalog.scan_local(models_dir, Weights, ""):
        if m.get("draft") or m.get("aux"):
            continue
        fp = m["first_path"]
        alias_l = str(alias).strip().lower()
        if (alias_l and os.path.normpath(fp).lower() == active_path
                and alias_l in (str(m.get("series") or "") + " " + fp).lower()):
            pid = _sanitize_preset_id(alias)
        else:
            rel = os.path.relpath(fp, models_dir) if models_dir else os.path.basename(fp)
            base = catalog.series_of(os.path.basename(fp))
            base = re.sub(r"-of-N", "", base, flags=re.I)
            base = re.sub(r"\.gguf$", "", base, flags=re.I)
            pid = _sanitize_preset_id(("%s-%s" % (os.path.dirname(rel), base)) if os.path.dirname(rel) else base)
        base_id, n = pid, 2
        while pid in used:
            pid = "%s-%d" % (base_id, n)
            n += 1
        used.add(pid)
        out[os.path.normpath(fp).lower()] = (pid, m)
    return out


def _router_preset_stale(pid, preset_path, entry):
    """Закэшированный в роутере пресет секции расходится с файлом (параметры
    перечитаны только при старте процесса роутера)."""
    if not entry:
        return True
    try:
        sect, cur = [], None
        for line in open(preset_path, encoding="utf-8"):
            s = line.strip()
            if s.startswith("[") and s.endswith("]"):
                cur = s[1:-1].strip()
                continue
            if cur == pid and s and not s.startswith(";"):
                sect.append(s)
        rlines = [l.strip() for l in str(entry.get("preset") or "").splitlines() if l.strip()]
        if any(l not in rlines for l in sect):
            return True
        common_keys = {p["flag"].lstrip("-") for g in engine_settings.GROUPS
                       if g["id"] in ("cpu", "server", "logging", "router") for p in g["params"]}
        fkeys = {l.split("=")[0].strip() for l in sect}
        for l in rlines:
            k = l.split("=")[0].strip()
            if k and k not in fkeys and k not in common_keys and k not in ("alias", "model", "port", "host"):
                return True
        return False
    except Exception:
        return False


def build_router_preset():
    """Сгенерировать models-preset.ini: секция на модель, параметры из effective
    (общие + per-модель профиль). Возвращает (path, {normpath: preset_id})."""
    preset_path = _preset_path()
    mapping = router_model_map()
    lines = ["; Сгенерировано Slate при старте роутера из локальных моделей и",
              
               "; per-модель профилей (model-settings.json). Перезаписывается при старте роутера."]
    bat_model = os.path.normpath(bat_values().get("model") or "").lower()
    for key, (pid, m) in mapping.items():
        eff, has_profile = effective_model_values(m["first_path"])
        if not has_profile and os.path.normpath(m["first_path"]).lower() != bat_model:
            try:
                rec = engine_settings.recommend(model_meta_local(m["first_path"]),
                                                 hardware_profile(), "balanced")
                for k, v in (rec.get("values") or {}).items():
                    if not engine_settings.is_common_key(k) and k not in eff:
                        eff[k] = v
            except Exception:
                pass
        hdr = m.get("header") or {}
        is_moe = bool(hdr.get("expert_count") or hdr.get("moe_layers"))
        skip = set()
        if not is_moe:
            skip |= {"cpu_moe", "n_cpu_moe", "moe_cache_mib", "moe_cache_cpu_share"}
   
        if str(eff.get("spec_type") or "").strip() == "draft-mtp" and not hdr.get("has_mtp"):
            # draft-mtp работает только с MTP-тензорами самой модели (*.nextn.*);
            # без них spec-type ломает загрузку - пропускаем, как MoE-флаги у плотных.
            skip |= {"spec_type", "spec_draft_n_max", "spec_draft_n_min", "spec_draft_p_min", "spec_p_split"}
        lines.append("")
        lines.append("[%s]" % pid)
        lines.append("model = %s" % m["first_path"].replace("\\", "/"))
        for g in engine_settings.GROUPS:
            if g["id"] in ("server", "logging", "router"):
                continue
            for p in g["params"]:
                if p["id"] in ("model", "hf_repo", "hf_file", "alias") or p["id"] in skip:
                    continue
                v = eff.get(p["id"])
                v = "" if v is None else str(v).strip()
                if not v:
                    continue
                name = p["flag"].lstrip("-")
                if p["kind"] == "B1":
                    if v in ("on", "true", "1", "yes"):
                        lines.append("%s = true" % name)
                elif p["kind"] == "B2":
                    lines.append("%s = %s" % (name, "true" if v == "on" else "false"))
                else:
                    lines.append("%s = %s" % (name, v.replace("\\", "/")))
    text_out = "\n".join(lines) + "\n"
    try:
        with open(preset_path, encoding="utf-8") as fh:
            if fh.read() == text_out:
                return preset_path, {k: v[0] for k, v in mapping.items()}
    except OSError:
        pass
    tmp = preset_path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text_out)
    os.replace(tmp, preset_path)
    return preset_path, {k: v[0] for k, v in mapping.items()}


def router_models_list(timeout=3.0):
    """GET /models: список записей либо None. У одиночного сервера записей без status."""
    conf = APP["conf"]
    got = fetch(*upstream()[:2], "/models", timeout)
    if not got or got[0] != 200:
        return None
    try:
        j = json.loads(got[1].decode("utf-8", "replace") or "{}")
    except Exception:
        return None
    data = j.get("data") or j.get("models") or []
    return data if isinstance(data, list) else None


def _model_status(entry):
    st = entry.get("status") if isinstance(entry, dict) else None
    if isinstance(st, dict):
        return str(st.get("value") or "").lower()
    return str(st or "").lower()


def is_router_engine():
    lst = router_models_list()
    return bool(lst) and any(isinstance(x, dict) and "status" in x for x in lst)


def router_loaded_ids(lst=None):
    if lst is None:
        lst = router_models_list()
    return [x.get("id") for x in (lst or [])
            if isinstance(x, dict) and _model_status(x) == "loaded" and x.get("id")]


def router_child_port(timeout=1.5):
    """Порт child-процесса загруженной модели роутера (из status.args), либо None."""
    for x in router_models_list(timeout=timeout) or []:
        if not isinstance(x, dict) or _model_status(x) != "loaded":
            continue
        args = (x.get("status") or {}).get("args") or []
        for i, a in enumerate(args):
            if a == "--port" and i + 1 < len(args):
                try:
                    return int(args[i + 1])
                except (TypeError, ValueError):
                    return None
    return None


def start_router_engine(dry_run=False):
    """Старт ПУСТОГО роутера: preset + router-bat (общие флаги из боевого bat,
    --models-preset, --no-models-autoload, --models-max 1), запуск как обычно.
    Модель при этом не грузится - только процесс."""
    conf = APP["conf"]
    bat = conf["start_bat"]
    preset_path, mapping = build_router_preset()
    plan = {"preset": preset_path, "models": sorted(mapping.values()), "ok": False,
            "dry_run": bool(dry_run)}
    if not mapping:
        plan["error"] = "нет локальных основных моделей для пресета роутера"
        return plan
    values = bat_values()
    rvals = {k: v for k, v in values.items() if engine_settings.is_common_key(k)}
    for k in ("alias", "model", "hf_repo", "hf_file"):
        rvals.pop(k, None)
    rvals["models_preset"] = preset_path
    rvals["models_autoload"] = "off"
    rvals["models_max"] = "1"
    router_bat = (conf.get("router_bat") or os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "router-engine.bat"))
    plan["bat"] = router_bat
    if os.path.exists(bat):
        text, codec = engine_settings.read_bat_text(bat)
        rendered = engine_settings.render_bat(rvals, text, exe=conf["engine_exe"])
    else:
        codec = "utf-8"
        rendered = engine_settings.render_bat(rvals, "@echo off\r\n", exe=conf["engine_exe"])
    # Шапка роутерного bat - своя, а не унаследованная от шаблона одиночного
    # start-engine.bat: render_bat сохраняет комментарии исходного текста.
    _eol = "\r\n" if "\r\n" in rendered else "\n"
    _rlines = rendered.splitlines()
    _idx = next((i for i, l in enumerate(_rlines) if "llama-server" in l.lower()), 1)
    _header = [
        "@echo off",
        "rem ============================================================",
        "rem  Роутер llama.cpp: один процесс, модели из models-preset.ini,",
        "rem  --models-max 1. Сгенерировано Slate из общих флагов start-engine.bat;",
        "rem  файл перезаписывается при каждом старте роутера - правки сюда не вносить.",
        "rem  API роутера: http://127.0.0.1:%s/v1 (нужен Authorization: Bearer из C:/llama/api.key)" % conf["upstream_port"],
        "rem  Slate (прокси): http://127.0.0.1:8090/",
        "rem  Модель не грузится при старте роутера: /models/load (Slate: кнопка загрузки).",
        "rem ============================================================",
    ]
    rendered = _eol.join(_header + _rlines[_idx:]) + _eol
    with open(router_bat, "w", encoding=codec, newline="") as fh:
        fh.write(rendered)
    exe = conf.get("engine_exe") or engine_settings.EXE_DEFAULT
    launch = engine_settings.build_launch(rvals, exe=exe)
    argv = launch["argv"]
    plan["command"] = launch["command"]
    plan["argv"] = argv
    plan["exe"] = exe
    plan["values_source"] = "router-settings"
    if dry_run:
        plan["ok"] = True
        return plan
    cur = engine_settings.current_from_process()
    waited_clear = 0
    while cur and cur.get("pid") and waited_clear < 30:
        # Останавливаемый Slate движок (лёд+дерево) может ещё дожираться:
        # пидов нет, когда память реально отжалась, а не откатилась в первый секунду.
        time.sleep(1)
        waited_clear += 1
        cur = engine_settings.current_from_process()
    plan["waited_clear_s"] = waited_clear
    if cur and cur.get("pid"):
        plan["error"] = "Движок уже работает (pid %s); старый движок не трогаем" % cur["pid"]
        return plan
    if not os.path.isfile(exe):
        plan["error"] = "Не найден %s: %s" % (os.path.basename(exe), exe)
        return plan
    popen_kwargs = {
        "cwd": HOME,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
    }
    if os.name == "nt":
        popen_kwargs["creationflags"] = 0x08000000  # CREATE_NO_WINDOW
    try:
        child = subprocess.Popen(argv, **popen_kwargs)
        plan["pid"] = child.pid
    except Exception as exc:
        plan["error"] = "Не удалось запустить роутер-движок: %s" % exc
        plan["ok"] = False
        return plan
    waited, status = 0.0, ""
    while waited < 90:
        got = fetch(*upstream()[:2], "/health", 2.0)
        if got and got[0] == 200:
            try:
                status = json.loads(got[1].decode("utf-8", "replace")).get("status", "ok")
            except Exception:
                status = "ok"
            break
        if child.poll() is not None and waited >= 2:
            plan["exit_code"] = child.returncode
            break
        time.sleep(1.0)
        waited += 1.0
    plan.update({"health": status, "waited_s": waited, "ok": bool(status)})
    if not status:
        plan.setdefault("error", "Роутер не ответил за 90 с (проверьте models-preset.ini и пути моделей)")
    return plan
def load_router_model(path):
    """Загрузить модель в роутере: сначала выгрузить загруженные отличные, потом
    /models/load выбранной. Движок остановлен -> сначала пустой роутер.
    Одиночный режим -> существующий switch_model."""
    conf = APP["conf"]
    host, port = upstream()[:2]
    target = os.path.normpath(str(path or "").strip())
    plan = {"path": target, "ok": False, "id": "", "unloaded": [], "mode": "router"}
    if not target.lower().endswith(".gguf") or not os.path.isfile(target):
        plan["error"] = "файл модели не найден: %s" % (path or "")
        return plan
    if engine_settings._looks_draft(target) or engine_settings._looks_aux(target):
        plan["error"] = "это не основная модель (draft/вспомогательный файл): %s" % target
        return plan
    _before = None
    try:
        with open(_preset_path(), encoding="utf-8") as fh:
            _before = fh.read()
    except OSError:
        pass
    _pp, mapping = build_router_preset()
    try:
        with open(_pp, encoding="utf-8") as fh:
            preset_changed = fh.read() != _before
    except OSError:
        preset_changed = True
    pid = mapping.get(target.lower())
    if not pid:
        plan["error"] = "модель не входит в локальный список основных моделей"
        return plan
    plan["id"] = pid
    if not fetch(host, port, "/health", 2.0):
        st = start_router_engine()
        plan["start"] = st
        if not st.get("ok"):
            plan["error"] = st.get("error") or "роутер не запустился"
            return plan
    elif not is_router_engine():
        res = switch_model(target)
        plan.update(res)
        plan["mode"] = "single"
        return plan
    ids_now = [x.get("id") for x in (router_models_list() or []) if isinstance(x, dict)]
    if pid not in ids_now or preset_changed:
        # движок ещё не знает модель или пресет изменился: просим пересканировать
        plan["reload_tried"] = True
        post_json(host, port, "/models/reload", {}, timeout=30)
        ids_now = [x.get("id") for x in (router_models_list() or []) if isinstance(x, dict)]
    entry_now = next((x for x in (router_models_list() or [])
                      if isinstance(x, dict) and x.get("id") == pid), None)
    if pid not in ids_now or _router_preset_stale(pid, _pp, entry_now):
        # с актуальным пресетом (старт пустого роутера - доли секунды)
        plan["unloaded"] = list(router_loaded_ids())
        stop_engine()
        st = start_router_engine()
        plan["router_restarted"] = True
        plan["start"] = st
        if not st.get("ok"):
            plan["error"] = st.get("error") or "роутер не перезапустился с новым пресетом"
            return plan
    for other in list(router_loaded_ids()):
        if other == pid:
            continue
        post_json(host, port, "/models/unload", {"model": other}, timeout=60)
        plan["unloaded"].append(other)
        waited = 0.0
        while waited < 60 and other in router_loaded_ids():
            time.sleep(1.0)
            waited += 1.0
    if pid in router_loaded_ids():
        plan["ok"] = True
        plan["already"] = True
        return plan
    status, body = post_json(host, port, "/models/load", {"model": pid}, timeout=180)
    if status not in (200, 201, 204):
        plan["error"] = "router /models/load вернул %s: %s" % (status, (body or {}).get("error") or body)
        return plan
    waited = 0.0
    while waited < 180:
        if pid in router_loaded_ids():
            plan["ok"] = True
            break
        st = ""
        for x in router_models_list() or []:
            if isinstance(x, dict) and x.get("id") == pid:
                st = _model_status(x)
                break
        if st in ("error", "failed"):
            plan["error"] = "роутер сообщил ошибку загрузки модели %s (статус %s); детали в логе движка" % (pid, st)
            return plan
        time.sleep(2.0)
        waited += 2.0
    if not plan["ok"]:
        plan["error"] = "модель %s не дошла до статуса loaded за 180 с" % pid
    return plan


def unload_router_models():
    """Выгрузить все модели роутера, процесс не трогать. None - не роутер."""
    if not is_router_engine():
        return None
    conf = APP["conf"]
    host, port = upstream()[:2]
    unloaded = []
    for mid in list(router_loaded_ids()):
        post_json(host, port, "/models/unload", {"model": mid}, timeout=60)
        unloaded.append(mid)
    waited = 0.0
    while waited < 60 and router_loaded_ids():
        time.sleep(1.0)
        waited += 1.0
    return {"ok": not router_loaded_ids(), "unloaded": unloaded, "mode": "router"}


def post_json(host, port, path, obj, timeout=120.0):
    """POST к llama-server с ключом из api.key: (status, json|None)."""
    try:
        conn = http.client.HTTPConnection(host, port, timeout=timeout)
        headers = {"Content-Type": "application/json", "Accept": "application/json", "Connection": "close"}
        key = upstream()[2]
        if key:
            headers["Authorization"] = "Bearer " + key
        payload = json.dumps(obj).encode("utf-8")
        conn.request("POST", path, body=payload, headers=headers)
        resp = conn.getresponse()
        raw = resp.read()
        conn.close()
        try:
            return resp.status, json.loads(raw.decode("utf-8", "replace") or "{}")
        except Exception:
            return resp.status, {"raw": raw[:400].decode("utf-8", "replace")}
    except Exception as exc:
        return None, {"error": str(exc)}


def warm_engine():
    """Короткий запрос, чтобы движок поднял веса в VRAM (после старта или сна)."""
    host, port = upstream()[:2]
    status, body = post_json(host, port, "/v1/chat/completions",
                             {"messages": [{"role": "user", "content": "ping"}], "max_tokens": 1},
                             timeout=300.0)
    ms = (body.get("timings") or {}) if isinstance(body, dict) else {}
    return {"status": status, "ok": status == 200,
            "load_ms": ms.get("prompt_ms") or ms.get("predicted_ms"),
            "error": None if status == 200 else (body.get("error") if isinstance(body, dict) else None)}


# -------------------------------------------------------------------- server

# кэш разбора репозиториев: id -> (время, строка с вердиктом). Детали HF тяжёлые,
# а листать каталог можно многократно - второй раз страница открывается мгновенно.
_ANNOT_CACHE = {}
_ANNOT_TTL = 1800.0

# HF: 500 запросов за 5 минут на анонимного клиента (RateLimit-Policy: q=500;w=300).
# Держим собственный счётчик с запасом, чтобы каталог не отваливался целиком.
_HF_BUDGET = {"start": 0.0, "used": 0}
_HF_LIMIT = 450
_HF_WINDOW = 300.0


def _hf_budget_left():
    now = time.time()
    if now - _HF_BUDGET["start"] > _HF_WINDOW:
        _HF_BUDGET["start"], _HF_BUDGET["used"] = now, 0
    return max(0, _HF_LIMIT - _HF_BUDGET["used"])


def _annot_cached(repo, now=None):
    """Готовая строка разбора из кэша, если она свежее TTL."""
    hit = _ANNOT_CACHE.get(repo)
    if hit and (now or time.time()) - hit[0] < _ANNOT_TTL:
        return hit[1]
    return None


def _fit_verdict(groups, vram, ram, pack_size=0):
    """Вердикт «влезает» по группам квантов: (vram|fit|mmap|big|none, лучшая группа).

    Один критерий на бейджи /api/catalog/annotate, топ /api/catalog/candidates и
    фильтр окна каталога: иначе фильтр и бейдж на карточке говорят разное.

    pack_size - полный размер Strata-пака (strata_pack_total из detail(): сумма всех
    файлов репозитория). Strata-репозиторий - это пак (experts + PLE + MTP + dense +
    embd), а его GGUF лишь компонент: один dense-GGUF «влезает» куда угодно, пак
    целиком - нет. При pack_size вердикт считается по паку, «лучшая группа» -
    синтетическая группа пака; обычные репозитории (pack_size=0) считаются по группам.
    """
    if pack_size:
        kind, text, tone = catalog.fit_hint(pack_size, vram, ram, catalog.kv_estimate(pack_size))
        best = {"series": "Пакет Strata", "quant": "STRATA", "total_size": pack_size,
                "fit": [kind, text, tone]}
        return ("vram" if tone == "ok" else
                "fit" if kind == "ram" else
                "mmap" if kind == "mmap" else "big"), best
    in_vram, in_ram = None, None
    for g in groups or []:                 # группы идут от крупной к мелкой
        total = g.get("total_size") or 0
        kv = catalog.kv_estimate(total)
        kind, text, tone = catalog.fit_hint(total, vram, ram, kv)
        g["fit"] = [kind, text, tone]
        if tone == "ok" and in_vram is None:
            in_vram = g
        if tone == "warn" and kind == "ram" and in_ram is None:
            in_ram = g
    best = in_vram or in_ram or ((groups or [None])[-1])
    if best is None:
        return "none", None
    kind, text, tone = best["fit"]
    return ("vram" if tone == "ok" else
            "fit" if kind == "ram" else
            "mmap" if kind == "mmap" else "big"), best


def _annotate_rows(repos, gi):
    """Детали HF по пачке репозиториев -> строки каталога (кэш 30 мин, 4 потока).

    Строки те же, что отдаёт /api/catalog/annotate, и кладутся в _ANNOT_CACHE:
    фильтр окна каталога и разбор на клиенте не удваивают запросы к Hugging Face.
    """
    import concurrent.futures

    def one_repo(repo):
        row = {"id": repo, "downloads": 0, "created_at": "", "verdict": "none", "best": None,
               "quants": 0, "error": "", "pipeline": "", "license": "", "gated": False}
        try:
            d = catalog.detail(repo)
        except Exception as exc:
            row["error"] = "%s: %s" % (exc.__class__.__name__, exc)
            return row
        groups = d.get("groups") or []
        verdict, best = _fit_verdict(groups, gi["vram_bytes"], gi["ram_bytes"],
                                     d.get("strata_pack_total") or 0)
        if best is not None:
            row["best"] = {"series": best["series"], "quant": best["quant"],
                           "size": best["total_size"], "fit": best["fit"]}
            row["verdict"] = verdict
        row["quants"] = len(groups)
        row["pipeline"] = d.get("pipeline") or ""
        row["license"] = d.get("license") or ""
        row["gated"] = bool(d.get("gated"))
        # движки репозитория для бейджей на карточке: llama.cpp / strata, [] = компаньон
        row["engines"] = list(d.get("engines") or [])
        # движок по метаданным (теги/кванты) и основание: exact только у Strata
        row["engine_hint"] = str(d.get("engine_hint") or "")
        row["engine_basis"] = str(d.get("engine_basis") or "")
        row["downloads"] = d.get("downloads") or 0
        row["created_at"] = d.get("created_at") or ""
        # краткое описание из того, что HF отдаёт вместе с файлами
        arch = d.get("arch") or ""
        ctx = d.get("context_length") or 0
        parts = []
        if arch:
            parts.append(str(arch))
        if ctx:
            parts.append("ctx %sK" % (ctx // 1024 if ctx >= 1024 else ctx))
        if row["license"]:
            parts.append(row["license"])
        n = len(groups)
        if not n:
            parts.append("кванты не найдены")
        else:
            word = ("квант" if n % 10 == 1 and n % 100 != 11 else
                    "кванта" if n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14) else "квантов")
            parts.append("%d %s" % (n, word))
        row["summary"] = " · ".join(parts)
        row["arch"] = arch
        row["ctx"] = ctx
        row["quants_word"] = ("квант" if n % 10 == 1 and n % 100 != 11 else
                              "кванта" if n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14) else "квантов") if n else ""
        return row

    rows = []
    if repos:
        now = time.time()
        _HF_BUDGET["used"] += len(repos)
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            for row in pool.map(one_repo, repos):
                _ANNOT_CACHE[row["id"]] = (now, row)
                rows.append(row)
    return rows

APP = {}


def download_pending_for(path):
    """Id активной задачи загрузки, которая скачивает именно этот файл ('' если нет)."""
    path = os.path.normcase(os.path.abspath(str(path or "")))
    if not path:
        return ""
    try:
        jobs = APP["downloads"].list()
    except Exception:
        return ""
    for j in jobs:
        if j.get("status") not in ("queued", "running"):
            continue
        dest = str(j.get("dest_dir") or "")
        for name in j.get("files") or []:
            if os.path.normcase(os.path.abspath(os.path.join(dest, str(name)))) == path:
                return j.get("id") or ""
    return ""


class Sse1(Sse):
    def __init__(self, handler):
        Sse.__init__(self, handler)
        self.dead = False

    def send(self, payload):
        try:
            Sse.send(self, payload)
        except Exception:
            self.dead = True
            raise


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "Slate/0.1"

    def log_message(self, fmt, *args):
        pass

    # -------------------------------------------------------------- вспомогательное
    def _json(self, obj, status=200):
        raw = json.dumps(obj, default=float).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(raw)

    def _static(self, rel):
        path = os.path.normpath(os.path.join(APP["conf"]["web_dir"], rel))
        if not path.startswith(os.path.normpath(APP["conf"]["web_dir"])) or not os.path.isfile(path):
            return self._json({"error": {"message": "not found: " + rel}}, 404)
        ext = os.path.splitext(path)[1].lower()
        with open(path, "rb") as fh:
            raw = fh.read()
        self.send_response(200)
        self.send_header("Content-Type", TYPES.get(ext, "application/octet-stream"))
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(raw)

    def _sse_head(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache, no-transform")
        self.send_header("X-Accel-Buffering", "no")
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.flush()

    def _body(self):
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = 0
        return self.rfile.read(n) if n > 0 else (b"" if self.headers.get("Transfer-Encoding") is None else b"")

    # ------------------------------------------------------------------------ routes
    def do_GET(self):
        self.route(b"")

    def do_HEAD(self):
        self.route(b"")

    def do_POST(self):
        self.route(self._body())

    def do_PUT(self):
        self.route(self._body())

    def do_PATCH(self):
        self.route(self._body())

    def do_DELETE(self):
        self.route(self._body())

    def do_OPTIONS(self):
        self.route(b"")

    def route(self, body):
        url = urllib.parse.urlsplit(self.path)
        path = url.path
        q = urllib.parse.parse_qs(url.query)
        # CSRF: движок теперь требует ключ, но Slate подставляет его сам, поэтому
        # любая открытая в браузере страница могла бы через нас дергать модель.
        # Браузер всегда шлёт Origin на POST - пускаем только свои адреса.
        origin = self.headers.get("Origin")
        if origin and self.command in ("POST", "PUT", "PATCH", "DELETE"):
            host, port = APP["conf"]["listen_host"], APP["conf"]["listen_port"]
            ok = {"http://%s:%s" % (h, port) for h in (host, "localhost", "127.0.0.1")}
            if origin.rstrip("/") not in ok:
                return self._json({"error": {"message": "cross-origin запрос запрещён: " + origin,
                                             "type": "forbidden", "code": 403}}, 403)
        if path in ("/", "/index.html"):
            return self._static("index.html")
        if path.startswith("/web/"):
            return self._static(path[5:])
        if path.startswith("/fonts/"):
            return self._static("fonts/" + path[7:])
        if path == "/favicon.ico":
            return self._static("favicon-32.png")
        if path == "/api":
            return self._static("api.html")
        if path == "/models":
            return self._static("models.html")
        if path == "/settings":
            return self._static("settings.html")
        if path == "/setup":
            return self._static("setup.html")
        if path == "/api/state/stream":
            return self.stream_state()
        if path == "/api/logs/stream":
            return self.stream_logs(q)
        if path == "/api/state":
            return self._json(APP["state"].build())
        if path == "/api/engine/router-state":
            return self.api_router_state()
        if path == "/api/logs":
            d = APP["logs"].since(0)
            return self._json({"instance_id": d["instance_id"], "lines": d["lines"]})
        if path in ("/api-monitor", "/monitor"):
            return self._static("monitor.html")
        if path == "/api/monitor/clear" and self.command == "POST":
            APP["trans"].clear()
            return self._json({"ok": True})
        if path == "/api/monitor":
            rid = (q.get("id") or [""])[0]
            if not rid:
                return self._json(APP["trans"].list())
            d = APP["trans"].get(rid)
            if not d:
                return self._json({"error": {"message": "нет такой записи: " + rid, "code": 404}}, 404)
            return self._json(d)
        if path == "/api/reqlog":
            rows = APP["reqs"].snapshot()[0]
            return self._json({"requests": rows})
        if path == "/api/pricing" and self.command == "POST":
            try:
                cost = json.loads(body.decode("utf-8") or "{}")
            except Exception:
                return self._json({"error": {"message": "bad json"}}, 400)
            with APP["reqs"].lock:
                APP["reqs"].cost = {k: v for k, v in cost.items() if isinstance(v, (int, float, type(None)))}
            APP["save_state"]()
            return self._json({"ok": True})
        if path == "/api/totals-reset" and self.command == "POST":
            with APP["reqs"].lock:
                for k in APP["reqs"].t:
                    APP["reqs"].t[k] = 0.0
                APP["reqs"].started = time.time()
            return self._json({"ok": True})
        if path in ("/api/logs-dir",):
            return self._json({"log_file": APP["conf"]["log_file"]})
        if path == "/api/settings":
            return self.api_settings()
        if path == "/api/settings/preview" and self.command == "POST":
            return self.api_settings_preview(body)
        if path == "/api/settings/save-draft" and self.command == "POST":
            return self.api_settings_save(body)
        if path == "/api/settings/model-profile" and self.command == "POST":
            return self.api_settings_model_profile(body)
        if path == "/api/settings/apply" and self.command == "POST":
            return self.api_settings_apply(body)
        if path == "/api/settings/restart" and self.command == "POST":
            return self.api_settings_restart(body)
        if path == "/api/settings/api-key":
            return self.api_key_info()
        if path == "/api/settings/api-key/issue" and self.command == "POST":
            return self.api_key_issue(body)
        if path == "/api/models/load" and self.command == "POST":
            return self.api_models_load(body)
        if path == "/api/models/preflight" and self.command == "POST":
            return self.api_models_preflight(body)
        if path == "/api/models/unload" and self.command == "POST":
            return self.api_models_unload(body)
        if path == "/api/engine/control" and self.command == "POST":
            return self.api_engine_control(body)
        if path == "/api/provider" and self.command in ("GET", "POST"):
            return self.api_provider(body if self.command == "POST" else None)
        if path == "/api/provider/test" and self.command == "POST":
            return self.api_provider_test(body)
        if path == "/api/provider/install" and self.command == "POST":
            return self._json(api_provider_install())
        if path.startswith("/api/provider/install") and self.command == "GET":
            rid = (q.get("id") or [""])[0]
            job = _INSTALL_JOBS.get(rid)
            if not job:
                return self._json({"error": {"message": "нет такой задачи: " + rid, "code": 404}}, 404)
            return self._json(job)
        if path == "/api/components":
            return self._json(api_components())
        if path == "/api/components/check" and self.command == "POST":
            return self.api_components_check(body)
        if path == "/api/components/install" and self.command == "POST":
            return self.api_components_install(body)
        if path == "/api/components/delete" and self.command == "POST":
            return self.api_components_delete(body)
        if path == "/api/components/switch" and self.command == "POST":
            return self.api_components_switch(body)
        if path == "/api/components/slate/rollback" and self.command == "POST":
            return self.api_components_slate_rollback(body)
        if path == "/api/components/slate/restart" and self.command == "POST":
            return self.api_components_slate_restart(body)
        if path.startswith("/api/components/jobs/") and self.command == "GET":
            rid = path[len("/api/components/jobs/"):].strip("/")
            job = components.get_job(rid)
            if not job:
                return self._json({"error": {"message": "нет такой задачи: " + rid, "code": 404}}, 404)
            return self._json(job)
        if path == "/api/setup/profile":
            return self.api_setup_profile()
        if path == "/api/setup/recommend" and self.command == "POST":
            return self.api_setup_recommend(body)
        if path == "/api/catalog/local":
            return self.api_catalog_local()
        if path == "/api/catalog/search":
            return self.api_catalog_search(q)
        if path == "/api/catalog/candidates":
            return self.api_catalog_candidates(q)
        if path == "/api/catalog/window":
            return self.api_catalog_window(q)
        if path == "/api/catalog/annotate" and self.command == "POST":
            return self.api_catalog_annotate(body)
        if path == "/api/catalog/model":
            return self.api_catalog_model(q)
        if path == "/api/catalog/downloads":
            return self._json({"jobs": APP["downloads"].list()})
        if path == "/api/catalog/download" and self.command == "POST":
            return self.api_catalog_download(body)
        if path == "/api/catalog/download/cancel" and self.command == "POST":
            return self.api_catalog_cancel(body)
        if path == "/api/catalog/delete-local" and self.command == "POST":
            return self.api_catalog_delete(body)
        if path.startswith(PROXY_PREFIX):
            up_path = UI_REWRITE.get(path, path)
            if llama_only_blocked(up_path):
                return self._json({"error": {"message": "Провайдер Strata не поддерживает %s: это ручка llama.cpp" % up_path}}, 501)
            return APP["proxy"].handle(self, path, body)
        return self._json({"error": {"message": "not found", "type": "not_found_error", "code": 404}}, 404)

    # ------------------------------------------------------- settings API
    @staticmethod
    def _body_json(body):
        try:
            obj = json.loads((body or b"").decode("utf-8") or "{}")
            return obj if isinstance(obj, dict) else {}
        except Exception:
            return None

    def _settings_result(self, values, confirm=False):
        bat, exe = APP["conf"]["start_bat"], APP["conf"]["engine_exe"]
        if os.path.exists(bat):
            return engine_settings.apply_bat(bat, values, confirm=confirm, exe=exe)
        new_text = engine_settings.render_bat(values, "", exe)
        return {"diff": "", "changed": True, "bat_text": new_text,
                "command": engine_settings.command_text(values, exe),
                "chunks": engine_settings.build_chunks(values), "missing_bat": True}

    def api_settings(self):
        bat = APP["conf"]["start_bat"]
        bat_info = {"path": bat, "exists": os.path.exists(bat), "values": {}, "unknown": []}
        if bat_info["exists"]:
            try:
                text, _codec = engine_settings.read_bat_text(bat)
                vals, unknown = engine_settings.parse_bat(text)
                bat_info.update({"values": vals, "unknown": unknown,
                                 "mtime": os.path.getmtime(bat)})
            except Exception as exc:
                bat_info["error"] = str(exc)
        draft = None
        try:
            with open(APP["conf"]["settings_file"], encoding="utf-8") as fh:
                draft = json.load(fh)
        except Exception:
            draft = None
        return self._json({"schema": engine_settings.schema_public(), "bat": bat_info,
                           "running": engine_settings.current_from_process(),
                           "draft": draft, "exe": APP["conf"]["engine_exe"],
                           "model_meta": engine_settings.load_model_meta(APP["conf"]["model_settings_file"]),
                           "upstream_port": APP["conf"]["upstream_port"]})

    def api_settings_preview(self, body):
        obj = self._body_json(body)
        if obj is None:
            return self._json({"error": {"message": "bad json"}}, 400)
        values = obj.get("values") or {}
        errors, warnings = engine_settings.validate(values, APP["conf"]["upstream_port"], gpu_count=machine_info().get("gpu_count") or None)
        res = self._settings_result(values)
        return self._json({"command": res["command"], "chunks": res["chunks"],
                           "bat_text": res["bat_text"], "diff": res["diff"],
                           "changed": res["changed"], "errors": errors, "warnings": warnings})

    def api_settings_save(self, body):
        obj = self._body_json(body)
        if obj is None:
            return self._json({"error": {"message": "bad json"}}, 400)
        values = obj.get("values") or {}
        errors, warnings = engine_settings.validate(values, APP["conf"]["upstream_port"], gpu_count=machine_info().get("gpu_count") or None)
        if errors:
            return self._json({"error": {"message": "; ".join(errors)}, "errors": errors}, 400)
        with open(APP["conf"]["settings_file"], "w", encoding="utf-8") as fh:
            json.dump({"values": values, "saved_at": time.time()}, fh, ensure_ascii=False, indent=1)
        # Черновик пишется только в slate.settings.json и ниоткуда автоматически
        # не применяется. В per-модельный профиль (model-settings.json) значения
        # кладут api_settings_apply и api/settings/model-profile.
        return self._json({"ok": True, "warnings": warnings, "profile_saved": False})

    def api_settings_model_profile(self, body):
        """Сохранить настройки для конкретной модели (метаданные, без записи в bat).

        Общие ключи при этом обновляют общий слой; per-модель кладутся в
        профиль модели и удаляются вместе с ней (см. catalog/delete-local)."""
        obj = self._body_json(body)
        if obj is None:
            return self._json({"error": {"message": "bad json"}}, 400)
        path = os.path.normpath(str(obj.get("path") or ""))
        if not path.lower().endswith(".gguf") or not os.path.isfile(path):
            return self._json({"error": {"message": "файл модели не найден: %s" % (obj.get("path") or "")}}, 400)
        values = dict(obj.get("values") or {})
        values["model"] = path
        values["hf_repo"] = ""
        errors, warnings = engine_settings.validate(values, APP["conf"]["upstream_port"], gpu_count=machine_info().get("gpu_count") or None)
        if errors:
            return self._json({"error": {"message": "; ".join(errors)}, "errors": errors}, 400)
        entry = engine_settings.put_model_profile(APP["conf"]["model_settings_file"], path, values)
        return self._json({"ok": True, "warnings": warnings,
                           "profile": {"model": entry.get("model"), "values": entry.get("values") or {}}})

    def api_settings_apply(self, body):
        obj = self._body_json(body)
        if obj is None:
            return self._json({"error": {"message": "bad json"}}, 400)
        values = obj.get("values") or {}
        model_path = values.get("model") or ""
        # --hf-repo - самостоятельный режим: движок сам скачает GGUF в кэш HF при
        # старте (README), локальный путь не требуется. Пустой --model здесь -
        # норма, а не «файл модели не найден».
        hf_mode = bool(str(values.get("hf_repo") or "").strip())
        problem = "" if hf_mode else model_path_problem(model_path)
        # Фильтр движка Strata в мастере делает Strata-пак выбираемым: существующий
        # артефакт принимается с предупреждением - его запустит провайдер Strata.
        strata_accept = problem == STRATA_MODEL_PROBLEM
        if strata_accept:
            problem = ""
        pending = ""
        if (problem == "файл модели не найден"
                and catalog.engine_of(os.path.basename(model_path)) in ("llama.cpp", "strata")):
            # Мастер применяет настройки сразу после старта загрузки: воркер пишет
            # <name>.part-slate и переименовывает файл только на финише, поэтому путь
            # ещё не существует. Настоящая проверка - при запуске движка
            # (restart_engine), так что здесь достаточно предупредить.
            pending = download_pending_for(model_path)
            if pending:
                problem = ""
        if problem:
            if problem == "файл модели не найден":
                # Файл удалён вручную (или не доехал): не пишем черновик с мёртвым
                # путём, а явно предлагаем выбрать модель - поведение как на старте
                # движка (restart_engine сбрасывает идентичность к дефолту).
                msg = ("файл модели не найден: %s - файл, видимо, удалён вручную; "
                       "выберите модель заново или дождитесь загрузки "
                       "(настройки не изменены)" % model_path)
                return self._json({"error": {"message": msg}, "errors": [msg],
                                   "model_missing": model_path,
                                   "suggest": "choose_model"}, 400)
            return self._json({"error": {"message": problem}, "errors": [problem]}, 400)
        errors, warnings = engine_settings.validate(values, APP["conf"]["upstream_port"], gpu_count=machine_info().get("gpu_count") or None)
        if pending:
            warnings = list(warnings) + [
                "файл модели ещё скачивается (задача %s): запускайте движок после завершения загрузки" % pending]
        if hf_mode:
            warnings = list(warnings) + [
                "модель не локальная: движок скачает GGUF с Hugging Face при старте "
                "(--hf-repo), первая загрузка может занять продолжительное время"]
        if strata_accept:
            warnings = list(warnings) + [
                "Модель запускается движком Strata: llama.cpp её не откроет. "
                "Загрузите модель на странице Models — её запустит провайдер Strata"]
        if errors:
            return self._json({"error": {"message": "; ".join(errors)}, "errors": errors,
                               "warnings": warnings}, 400)
        if strata_accept and not pending and os.path.isfile(model_path):
            # Провайдер Strata берёт файл из своего конфига (strata_model): пре-настраиваем,
            # чтобы запуск со страницы Models не требовал ручного выбора файла.
            try:
                _set_provider_cfg("strata", {"strata_model": model_path})
            except Exception:
                pass
        res = self._settings_result(values, confirm=bool(obj.get("confirm")))
        if obj.get("confirm") and (res.get("backup") or res.get("missing_bat") or res.get("changed") is False):
            # Сохраняем draft как источник правды для запуска (даже если bat не менялся/отсутствует).
            self.api_settings_save(json.dumps({"values": values}).encode("utf-8"))
            try:
                engine_settings.put_model_profile(
                    APP["conf"]["model_settings_file"], values.get("model"), values)
            except Exception:
                pass
        return self._json({"ok": True, "backup": res.get("backup"), "changed": res["changed"],
                           "diff": res["diff"], "command": res["command"],
                           "errors": errors, "warnings": warnings})

    def api_settings_restart(self, body):
        obj = self._body_json(body)
        if obj is None:
            return self._json({"error": {"message": "bad json"}}, 400)
        if obj.get("dry_run"):
            return self._json(restart_engine(dry_run=True))
        if not obj.get("confirm"):
            return self._json({"error": {"message": "нужно явное подтверждение (confirm)"}}, 400)
        return self._json(restart_engine(dry_run=False))

    def api_key_info(self):
        key = api_key()
        return self._json({"exists": bool(key), "key": key})

    def api_key_issue(self, body):
        """Создать ключ (если нет) или отозвать текущий и выпустить новый.
        Новый ключ сразу пишется в api.key и подхватывается Slate; движок
        применит его только после своего перезапуска."""
        obj = self._body_json(body)
        if obj is None:
            return self._json({"error": {"message": "bad json"}}, 400)
        action = obj.get("action")
        if action not in ("create", "rotate"):
            return self._json({"error": {"message": "action: create|rotate"}}, 400)
        if action == "create" and api_key():
            return self._json({"error": {"message": "ключ уже существует"}}, 409)
        value = new_api_key()
        try:
            set_api_key(value)
        except Exception as exc:
            return self._json({"error": {"message": "не удалось записать ключ: %s" % exc}}, 500)
        return self._json({"key": value, "exists": True})

    def api_router_state(self):
        """Роутер ли движок и какие модели загружены (id пресета -> путь на диске)."""
        conf = APP["conf"]
        if not fetch(*upstream()[:2], "/health", 2.0):
            return self._json({"router": False, "loaded": [], "up": False})
        lst = router_models_list()
        router = bool(lst) and any(isinstance(x, dict) and "status" in x for x in lst)
        loaded = []
        if router:
            by_id = {pid: m["first_path"] for pid, m in router_model_map().values()}
            for mid in router_loaded_ids(lst):
                loaded.append({"id": mid, "path": by_id.get(mid, "")})
        return self._json({"router": router, "loaded": loaded, "up": True})

    def strata_control(self, action, confirm=False):
        """В режиме strata: управление внешней программой Strata."""
        if action == "switch":
            return self._json({"error": {"message": "моделями управляет Strata: `strata launch --model …`"}}, 400)
        if action in ("stop", "unload", "restart") and not confirm:
            return self._json({"error": {"message": "нужно подтверждение (confirm)"}}, 400)
        res = strata_control(action)
        if isinstance(res, dict) and res.get("error"):
            return self._json({"error": {"message": res["error"]}}, 400)
        return self._json(res)

    def api_provider(self, body):
        """GET /api/provider — статус; POST {provider,...} — смена конфига."""
        if body is None:
            return self._json(provider_status())
        obj = self._body_json(body)
        if obj is None:
            return self._json({"error": {"message": "bad json"}}, 400)
        status, res = provider_apply(obj)
        return self._json(res, status)

    def api_provider_test(self, body):
        """POST /api/provider/test: health + status Strata (не дольше ~5 с)."""
        prov = provider.Provider(cfg=PROVIDER_CFG)
        health = bool(prov.health())
        try:
            st = prov.status(timeout=3)
        except Exception:
            st = {}
        return self._json({"ok": True, "health": health, "status": st})

    def api_components_check(self, body):
        """POST /api/components/check {id?}: фоновая проверка latest (кэш 1 ч)."""
        obj = self._body_json(body)
        if obj is None:
            return self._json({"error": {"message": "bad json"}}, 400)
        ids = obj.get("ids")
        if ids is None:
            one = str(obj.get("id") or "").strip()
            ids = [one] if one else None
        elif not isinstance(ids, list):
            return self._json({"error": {"message": "ids должен быть списком"}}, 400)
        res = components.start_check(ids, home=HOME)
        if res.get("error"):
            return self._json({"ok": False, "error": {"message": res["error"]}}, 400)
        return self._json(res)

    def api_components_install(self, body):
        """POST /api/components/install {id, confirm:true, target}: job установки."""
        obj = self._body_json(body)
        if obj is None:
            return self._json({"error": {"message": "bad json"}}, 400)
        if obj.get("confirm") is not True:
            return self._json({"error": {"message": "нужно подтверждение (confirm)"}}, 400)
        if str(obj.get("id") or "").strip() == "slate":
            return self.api_components_slate_update(obj)
        res = components.start_install(obj.get("id"), obj.get("target") or "pinned", home=HOME)
        if res.get("busy"):
            return self._json({"ok": False, "error": {"message": res.get("error") or "идёт установка компонента",
                                                      "code": 409}, "job": res.get("job")}, 409)
        if res.get("error"):
            return self._json({"ok": False, "error": {"message": res["error"]}}, 400)
        return self._json({"ok": True, "job": res["job"]})

    def api_components_delete(self, body):
        """POST /api/components/delete {id, confirm:true}: удалить каталог движка.

        Удаляются только движки: активный (им Slate запустит текущую модель) и
        рабочий слот bin/ отказывают 409, модели и общие CUDA DLL не трогаются.
        """
        obj = self._body_json(body)
        if obj is None:
            return self._json({"error": {"message": "bad json"}}, 400)
        if obj.get("confirm") is not True:
            return self._json({"error": {"message": "нужно подтверждение (confirm)"}}, 400)
        res = components.delete_engine(obj.get("id"), home=HOME)
        if res.get("busy"):
            return self._json({"ok": False, "error": {"message": res.get("error") or "занято",
                                                      "code": 409}}, 409)
        if res.get("error"):
            code = 409 if int(res.get("code") or 400) == 409 else 400
            return self._json({"ok": False, "error": {"message": res["error"],
                                                      "code": code}}, code)
        return self._json(res)

    def api_components_switch(self, body):
        """POST /api/components/switch {id, confirm:true}: выбрать движок для сервера.

        Пишет exe движка в start-engine.bat и конфиг панели; модель и текущий
        сервер не перезапускаются (новый движок применится при загрузке модели).
        """
        obj = self._body_json(body)
        if obj is None:
            return self._json({"error": {"message": "bad json"}}, 400)
        if obj.get("confirm") is not True:
            return self._json({"error": {"message": "нужно подтверждение (confirm)"}}, 400)
        res = switch_engine(obj.get("id"))
        if not res.get("ok"):
            code = 409 if int(res.get("code") or 400) == 409 else 400
            return self._json({"ok": False, "engine": res.get("engine"),
                               "error": {"message": res.get("error") or "не удалось",
                                         "code": code}}, code)
        return self._json(res)

    def api_components_slate_update(self, obj):
        """Самообновление Slate: merge/stage, detached-апдейтер, выход панели.

        Ответ уходит до выхода: клиент видит {ok, restarting:true}, апдейтер ждёт
        pid+порт, применяет stage и поднимает slate.py с сохранённым argv. Движок
        и модель не затрагиваются.
        """
        ctx = _slate_update_ctx()
        res = components.start_self_update(target=obj.get("target") or "latest",
                                           home=HOME, argv=ctx["argv"],
                                           python=ctx["python"], port=ctx["port"],
                                           pid=ctx["pid"])
        if res.get("busy"):
            return self._json({"ok": False, "job": res.get("job"),
                               "error": {"message": res.get("error") or "идёт установка компонента",
                                         "code": 409}}, 409)
        if res.get("error"):
            code = int(res.get("code") or 400)
            return self._json({"ok": False,
                               "error": {"message": res["error"], "code": code}}, code)
        resp = self._json(res)
        if res.get("restarting"):
            _slate_exit_soon()
        return resp

    def api_components_slate_rollback(self, body):
        """Откат последнего самообновления Slate + перезапуск панели."""
        obj = self._body_json(body)
        if obj is None:
            return self._json({"error": {"message": "bad json"}}, 400)
        if obj.get("confirm") is not True:
            return self._json({"error": {"message": "нужно подтверждение (confirm)"}}, 400)
        if components.self_update_restarting():
            return self._json({"ok": False, "error": {
                "message": "панель уже перезапускается", "code": 409}}, 409)
        res = components.rollback_slate(home=HOME)
        if res.get("error"):
            return self._json({"ok": False,
                               "error": {"message": res["error"], "code": 400}}, 400)
        ctx = _slate_update_ctx()
        restart = components.start_restart("restart", home=HOME, argv=ctx["argv"],
                                           python=ctx["python"], port=ctx["port"],
                                           pid=ctx["pid"])
        if restart.get("error"):
            return self._json({"ok": False, "rolled_back": True,
                               "error": {"message": restart["error"], "code": 500}}, 500)
        resp = self._json({"ok": True, "restarting": True, "mode": res.get("mode") or "",
                           "version": res.get("version") or "",
                           "message": "откат выполнен; панель перезапускается"})
        _slate_exit_soon()
        return resp

    def api_components_slate_restart(self, body):
        """Перезапуск панели через апдейтер (например применить staged Python)."""
        obj = self._body_json(body)
        if obj is None:
            return self._json({"error": {"message": "bad json"}}, 400)
        if obj.get("confirm") is not True:
            return self._json({"error": {"message": "нужно подтверждение (confirm)"}}, 400)
        mode = str(obj.get("mode") or "restart").strip()
        if mode not in ("restart", "python"):
            return self._json({"ok": False,
                               "error": {"message": "mode должен быть restart или python"}}, 400)
        ctx = _slate_update_ctx()
        res = components.start_restart(mode, home=HOME, argv=ctx["argv"],
                                       python=ctx["python"], port=ctx["port"],
                                       pid=ctx["pid"])
        if res.get("error"):
            code = int(res.get("code") or 400)
            return self._json({"ok": False,
                               "error": {"message": res["error"], "code": code}}, code)
        resp = self._json(res)
        _slate_exit_soon()
        return resp

    def api_models_load(self, body):
        obj = self._body_json(body)
        if obj is None:
            return self._json({"error": {"message": "bad json"}}, 400)
        if not obj.get("confirm"):
            return self._json({"error": {"message": "confirm required"}}, 400)
        target = obj.get("path") or obj.get("id") or obj.get("model") or ""
        res = load_model(target, confirm=True)
        code = 200 if res.get("ok") else 409
        err = str(res.get("error") or "")
        if not res.get("ok") and ("not found" in err.lower() or "unsupported" in err.lower() or "empty" in err.lower() or "auxiliary" in err.lower()):
            code = 400
        return self._json(res, code)

    def api_models_preflight(self, body):
        """POST /api/models/preflight {path}: что будет при загрузке, без запуска движка.

        Читает заголовок GGUF (типы тензоров) и сверяет их с таблицей реестра
        движков. UI показывает предложение движка ещё до нажатия «Загрузить»:
        заголовок локального файла, без сети и без C:\\llama.
        """
        obj = self._body_json(body)
        if obj is None:
            return self._json({"error": {"message": "bad json"}}, 400)
        target = str(obj.get("path") or obj.get("id") or obj.get("model") or "").strip()
        if not target:
            return self._json({"error": {"message": "path required"}}, 400)
        path = os.path.normpath(target)
        out = {"ok": True, "path": path, "engine_offer": quant_engine_offer(path)}
        problem = _model_load_problem(path, check_exists=False)
        if problem:
            out.update({"ok": False, "error": problem})
        return self._json(out)

    def api_models_unload(self, body):
        obj = self._body_json(body)
        if obj is None:
            return self._json({"error": {"message": "bad json"}}, 400)
        if not obj.get("confirm"):
            return self._json({"error": {"message": "confirm required"}}, 400)
        res = unload_model(confirm=True)
        return self._json(res, 200 if res.get("ok") else 409)

    def api_engine_control(self, body):
        """Control engine lifecycle. load/switch use unified model lifecycle."""
        obj = self._body_json(body)
        if obj is None:
            return self._json({"error": {"message": "bad json"}}, 400)
        action = (obj.get("action") or "").strip().lower()
        confirm = bool(obj.get("confirm"))
        if PROVIDER_CFG.get("provider") == "strata" and action not in ("switch", "load", "unload", "stop", "restart", "start", "warm", "start-router"):
            return self.strata_control(action, confirm)
        host, port = upstream()[:2]
        up = bool(fetch(host, port, "/health", 2.0))
        if action == "start":
            if PROVIDER_CFG.get("provider") == "strata":
                return self.strata_control(action, confirm)
            if up:
                return self._json({"ok": True, "action": action, "already": True,
                                   "state": "running"})
            res = restart_engine(dry_run=False)
            return self._json({"ok": bool(res.get("ok")), "action": action, "state": "started"
                               if res.get("ok") else "failed", "waited_s": res.get("waited_s"),
                               "error": res.get("error") or (None if res.get("ok") else
                                                             res.get("health") or "failed to start")})
        if action in ("stop", "restart") and PROVIDER_CFG.get("provider") == "strata":
            return self.strata_control(action, confirm)
        if action == "stop":
            if not confirm:
                return self._json({"error": {"message": "confirm required"}}, 400)
            res = stop_engine(dry_run=bool(obj.get("dry_run")))
            res.update({"ok": True, "action": action,
                        "state": "dry-run" if res.get("dry_run") else
                                 "stopped" if res.get("stopped") else "already-stopped"})
            return self._json(res)
        if action == "unload":
            if not confirm:
                return self._json({"error": {"message": "confirm required"}}, 400)
            res = unload_model(confirm=True)
            res.update({"action": action, "state": "unloaded" if res.get("stopped") else "already-stopped"})
            return self._json(res)
        if action == "restart":
            if not confirm:
                return self._json({"error": {"message": "confirm required"}}, 400)
            res = restart_engine(dry_run=False)
            return self._json({"ok": bool(res.get("ok")), "action": action,
                               "state": "restarted" if res.get("ok") else "failed",
                               "old_pid": res.get("old_pid"), "waited_s": res.get("waited_s"),
                               "error": res.get("error") or (None if res.get("ok") else
                                                             res.get("health") or "failed to restart")})
        if action == "switch":
            if not confirm:
                return self._json({"error": {"message": "confirm required"}}, 400)
            res = load_model(obj.get("path") or "", confirm=True)
            code = 200 if res.get("ok") else int(res.get("code") or 409)
            err = str(res.get("error") or "")
            if not res.get("ok") and ("not found" in err.lower() or "unsupported" in err.lower() or "empty" in err.lower() or "auxiliary" in err.lower()):
                code = 400
            return self._json({"ok": bool(res.get("ok")), "action": action,
                               "state": "switched" if res.get("ok") else "failed",
                               "path": res.get("path") or res.get("model"), "old_path": res.get("old_path"),
                               "unloaded": res.get("unloaded"),
                               "already": bool(res.get("already")),
                               "backup": res.get("backup"), "warnings": res.get("warnings"),
                               "engine": res.get("engine"), "model": res.get("model"),
                               "port": res.get("port"), "status": res.get("status"),
                               "applied_settings": res.get("applied_settings"),
                               "engine_offer": res.get("engine_offer"),
                               "quant_unsupported": res.get("quant_unsupported"),
                               "engine_log_tail": res.get("engine_log_tail"),
                               "error": err}, code)
        if action == "start-router":
            if not confirm:
                return self._json({"error": {"message": "confirm required"}}, 400)
            if up:
                return self._json({"ok": True, "action": action, "already": True,
                                   "state": "running", "router": is_router_engine()})
            res = start_router_engine(dry_run=bool(obj.get("dry_run")))
            return self._json({"ok": bool(res.get("ok")), "action": action,
                               "state": "router" if res.get("ok") else "failed",
                               "models": res.get("models"), "waited_s": res.get("waited_s"),
                               "error": res.get("error")}, 200 if res.get("ok") else 409)
        if action == "load":
            if not confirm:
                return self._json({"error": {"message": "confirm required"}}, 400)
            res = load_model(obj.get("path") or "", confirm=True)
            code = 200 if res.get("ok") else int(res.get("code") or 409)
            err = str(res.get("error") or "")
            if not res.get("ok") and ("not found" in err.lower() or "unsupported" in err.lower() or "empty" in err.lower() or "auxiliary" in err.lower()):
                code = 400
            return self._json({"ok": bool(res.get("ok")), "action": action,
                               "state": "loaded" if res.get("ok") else "failed",
                               "id": res.get("id"), "mode": res.get("mode"),
                               "unloaded": res.get("unloaded") or [],
                               "engine": res.get("engine"), "model": res.get("model"),
                               "path": res.get("path"), "port": res.get("port"),
                               "status": res.get("status"),
                               "applied_settings": res.get("applied_settings"),
                               "engine_offer": res.get("engine_offer"),
                               "quant_unsupported": res.get("quant_unsupported"),
                               "engine_log_tail": res.get("engine_log_tail"),
                               "error": err}, code)
        if action == "warm":
            if PROVIDER_CFG.get("provider") == "strata":
                return self.strata_control(action, confirm)
            if not up:
                start = restart_engine(dry_run=False)
                if not start.get("ok"):
                    return self._json({"ok": False, "action": action, "state": "failed",
                                       "error": start.get("error") or "failed to start"}, 409)
            return self._json({"ok": True, "action": action, "state": "warm", **warm_engine()})
        return self._json({"error": {"message": "unknown action: " + (action or "(empty)")}}, 400)

    # ------------------------------------------------------- setup API
    def api_setup_profile(self):
        st = APP["state"]
        props = st.props or {}
        factors = {k: {"vram_factor": v["vram_factor"], "reserve_gib": v["reserve_gib"],
                       "ctx_cap": v["ctx_cap"]}
                   for k, v in engine_settings.MODES.items()}
        return self._json({"profile": hardware_profile(), "mode_factors": factors,
                           "current": {"model_path": props.get("model_path") or "",
                                       "build": props.get("build_info") or "",
                                       "n_ctx": props.get("n_ctx") or 0,
                                       "model_alias": props.get("model_alias") or ""}})

    def api_setup_recommend(self, body):
        obj = self._body_json(body)
        if obj is None:
            return self._json({"error": {"message": "bad json"}}, 400)
        mode = obj.get("mode") or "balanced"
        spec = obj.get("model") or {"kind": "current"}
        kind = spec.get("kind") or "current"
        strata_warn = ""
        try:
            if kind == "local":
                path = spec.get("path") or ""
                if not path or not os.path.isfile(path):
                    return self._json({"error": {"message": "локальный файл не найден: " + path}}, 400)
                problem = model_path_problem(path)
                if problem == STRATA_MODEL_PROBLEM:
                    # Фильтр движка Strata в мастере делает strata-артефакт выбираемым:
                    # принимаем с предупреждением (запуск - через провайдер Strata).
                    strata_warn = ("Модель %s — артефакт Strata: llama.cpp её не откроет. "
                                   "Загрузите её на странице Models — её запустит провайдер Strata" % path)
                    problem = ""
                if problem:
                    return self._json({"error": {"message": problem}}, 400)
                meta = model_meta_local(path)
                label = meta["name"] + (" · " + meta["quant"] if meta.get("quant") else "")
                source = {"model": path, "hf_repo": ""}
            elif kind == "remote":
                repo = spec.get("repo") or ""
                meta, _d = model_meta_remote(repo, spec.get("series") or "", spec.get("quant") or "")
                # Мастер настраивает start-engine.bat для llama.cpp, но при фильтре
                # движка Strata Strata-пак - это и есть нужная модель: принимаем с
                # предупреждением (запуск через провайдер Strata), а не отказом.
                groups = _d.get("groups") or []
                g = next((x for x in groups if x.get("series") == meta.get("series")), None)
                if g is not None and (g.get("engine") or "llama.cpp") != "llama.cpp":
                    strata_warn = ("Модель %s запускается движком Strata: llama.cpp её не откроет. "
                                   "Загрузите её на странице Models — её запустит провайдер Strata"
                                   % (g.get("series") or repo))
                elif not (_d.get("gguf_groups") or []):
                    return self._json({"error": {"message":
                        "В репозитории %s нет GGUF-квантов для llama.cpp (только Strata-паки/компаньоны). "
                        "Скачайте Strata-пакет на странице Models и загрузите его через провайдер Strata."
                        % repo}}, 400)
                label = repo + (" · " + meta["series"] if meta.get("series") else "")
                hf = repo + (":" + meta["quant"] if meta.get("quant") else "")
                # Серия уже скачана целиком - настраиваем локальный путь: --hf-repo
                # заставил бы движок качать то же самое заново, а применение настроек
                # требует путь к файлу (model_path_problem). Недокачанная серия
                # остаётся на hf-repo: мастер подставит путь после загрузки.
                local = local_model_for_remote(repo, meta, _d, APP["conf"].get("models_dir"))
                source = {"model": local, "hf_repo": ""} if local else {"model": "", "hf_repo": hf}
            else:
                path = APP["state"].active_path()
                if not path or not os.path.isfile(path):
                    return self._json({"error": {"message": "движок сейчас не отдаёт /props - укажите локальный файл модели"}}, 400)
                meta = model_meta_local(path)
                label = meta["name"] + " (текущая)"
                source = {"model": path, "hf_repo": ""}
        except ValueError as exc:
            return self._json({"error": {"message": str(exc)}}, 400)
        except Exception as exc:
            return self._json({"error": {"message": "каталог: %s: %s" % (exc.__class__.__name__, exc), "code": 502}}, 502)
        profile = hardware_profile()
        rec = engine_settings.recommend(meta, profile, mode)
        merged = {}
        bat = APP["conf"]["start_bat"]
        if os.path.exists(bat):
            try:
                text, _codec = engine_settings.read_bat_text(bat)
                merged, _unk = engine_settings.parse_bat(text)
            except Exception:
                merged = {}
        merged.update(source)
        merged.update(rec["values"])
        errors, warnings = engine_settings.validate(merged, APP["conf"]["upstream_port"],
                                                    gpu_count=profile.get("gpu_count") or None)
        res = self._settings_result(merged)
        return self._json({"mode": rec["mode"], "label": rec["label"], "auto": rec["values"],
                           "values": merged, "notes": rec["notes"],
                           "warnings": ([strata_warn] if strata_warn else [])
                                       + list(rec["warnings"]) + warnings, "errors": errors,
                           "estimates": rec["estimates"], "model_label": label, "meta": meta,
                           "command": res["command"], "diff": res["diff"], "bat_text": res["bat_text"],
                           "changed": res["changed"], "profile": profile})
    # ------------------------------------------------------- catalog API
    def api_catalog_local(self):
        st = APP["state"]
        active = st.active_path()
        models = catalog.scan_local(APP["conf"]["models_dir"], Weights, active)
        return self._json({"models": models, "models_dir": APP["conf"]["models_dir"],
                           "machine": machine_info(), "active_path": active})

    def api_catalog_search(self, q):
        def one(name, dflt):
            return (q.get(name) or [dflt])[0]
        try:
            limit = min(50, max(1, int(one("limit", "24"))))
        except ValueError:
            limit = 24
        try:
            res = catalog.search(q=one("q", ""), pipeline=one("pipeline", ""),
                                 sort=one("sort", "downloads"), cursor=one("cursor", ""),
                                 limit=limit, gguf_only=one("gguf", "1") not in ("0", "false", "off"),
                                 engine=one("engine", ""))
        except Exception as exc:
            return self._json({"error": {"message": "Hugging Face недоступен: %s: %s"
                                         % (exc.__class__.__name__, exc), "code": 502}}, 502)
        gi = machine_info()
        for item in res["items"]:
            item["machine"] = {"vram_bytes": gi["vram_bytes"], "ram_bytes": gi["ram_bytes"]}
        return self._json(res)

    def api_catalog_window(self, q):
        """Окно каталога по популярности/новизне/размеру: только id и цифры, без разбора квантов.

        Так листать можно быстро: HF отдаёт до 1000 моделей за запрос, разбор квантов
        (тяжёлый) делает отдельный /api/catalog/annotate пачками.

        fit=vram,fit,... - фильтры памяти из мастера. Их нельзя применять к уже
        нарезанной странице: в популярной десятке машин подходит лишь часть, и
        выдача выглядит «пустой», хотя подходящих моделей много. Поэтому с fit
        страница = size ПОДХОДЯЩИХ репозиториев: смотрим глубже окна (до scan_cap
        кандидатов), разбор кэшируется и переиспользуется клиентским annotate.

        engine=<id> - фильтр движка применяется к ПУЛУ, а не к странице: поиск HF
        идёт с тегом движка (strata вместо gguf), иначе паки без тега gguf
        (Inkling/Hy4/Ling) не попали бы в кандидаты вовсе.
        """
        def one(name, dflt):
            return (q.get(name) or [dflt])[0]
        try:
            size = min(1000, max(1, int(one("size", one("limit", "10")))))
            page = max(0, int(one("page", "0")))
        except ValueError:
            size, page = 10, 0
        need = size * (page + 1)
        items, cursor, guard = [], one("cursor", ""), 0
        sort = one("sort", "downloads")
        # движок — серверный фильтр пула: клиентский фильтр по уже нарезанной
        # странице видел бы только популярные GGUF и терял паки Strata без тега gguf
        engine = one("engine", "")
        if engine and not engine_registry.is_engine(engine):
            return self._json({"error": {"message": "неизвестный движок: %s" % engine}}, 400)
        fits = {t for t in str(one("fit", "")).split(",") if t in ("vram", "fit", "mmap", "big")}
        gi = machine_info() if fits else {}
        if fits and not (gi.get("vram_bytes") or gi.get("ram_bytes")):
            fits = set()                    # ТТХ не замерены: фильтровать не по чему
        scanned = 0
        # сколько кандидатов разбираем, чтобы набрать need подходящих (пропорционально
        # странице: 10 -> 60, 100 -> 250); потолок держит разбор в бюджете HF
        scan_cap = min(600, max(60, int(size * 2.5)) * (page + 1)) if fits else 0

        def fit_matches(part):
            """Оставить репозитории, чей лучший квант попадает в выбранные тиры."""
            now = time.time()
            rows, todo = {}, []
            for it in part:
                repo = it.get("id") or ""
                hit = _annot_cached(repo, now)
                if hit is not None:
                    rows[repo] = hit
                elif catalog.valid_repo(repo):
                    todo.append(repo)
            spare = _hf_budget_left()
            if len(todo) > spare:
                todo = todo[:spare]         # не разобрали - в выдачу не берём
            for row in _annotate_rows(todo, gi):
                rows[row["id"]] = row
            return [it for it in part
                    if (rows.get(it.get("id") or "") or {}).get("verdict") in fits]

        if sort == "trend":
            # «тренды» = вышедшие за 30 дней, отсортированные по загрузкам.
            # Берём свежие (sort=createdAt), пока не уйдём за границу 30 дней.
            import time as _t
            cutoff = _t.time() - 30 * 86400

            def ts(s):
                try:
                    return _t.mktime(_t.strptime(str(s)[:19], "%Y-%m-%dT%H:%M:%S"))
                except Exception:
                    return 0.0
            fresh = []
            for _ in range(4):
                try:
                    res = catalog.search(q=one("q", ""), pipeline=one("pipeline", "text-generation"),
                                         sort="createdAt", cursor=cursor, limit=1000, gguf_only=True,
                                         engine=engine)
                except Exception as exc:
                    return self._json({"error": {"message": "Hugging Face: %s: %s"
                                                 % (exc.__class__.__name__, exc), "code": 502}}, 502)
                part = res.get("items") or []
                fresh += part
                cursor = res.get("next_cursor") or ""
                if not part or not cursor:
                    break
                if ts(part[-1].get("created_at")) < cutoff:
                    break
            fresh = [i for i in fresh if ts(i.get("created_at")) >= cutoff]
            fresh.sort(key=lambda i: -(i.get("downloads") or 0))
            total = len(fresh)
            if fits:
                picked = []
                for i in range(0, len(fresh), 40):
                    chunk = fresh[i:i + 40]
                    picked += fit_matches(chunk)
                    scanned += len(chunk)
                    if len(picked) >= need or scanned >= scan_cap:
                        break
                fresh = picked
            window = fresh[page * size:(page + 1) * size]
            return self._json({
                "page": page, "size": size,
                "has_next": (len(fresh) > (page + 1) * size
                             or (bool(fits) and scanned >= scan_cap and total > scanned)),
                "items": [{"id": i.get("id"), "downloads": i.get("downloads") or 0,
                           "created_at": i.get("created_at") or "",
                           "pipeline": i.get("pipeline") or "",
                           "license": i.get("license") or "",
                           "likes": i.get("likes") or 0} for i in window]})
        while len(items) < need and guard < 20:
            want = (need - len(items)) if not fits else min(100, max(size, 10), scan_cap - scanned)
            if want <= 0:
                break                       # разобрали потолок кандидатов за один запрос
            try:
                res = catalog.search(q=one("q", ""), pipeline=one("pipeline", "text-generation"),
                                     sort=one("sort", "downloads"), cursor=cursor,
                                     limit=min(1000, want), gguf_only=True, engine=engine)
            except Exception as exc:
                return self._json({"error": {"message": "Hugging Face: %s: %s"
                                             % (exc.__class__.__name__, exc), "code": 502}}, 502)
            part = res.get("items") or []
            cursor = res.get("next_cursor") or ""
            guard += 1
            if fits:
                items += fit_matches(part)   # фильтр ДО нарезки страницы
                scanned += len(part)
            else:
                items += part
            if not part:
                # Пустая страница: без фильтра движка это конец выдачи (как раньше).
                # С фильтром пост-фильтр engine_hint в catalog.search мог съесть
                # всю страницу (все позиции чужого движка) — при оставшемся курсоре
                # продолжаем скан; guard<20 и scan_cap держат бюджет запросов HF.
                if not cursor or not engine:
                    break
                continue
            if not cursor:
                break
        window = items[page * size:(page + 1) * size]
        out = {"page": page, "size": size,
               "has_next": len(items) > (page + 1) * size or bool(cursor),
               "items": [{"id": i.get("id"), "downloads": i.get("downloads") or 0,
                          "created_at": i.get("created_at") or "",
                          "pipeline": i.get("pipeline") or "",
                          "license": i.get("license") or "",
                          "likes": i.get("likes") or 0} for i in window]}
        if fits:
            out["scanned"] = scanned
            out["matched"] = len(items)
        return self._json(out)

    def api_catalog_annotate(self, body):
        """Разобрать пачку репозиториев: лучший квант под эту машину + вердикт."""
        obj = self._body_json(body)
        if obj is None:
            return self._json({"error": {"message": "bad json"}}, 400)
        repos = [r for r in (obj.get("repos") or []) if isinstance(r, str) and catalog.valid_repo(r)][:100]
        gi = machine_info()
        now = time.time()
        out = []
        todo = []
        for repo in repos:
            hit = _annot_cached(repo, now)
            if hit is not None:
                out.append(hit)
            else:
                todo.append(repo)

        # HF пускает 500 запросов за 5 минут: бюджет на разбор, чтобы не ловить 429
        spare = _hf_budget_left()
        if len(todo) > spare:
            for repo in todo[spare:]:
                out.append({"id": repo, "downloads": 0, "created_at": "", "verdict": "unknown",
                            "best": None, "quants": 0, "pipeline": "", "license": "", "gated": False,
                            "error": "лимит Hugging Face: 500 запросов за 5 минут"})
            todo = todo[:spare]

        out += _annotate_rows(todo, gi)
        return self._json({"items": out})

    def api_catalog_candidates(self, q):
        """Топ каталога (по загрузкам) с лучшим квантом под ЭТУ машину.

        Для каждого репозитория берётся его список файлов и считается тот же fit_hint,
        что и на странице модели: «влезает» = веса в VRAM или VRAM+RAM, «только mmap» =
        больше RAM (читается с диска), «не влезает» = не хватает даже с запасом.
        Лучший квант - самый крупный из тех, что влезают; если не влезает ни один,
        показывается самый маленький с пометкой mmap.
        """
        import concurrent.futures

        def one(name, dflt):
            return (q.get(name) or [dflt])[0]
        try:
            limit = min(50, max(1, int(one("limit", "8"))))
        except ValueError:
            limit = 8
        try:
            res = catalog.search(q=one("q", ""), pipeline=one("pipeline", "text-generation"),
                                 sort=one("sort", "downloads"), cursor=one("cursor", ""),
                                 limit=limit, gguf_only=True)
        except Exception as exc:
            return self._json({"error": {"message": "Hugging Face: %s: %s"
                                         % (exc.__class__.__name__, exc), "code": 502}}, 502)
        gi = machine_info()

        def annotate(item):
            row = {"id": item.get("id"), "downloads": item.get("downloads") or 0,
                   "likes": item.get("likes") or 0, "trending": item.get("trending") or 0,
                   "created_at": item.get("created_at") or "",
                   "last_modified": item.get("last_modified") or "",
                   "pipeline": item.get("pipeline") or "", "license": item.get("license") or "",
                   "gated": bool(item.get("gated")), "verdict": "none", "best": None,
                   "error": ""}
            try:
                d = catalog.detail(item["id"])
            except Exception as exc:
                row["error"] = "%s: %s" % (exc.__class__.__name__, exc)
                return row
            groups = d.get("groups") or []
            # приоритет: самый крупный, что целиком в VRAM; иначе самый крупный, что влезает
            # в VRAM+RAM; иначе самый маленький с пометкой «только mmap»
            verdict, best = _fit_verdict(groups, gi["vram_bytes"], gi["ram_bytes"],
                                         d.get("strata_pack_total") or 0)
            if best is not None:
                row["best"] = {"series": best["series"], "quant": best["quant"],
                               "size": best["total_size"], "fit": best["fit"]}
                row["verdict"] = verdict
            row["quants"] = len(groups)
            row["context_length"] = d.get("context_length") or 0
            return row

        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
            items = list(pool.map(annotate, res["items"]))
        return self._json({"items": items, "next_cursor": res.get("next_cursor", ""),
                           "machine": gi})

    def api_catalog_model(self, q):
        repo = (q.get("repo") or [""])[0]
        try:
            d = catalog.detail(repo)
        except ValueError as exc:
            return self._json({"error": {"message": str(exc)}}, 400)
        except Exception as exc:
            return self._json({"error": {"message": "Hugging Face: %s: %s"
                                         % (exc.__class__.__name__, exc), "code": 502}}, 502)
        gi = machine_info()
        # Strata-пак: бейджи влезания считаем по полному составу пака, а не по одному
        # dense-GGUF (иначе пак «влезает в VRAM» на машине, которая его не потянет)
        pack_total = d.get("strata_pack_total") or 0
        for g in d["groups"]:
            size = pack_total or g["total_size"]
            kv_est = catalog.kv_estimate(size)
            g["kv_est"] = kv_est
            g["fit"] = list(catalog.fit_hint(size, gi["vram_bytes"], gi["ram_bytes"], kv_est))
        d["machine"] = gi
        return self._json(d)

    def api_catalog_download(self, body):
        obj = self._body_json(body)
        if obj is None:
            return self._json({"error": {"message": "bad json"}}, 400)
        repo = obj.get("repo") or ""
        files = obj.get("files") or []
        # Компаньоны (tokenizer/*, PLE/MTP/mmproj GGUF, README): только по явному
        # companions=true ИЛИ если ВСЕ имена запроса каталог уже отдаёт в
        # other_files/aux-наборах detail(). Смешанный запрос требует явного флага.
        allow = bool(obj.get("companions"))
        if not allow and catalog.has_companion_files(files):
            try:
                allow = catalog.companions_listed(repo, files)
            except Exception:
                allow = False       # каталог недоступен: без явного флага не рискуем
        if allow and not obj.get("confirm"):
            return self._json({"error": {"message":
                                         "нужно явное подтверждение (confirm): скачивание компаньонов"}},
                              400)
        try:
            job = APP["downloads"].start(repo, files, allow_companions=allow)
        except ValueError as exc:
            return self._json({"error": {"message": str(exc)}}, 400)
        return self._json(job, 201)

    def api_catalog_cancel(self, body):
        obj = self._body_json(body) or {}
        return self._json({"ok": APP["downloads"].cancel(obj.get("id") or "")})

    def api_catalog_delete(self, body):
        obj = self._body_json(body)
        if obj is None or not obj.get("confirm"):
            return self._json({"error": {"message": "нужно явное подтверждение (confirm)"}}, 400)
        st = APP["state"]
        st.refresh_meta()                       # не доверяем устаревшему props
        res = catalog.delete_model_files(APP["conf"]["models_dir"], obj.get("paths") or [],
                                         st.active_path())
        dropped = 0
        if res["deleted"]:
            try:
                dropped = engine_settings.drop_model_profiles(
                    APP["conf"]["model_settings_file"], res["deleted"])
            except Exception:
                pass
        out = {"ok": not (res["blocked"] or res["errors"]),
               "deleted": res["deleted"], "freed_bytes": res["freed_bytes"],
               "dropped_model_settings": dropped,
               "blocked": res["blocked"], "errors": res["errors"]}
        if not out["ok"]:
            first = (res["blocked"] or res["errors"])[0]
            out["error"] = {"message": first["error"] + ": " + os.path.basename(first["path"])}
            return self._json(out, 409)
        return self._json(out)

    # ------------------------------------------------------------------ SSE handlers
    def stream_state(self):
        self._sse_head()
        client = Sse1(self)
        if not APP["bcast"].add(client):
            client.send(sse_format({"error": "too many clients"}))
            return
        try:
            client.send(sse_format(APP["state"].build()))    # первый кадр сразу
            while not client.dead:
                time.sleep(0.5)
        except Exception:
            pass
        finally:
            APP["bcast"].remove(client)

    def stream_logs(self, q):
        self._sse_head()
        after = int(q.get("after", ["0"])[0] or 0) if q.get("after") else 0
        instance = (q.get("instance") or [""])[0]
        cur = after
        last_ping = time.time()
        try:
            while True:
                d = APP["logs"].since(cur)
                if d["lines"] or (instance and d["instance_id"] != instance):
                    payload = dict(d)
                    payload["reset"] = payload["reset"] or (bool(instance) and d["instance_id"] != instance)
                    self.wfile.write(sse_format(payload))
                    self.wfile.flush()
                    cur = d["next"]
                    instance = d["instance_id"]
                    last_ping = time.time()
                elif time.time() - last_ping >= 1.0:
                    # SSE-комментарий держит соединение живым и заставляет браузер
                    # отдать уже отправленный кадр, даже если новых строк нет
                    self.wfile.write(b": ping\n\n")
                    self.wfile.flush()
                    last_ping = time.time()
                time.sleep(0.35)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass


class Publisher(threading.Thread):
    def __init__(self, state, bcast):
        threading.Thread.__init__(self, daemon=True)
        self.state, self.bcast = state, bcast

    def run(self):
        while True:
            try:
                if self.bcast.clients:
                    self.bcast.emit(sse_format(self.state.build()))
            except Exception as exc:
                warn_once("state", "snapshot: %s: %s" % (exc.__class__.__name__, exc))
            time.sleep(1.0)


# ----------------------------------------------------------------- persistence

def load_state(reqs):
    d = state_read(CONF["state_file"])
    with reqs.lock:
        reqs.cost = d.get("cost", {})
        reqs.t.update({k: float(v) for k, v in (d.get("totals") or {}).items() if isinstance(v, (int, float))})
        reqs.seq = int(d.get("seq", 0))
        if d.get("since"):
            reqs.started = float(d["since"])


def save_state(reqs):
    with reqs.lock:
        state_write(CONF["state_file"], {"cost": reqs.cost, "totals": reqs.t, "seq": reqs.seq,
                                         "since": reqs.started})


def server_start_time():
    """Аптайм llama-server - по времени создания процесса, если он виден."""
    try:
        import psutil
        for p in psutil.process_iter(["name", "create_time"]):
            try:
                if (p.info["name"] or "").lower().startswith("llama-server"):
                    return p.info["create_time"]
            except Exception:
                pass
    except Exception:
        pass
    return time.time()


def _make_httpd(args):
    """HTTP-сервер Slate. Занятый порт - понятная ошибка в stderr (уходит в
    slate.out через slate-run.bat) и выход с кодом 1, а не тихая смерть."""
    try:
        return ThreadingHTTPServer((args["listen_host"], args["listen_port"]), Handler)
    except OSError as exc:
        print("Slate: не удалось слушать %s:%s - %s. Порт занят другим процессом: "
              "освободите его или запустите с другим портом: python slate.py --port <номер>."
              % (args["listen_host"], args["listen_port"], exc), file=sys.stderr, flush=True)
        return None


def main(argv):
    args = dict(CONF)
    i = 1
    while i < len(argv):
        a = argv[i]
        if a in ("--port",) and i + 1 < len(argv):
            args["listen_port"] = int(argv[i + 1]); i += 2
        elif a in ("--upstream",) and i + 1 < len(argv):
            host, _, port = argv[i + 1].rpartition(":"); args["upstream_host"] = host or "127.0.0.1"
            args["upstream_port"] = int(port or 8082); i += 2
        elif a in ("--log-file",) and i + 1 < len(argv):
            args["log_file"] = argv[i + 1]; i += 2
        elif a in ("--models-dir",) and i + 1 < len(argv):
            args["models_dir"] = argv[i + 1]; i += 2
        elif a in ("--start-bat",) and i + 1 < len(argv):
            args["start_bat"] = argv[i + 1]; i += 2
        elif a in ("-h", "--help"):
            print("Использование: python slate.py [--port 8090] [--upstream 127.0.0.1:8082] [--log-file PATH]")
            return 0
        else:
            i += 1

    # Движок мог быть переключён: рабочий exe берём из start-engine.bat, а не из
    # умолчания bin/ — иначе после перезапуска панели выбор терялся бы.
    try:
        _bat_text, _bat_codec = engine_settings.read_bat_text(args["start_bat"])
        _bat_exe = engine_settings.bat_exe(_bat_text)
        if _bat_exe and os.path.isfile(_bat_exe):
            args["engine_exe"] = _bat_exe
    except Exception:
        pass

    metrics = Metrics(args)
    hw = Hardware()
    reqs = Requests()
    trans = Transcripts()
    logs = Logs(args["log_file"])
    state = State(args, metrics, hw, reqs)
    load_state(reqs)
    bcast = Broadcaster()
    # автозапуск внешнего провайдера Strata (если настроен)
    if PROVIDER_CFG.get("provider") == "strata" and PROVIDER_CFG.get("strata_autostart"):
        def _start_strata():
            try:
                prov = provider.Provider(cfg=PROVIDER_CFG)
                if not prov.health():
                    res = prov.start()
                    print("[slate] Strata autostart: %s" % res)
                else:
                    print("[slate] Strata already running, skip autostart")
            except Exception as e:
                print("[slate] Strata autostart failed: %s" % e)
        threading.Thread(target=_start_strata, daemon=True, name="strata-autostart").start()
    APP.update({"conf": args, "metrics": metrics, "hw": hw, "reqs": reqs, "logs": logs, "trans": trans,
                "state": state, "bcast": bcast, "proxy": Proxy(args, reqs, trans),
                "downloads": catalog.Downloads(args["models_dir"]),
                "save_state": lambda: save_state(reqs)})
    state.server_start = server_start_time()

    for target in (metrics.thread, hw.thread, logs.thread):
        threading.Thread(target=target, daemon=True).start()
    Publisher(state, bcast).start()

    httpd = _make_httpd(args)
    if httpd is None:
        return 1
    httpd.daemon_threads = True
    print("Slate: http://%s:%d/  ->  llama-server %s:%s   (лог: %s)"
          % (args["listen_host"], args["listen_port"], args["upstream_host"], args["upstream_port"], args["log_file"]),
          flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        save_state(reqs)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))








