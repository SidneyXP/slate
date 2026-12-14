# -*- coding: utf-8 -*-
"""Компоненты Slate: реестр, версии, проверка обновлений и установка.

Один устанавливаемый компонент за раз (глобальный лок): установки меняют bin/,
tools/strata, runtime/python и пакеты, поэтому движок на это время останавливается,
а load_model в slate.py отвечает 409 «идёт установка компонента».

Сеть — только urllib с таймаутами. Pinned-артефакты всегда сверяются по SHA256 из
installer/pins.json; для latest берётся digest ассета GitHub, а если GitHub его не
отдал — job явно предупреждает, что целостность не проверена (confirm уже получен).
"""
import concurrent.futures
import hashlib
import importlib.metadata
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import tarfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile

import slate_engines as engines
import slate_platform
import slate_provider as provider
import slate_update as updater

AGENT = "Slate-Components/1.0"
CACHE_TTL = 3600.0            # час: реже дёргаем GitHub/PyPI
HTTP_TIMEOUT = 8
DOWNLOAD_TIMEOUT = 120

HOME = os.environ.get("SLATE_HOME") or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# Реестр компонентов. engine=True: установка останавливает движок и блокирует load_model.
# Движки берутся из реестра slate_engines (id/название/описание — один источник
# правды); остальные компоненты — Python, пакеты, само Slate и CUDA.
# CUDA — компонент Windows-сборки: Metal/CPU работает без отдельного runtime, а
# строка-примечание добавляется в list_components (id "platform", без установки).
_COMPONENTS_ALL = ([{"id": e["id"], "title": e["title"], "desc": e["desc"],
                     "engine": True, "kind": "runtime"} for e in engines.ENGINES]
                   + [
    {"id": "python", "title": "Python", "desc": "рантайм Slate и движка",
     "engine": False, "kind": "runtime"},
    {"id": "packages", "title": "Пакеты Python",
     "desc": "pystray · Pillow · psutil · nvidia-ml-py",
     "engine": False, "kind": "packages"},
    {"id": "slate", "title": "Slate", "desc": "панель и сервер",
     "engine": False, "kind": "self"},
    {"id": "cuda", "title": "CUDA (runtime llama.cpp)",
     "desc": "cudart/cublas DLL для GPU-оффлоада; без них llama.cpp работает в CPU-режиме",
     "engine": True, "kind": "runtime"},
])


def _build_registry():
    """(components, by_id, engine_ids) для текущей платформы: CUDA только Windows."""
    comps = [c for c in _COMPONENTS_ALL
             if c["id"] != "cuda" or slate_platform.is_windows()]
    return comps, {c["id"]: c for c in comps}, {c["id"] for c in comps if c["engine"]}


COMPONENTS, BY_ID, ENGINE_COMPONENTS = _build_registry()


def set_platform(name=""):
    """Переопределить платформу (тесты): реестр и CUDA-строка пересобираются."""
    global COMPONENTS, BY_ID, ENGINE_COMPONENTS
    slate_platform.set_platform(name)
    COMPONENTS, BY_ID, ENGINE_COMPONENTS = _build_registry()


def platform():
    return slate_platform.platform_name()

PACKAGES = [
    {"name": "pystray", "dist": "pystray"},
    {"name": "Pillow", "dist": "Pillow"},
    {"name": "psutil", "dist": "psutil"},
    {"name": "nvidia-ml-py", "dist": "nvidia-ml-py"},
]

# Встроенное зеркало installer/pins.json: нужно, если pins.json не доехал до машины
# (dev-запуск, частичная установка). Обновлять вместе с installer/pins.json —
# сверяет tests/test_components.py.
FALLBACK_PINS = {
    "prism": {
        "version": "prism-b12368-cefef7c",
        "repo": "PrismML-Eng/llama.cpp",
        "cuda": "13.3",
        "artifacts": [
            {"file": "llama-prism-b12368-cefef7c-bin-win-cuda-13.3-x64.zip",
             "url": "https://github.com/PrismML-Eng/llama.cpp/releases/download/prism-b12368-cefef7c/llama-prism-b12368-cefef7c-bin-win-cuda-13.3-x64.zip",
             "sha256": "af5faf2aa4aa70be05882c9dd90d915730688ca4f4268c7d3374284eebe3068b",
             "extract": "bin/"},
            {"file": "cudart-llama-bin-win-cuda-13.3-x64.zip",
             "url": "https://github.com/PrismML-Eng/llama.cpp/releases/download/prism-b12368-cefef7c/cudart-llama-bin-win-cuda-13.3-x64.zip",
             "sha256": "1462a050eb4c684921ba51dcc4cc488a036674c3e73e9945ee705b854808d03e",
             "extract": "bin/"},
            {"file": "llama-prism-b12368-cefef7c-bin-win-cpu-x64.zip",
             "url": "https://github.com/PrismML-Eng/llama.cpp/releases/download/prism-b12368-cefef7c/llama-prism-b12368-cefef7c-bin-win-cpu-x64.zip",
             "sha256": "5d2ce39f4c14c3f14a4a30450e268e1e72c199631c5fbc1dc5456c1bc270a363",
             "extract": "bin/", "cpu_fallback": True},
        ],
    },
    "upstream": {
        # Второй движок: официальная сборка ggml-org в engines/upstream/.
        # Общие CUDA DLL (cudart*/cublas*) — в bin/, у рабочего слота.
        "version": "b13265",
        "repo": "ggml-org/llama.cpp",
        "cuda": "13.5",
        "artifacts": [
            {"file": "llama-b13265-bin-win-cuda-13.5-x64.zip",
             "url": "https://github.com/ggml-org/llama.cpp/releases/download/b13265/llama-b13265-bin-win-cuda-13.5-x64.zip",
             "sha256": "40bc3d02aaeefdfea28813930a98a564dc51f85fad57c2a1e48f01f76b4e701e",
             "extract": "engines/upstream/"},
            {"file": "llama-b13265-bin-win-cpu-x64.zip",
             "url": "https://github.com/ggml-org/llama.cpp/releases/download/b13265/llama-b13265-bin-win-cpu-x64.zip",
             "sha256": "58d46465abd3ba50f500fceeabefdee5f522251c2eb517ea2fb0c16a45bde392",
             "extract": "engines/upstream/", "cpu_fallback": True},
        ],
    },
    "python": {
        "version": "3.13.18+20261211",
        "artifacts": [{
            "file": "cpython-3.13.18+20261211-x86_64-pc-windows-msvc-install_only.tar.gz",
            "url": "https://github.com/astral-sh/python-build-standalone/releases/download/20261211/cpython-3.13.18%2B20261211-x86_64-pc-windows-msvc-install_only.tar.gz",
            "sha256": "b2beeb6595d743546592a04c476f80b0f840073c04f281993b07499f7c80fa9e",
            "extract": "runtime/python/",
        }],
    },
    "strata": {
        # Опубликованный Windows-ассет (v0.2.30) — self-contained бандл: внутри
        # свой python/ и вход bin\strata.cmd; README.txt/BUNDLE.json называют его
        # терминальной поставкой. Ассета с именем strata-terminal-*.zip в релизе
        # нет (404), поэтому пин — на реальные байты; установщик принимает
        # bin\strata.cmd (см. slate_provider.find_bundle_entry).
        "version": "0.2.30",
        "engine": "0.1.79",
        "repo": "Niko1221/Strata",
        "optional": True,
        "artifacts": [{
            "file": "strata-control-0.1.79-windows-x86_64.zip",
            "url": "https://github.com/Niko1221/Strata/releases/download/v0.2.30/strata-control-0.1.79-windows-x86_64.zip",
            "sha256": "4030f65db047f78a5eb07c308122b5744243692dd8a9a1df17ef3735d90ea4a5",
            "extract": "tools/strata/",
        }],
    },
}

_GH_LLAMA = "https://api.github.com/repos/ggml-org/llama.cpp/releases/latest"


# Миграция ключей пинов: старый компонент «llama» — это сборка PrismML в bin/.
# Ключ переименован в «prism» без перекачивания: старый пин читается как новый.
LEGACY_PINS = {"llama": "prism", "llama-upstream": "upstream"}


def _pin_repo(pin_key, home=None, default="ggml-org/llama.cpp"):
    """GitHub-репозиторий сборок из пина ('' в пине -> default)."""
    repo = ""
    try:
        repo = str((pins_for(pin_key, home) or {}).get("repo") or "")
    except Exception:
        repo = ""
    repo = repo or str((FALLBACK_PINS.get(pin_key) or {}).get("repo") or "") or default
    return repo.strip().strip("/") or default


def llama_repo(home=None):
    """GitHub-репозиторий сборок llama.cpp из пина: форк PrismML, иначе upstream.

    Только форк читает PQ2_0/PTQ1_0 (Ternary-Bonsai), поэтому «latest» обязан
    приходить из того же репозитория, что и пин: иначе обновление поставило бы
    upstream-сборку, которая такие модели не грузит.
    """
    return _pin_repo("prism", home, "ggml-org/llama.cpp")


def upstream_repo(home=None):
    """Репозиторий второй сборки: официальный upstream ggml-org."""
    return _pin_repo("upstream", home, "ggml-org/llama.cpp")


def _llama_release_urls(home=None, repo=None):
    """(releases/latest, releases?per_page=30) для репозитория из пина."""
    base = "https://api.github.com/repos/%s/releases" % (repo or llama_repo(home))
    return base + "/latest", base + "?per_page=30"

_GH_STRATA = "https://api.github.com/repos/Niko1221/Strata/releases/latest"
_GH_PYTHON = "https://api.github.com/repos/astral-sh/python-build-standalone/releases/latest"
_GH_SLATE = "https://api.github.com/repos/SidneyXP/slate/releases/latest"
_GH_SLATE_TAGS = "https://api.github.com/repos/SidneyXP/slate/tags"
_GH_SLATE_ZIPBALL = "https://api.github.com/repos/SidneyXP/slate/zipball/%s"
_PYPI = "https://pypi.org/pypi/%s/json"

# ---------------------------------------------------------------- состояние jobs

JOBS = {}                       # id -> {id,status,progress,message,log,kind,component,target}
_INSTALL_LOCK = threading.Lock()
_CHECK_LOCK = threading.Lock()
_ACTIVE = {"install": "", "check": ""}
_HOOKS = {}
_LOG_KEEP = 200
# Самообновление Slate: панель уже перезапускается (см. start_self_update).
_RESTARTING = {"value": False, "mode": "", "since": 0.0}


class SlateUpdateError(RuntimeError):
    """Понятная ошибка самообновления (код уходит в HTTP-ответ)."""

    def __init__(self, message, code=400):
        RuntimeError.__init__(self, message)
        self.code = int(code)


def set_home(path):
    global HOME
    HOME = str(path or HOME)


def get_hooks():
    return _HOOKS


def set_hooks(**kw):
    """Связь с slate.py без циклического импорта: движок стопаем его же кодом."""
    _HOOKS.update(kw)


def _new_job(kind, component="", target=""):
    jid = "%s_%d" % (kind, int(time.time() * 1000))
    n = 1
    while jid in JOBS:
        jid = "%s_%d_%d" % (kind, int(time.time() * 1000), n)
        n += 1
    job = {"id": jid, "status": "running", "progress": 0, "message": "",
           "log": [], "kind": kind, "component": component, "target": target}
    JOBS[jid] = job
    _trim_jobs()
    return job


def _trim_jobs():
    if len(JOBS) <= 100:
        return
    done = [(float(j.get("finished_at") or j.get("started_at") or 0), k) for k, j in JOBS.items()
            if j.get("status") in ("done", "failed")]
    for _ts, key in sorted(done)[:max(0, len(JOBS) - 80)]:
        JOBS.pop(key, None)


def _log(job, message):
    lines = job.setdefault("log", [])
    lines.append(str(message))
    if len(lines) > _LOG_KEEP:
        del lines[:len(lines) - _LOG_KEEP]


def _set_job(job, progress=None, message=None, status=None, error=None):
    if progress is not None:
        job["progress"] = max(0, min(100, int(progress)))
    if message:
        job["message"] = str(message)
        _log(job, message)
    if status:
        job["status"] = status
        if status in ("done", "failed"):
            job["finished_at"] = time.time()
    if error is not None:
        job["error"] = str(error)


def _job_cb(job):
    def cb(progress, message):
        _set_job(job, progress=progress, message=message)
    return cb


def _active_install_job():
    jid = _ACTIVE.get("install") or ""
    job = JOBS.get(jid) if jid else None
    if job and job.get("status") == "running":
        return job
    for job in list(JOBS.values()):
        if job.get("status") == "running" and job.get("kind") == "install":
            return job
    return None


def engine_job_running():
    """Идёт установка компонента движка? load_model в это время обязан ответить 409."""
    job = _active_install_job()
    if job and job.get("component") in ENGINE_COMPONENTS:
        return job
    for job in list(JOBS.values()):
        if (job.get("status") == "running" and job.get("kind") == "install"
                and job.get("component") in ENGINE_COMPONENTS):
            return job
    return None


def _job_summary(job):
    if not job:
        return None
    return {k: job.get(k) for k in ("id", "status", "progress", "message",
                                    "component", "target", "error")}


# ---------------------------------------------------------------- пины

def pins(home=None):
    """Пины из HOME/installer/pins.json (или HOME/pins.json) поверх встроенных."""
    home = home or HOME
    raw = {}
    for rel in (("installer", "pins.json"), ("pins.json",)):
        path = os.path.join(home, *rel)
        try:
            with open(path, encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, ValueError):
            continue
        if isinstance(data, dict) and data:
            raw = data
            break
    for old, new in LEGACY_PINS.items():
        if old in raw and new not in raw:
            raw[new] = raw[old]
    out = {}
    for comp, fallback in FALLBACK_PINS.items():
        merged = dict(fallback)
        got = raw.get(comp)
        if isinstance(got, dict):
            merged.update(got)
        if not merged.get("artifacts"):
            merged["artifacts"] = [dict(a) for a in fallback["artifacts"]]
        out[comp] = merged
    return out


def pins_for(comp, home=None):
    return pins(home).get(comp) or {}


# ---------------------------------------------------------------- версии

_B_RE = re.compile(r"^b(\d{3,})$", re.I)
# Тег форка PrismML: «prism-b12368-cefef7c» — номер сборки upsteam + commit.
_PRISM_TAG_RE = re.compile(r"^prism-(b\d{3,})(?:-[0-9a-f]{6,})?$", re.I)
_SEMVER_RE = re.compile(r"^v?(\d+)(?:\.(\d+))?(?:\.(\d+))?(?:\.(\d+))?(?:\+([0-9A-Za-z.\-]+))?$")
_PY_VER_RE = re.compile(r"Python\s+(\d+\.\d+\.\d+)", re.I)


def parse_version(value):
    """'b13146' -> ('llama', 13146); 'prism-b12368-cefef7c' -> ('llama', 12368);
    '3.13.18+20261211' -> ('semver', (...), build)."""
    s = str(value or "").strip()
    m = _B_RE.match(s)
    if m:
        return ("llama", int(m.group(1)), "")
    m = _PRISM_TAG_RE.match(s)
    if m:
        return ("llama", int(m.group(1)[1:]), "")
    m = _SEMVER_RE.match(s)
    if m:
        nums = tuple(int(part or 0) for part in m.groups()[:4])
        return ("semver", nums, m.group(5) or "")
    return None


def compare_versions(a, b):
    """-1/0/1 или None, если версии несравнимы. Сборка (+20261211) сравнивается,
    когда она есть с обеих сторон: `python --version` её не печатает, и без этого
    установленный 3.13.18 вечно выглядел бы старее пина 3.13.18+20261211."""
    pa, pb = parse_version(a), parse_version(b)
    if not pa or not pb or pa[0] != pb[0]:
        if str(a or "").strip().lower() == str(b or "").strip().lower():
            return 0
        return None
    if pa[1] != pb[1]:
        return -1 if pa[1] < pb[1] else 1
    if pa[2] and pb[2]:
        return -1 if pa[2] < pb[2] else (1 if pa[2] > pb[2] else 0)
    return 0


def is_newer(candidate, current):
    c = compare_versions(candidate, current)
    return c is not None and c > 0


def component_status(version, pinned="", latest="", installed=True):
    """missing/installed/update-available/up-to-date по версиям (latest важнее пина)."""
    if not installed:
        return "missing"
    if latest:
        c = compare_versions(latest, version)
        if c is not None:
            return "update-available" if c > 0 else "up-to-date"
    if pinned and is_newer(pinned, version):
        return "update-available"
    return "installed"


# ---------------------------------------------------------------- кэш проверок

def cache_path(home=None):
    return os.path.join(home or HOME, "monitor", "components-state.json")


def load_cache(home=None):
    try:
        with open(cache_path(home), encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return {"latest": {}}
    if not isinstance(data, dict):
        return {"latest": {}}
    if not isinstance(data.get("latest"), dict):
        data["latest"] = {}
    return data


def save_cache(state, home=None):
    path = cache_path(home)
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(state, fh, ensure_ascii=False, indent=1)
        os.replace(tmp, path)
    except OSError:
        pass


def cached_latest(comp, home=None, fresh=True):
    entry = (load_cache(home).get("latest") or {}).get(comp) or {}
    if not isinstance(entry, dict):
        return {}
    if fresh and time.time() - float(entry.get("checked_at") or 0) > CACHE_TTL:
        return {}
    return entry


# ---------------------------------------------------------------- пробы installed

def _cmd(args, timeout=10, env=None):
    """(returncode, stdout+stderr) без исключений на таймауте/отсутствии файла."""
    try:
        cp = subprocess.run(args, capture_output=True, timeout=timeout, env=env)
    except Exception as exc:
        return -1, "%s: %s" % (exc.__class__.__name__, exc)
    out = cp.stdout or b""
    err = cp.stderr or b""
    if isinstance(out, str) or isinstance(err, str):
        text = str(out) + str(err)
    else:
        text = (out + err).decode("utf-8", "replace")
    return int(cp.returncode or 0), text


def _llama_version(exe):
    rc, text = _cmd([exe, "--version"], 10)
    m = re.search(r"\bb(\d{3,})\b", text, re.I)
    if m:
        return "b" + m.group(1)
    m = re.search(r"\bbuild\s+(\d{3,})\b", text, re.I)
    if m:
        return "b" + m.group(1)
    m = re.search(r"version[:\s]+(\d{4,})", text, re.I)
    if m:
        return "b" + m.group(1)
    return ""


def probe_llama(home=None):
    home = home or HOME
    exe = slate_platform.llama_server_path(home)
    if not os.path.isfile(exe):
        return {"installed": False, "version": "", "exe": exe}
    return {"installed": True, "version": _llama_version(exe), "exe": exe}


def probe_engine(engine_id, home=None):
    """Проба движка из реестра: {installed, version, exe, dir}."""
    home = home or HOME
    eng = engines.get(engine_id)
    if not eng:
        return {"installed": False, "version": "", "exe": "", "dir": ""}
    exe = engines.find_exe(eng, home)
    version = _llama_version(exe) if exe and eng.get("flavor") != "strata" else ""
    return {"installed": bool(exe), "version": version, "exe": exe,
            "dir": engines.dir_path(eng, home)}


def _pin_version_matches(pinned, got):
    """Совпадает ли версия сборки с пином (True/False/None — сравнить нельзя).

    Пин llama.cpp — «prism-b12368-cefef7c», а `--version` печатает «b12368»:
    установленный токен входит в версию пина — это та же сборка.
    """
    pin = str(pinned or "").strip().lower()
    cur = str(got or "").strip().lower()
    if not pin or not cur:
        return None
    if pin == cur:
        return True
    return cur in pin


def engine_install_state(engine_id, home=None):
    """Состояние движка против пина: установлен ли и та ли это сборка.

    «Установлен» для предложения при загрузке (engine_offer) — только ok:
    любой чужой exe в bin/ нужной сборкой не считается. matches_pin None —
    версию не прочитать (не врём ни в ту, ни в другую сторону).
    """
    home = home or HOME
    eng = engines.get(engine_id)
    if not eng:
        return {"installed": False, "version": "", "pinned": "", "matches_pin": None,
                "ok": False, "exe": "", "dir": ""}
    if eng.get("flavor") == "strata":
        probe = probe_strata(home)
    else:
        probe = probe_engine(engine_id, home)
    version = str(probe.get("version") or "")
    pinned = str(pins_for(engine_id, home).get("version") or "")
    matches = _pin_version_matches(pinned, version)
    return {"installed": bool(probe.get("installed")), "version": version,
            "pinned": pinned, "matches_pin": matches,
            "ok": bool(probe.get("installed")) and matches is True,
            "exe": str(probe.get("exe") or ""),
            "dir": str(probe.get("dir") or engines.dir_path(eng, home))}


def active_engine_id(home=None):
    """Движок из текущей конфигурации сервера (hook из slate.py).

    Без hook (CLI/тесты без slate) активного движка нет: «активность» — это
    ссылка конфигурации, а не догадка по установленным файлам.
    """
    hook = _HOOKS.get("active_engine")
    if hook:
        try:
            return str(hook() or "").strip()
        except Exception:
            return ""
    return ""


_CUDART_DLL_RE = re.compile(r"^cudart64_(\d+)\.dll$", re.I)
_CUDA_DLL_RE = re.compile(r"^(?:cudart|cublas)[^\\/]*\.dll$", re.I)
_CUDA_VER_RE = re.compile(r"(\d+\.\d+(?:\.\d+)?)")


def _file_version_info(path):
    """Версия DLL из ресурса Windows (stdlib ctypes). {} — если недоступна.

    Возвращает то, что реально лежит в ресурсе: file_version (fixed «a.b.c.d»),
    file_version_string, product_version, file_description, product_name.
    """
    if os.name != "nt":
        return {}
    try:
        import ctypes
        from ctypes import wintypes
    except Exception:
        return {}
    try:
        api = ctypes.WinDLL("version")
        api.GetFileVersionInfoSizeW.argtypes = [wintypes.LPCWSTR,
                                                ctypes.POINTER(wintypes.DWORD)]
        api.GetFileVersionInfoSizeW.restype = wintypes.DWORD
        api.GetFileVersionInfoW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD,
                                            wintypes.DWORD, ctypes.c_void_p]
        api.GetFileVersionInfoW.restype = wintypes.BOOL
        api.VerQueryValueW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR,
                                       ctypes.POINTER(ctypes.c_void_p),
                                       ctypes.POINTER(wintypes.UINT)]
        api.VerQueryValueW.restype = wintypes.BOOL
        size = int(api.GetFileVersionInfoSizeW(str(path), None) or 0)
        if not size:
            return {}
        buf = ctypes.create_string_buffer(size)
        if not api.GetFileVersionInfoW(str(path), 0, size, buf):
            return {}
        ptr = ctypes.c_void_p()
        ln = wintypes.UINT()
        out = {}
        if api.VerQueryValueW(buf, "\\", ctypes.byref(ptr), ctypes.byref(ln)):
            raw = ctypes.string_at(ptr, ln.value)
            if len(raw) >= 16:
                ms, ls = struct.unpack_from("<II", raw, 8)
                out["file_version"] = "%d.%d.%d.%d" % (ms >> 16, ms & 0xFFFF,
                                                       ls >> 16, ls & 0xFFFF)
        if api.VerQueryValueW(buf, "\\VarFileInfo\\Translation",
                              ctypes.byref(ptr), ctypes.byref(ln)):
            raw = ctypes.string_at(ptr, ln.value)
            if len(raw) >= 4:
                lang, codepage = struct.unpack_from("<HH", raw, 0)
                for key, name in (("file_version_string", "FileVersion"),
                                  ("product_version", "ProductVersion"),
                                  ("file_description", "FileDescription"),
                                  ("product_name", "ProductName")):
                    query = "\\StringFileInfo\\%04x%04x\\%s" % (lang, codepage, name)
                    if api.VerQueryValueW(buf, query, ctypes.byref(ptr), ctypes.byref(ln)):
                        out[key] = ctypes.wstring_at(ptr, ln.value).rstrip("\x00").strip()
        return out
    except Exception:
        return {}


def _cuda_version_from_info(info, major):
    """Полная версия CUDA из version info DLL ("" если нет версии с мажором major).

    У NVIDIA в строках ресурса лежит «NVIDIA CUDA Runtime, Version 13.5.37», а
    fixed file version — внутренний билд (6.14.x). Поэтому сначала строки, а
    fixed берём лишь когда его мажор совпадает с мажором имени DLL.
    """
    if not major:
        return ""
    for key in ("file_description", "product_name", "product_version",
                "file_version_string"):
        for m in _CUDA_VER_RE.finditer(str((info or {}).get(key) or "")):
            if int(m.group(1).split(".")[0]) == int(major):
                return m.group(1)
    for m in _CUDA_VER_RE.finditer(str((info or {}).get("file_version") or "")):
        if int(m.group(1).split(".")[0]) == int(major):
            return m.group(1)
    return ""


def cuda_dlls(home=None):
    """cudart64_<major>.dll в bin/: [(имя, major)] по убыванию мажора."""
    bin_dir = os.path.join(home or HOME, "bin")
    try:
        names = os.listdir(bin_dir)
    except OSError:
        return []
    found = []
    for name in names:
        m = _CUDART_DLL_RE.match(name)
        if m:
            found.append((name, int(m.group(1))))
    found.sort(key=lambda x: (-x[1], x[0].lower()))
    return found


def probe_cuda(home=None):
    """Установленный CUDA runtime llama.cpp: cudart DLL в bin/ и версия из ресурса."""
    home = home or HOME
    bin_dir = os.path.join(home, "bin")
    dlls = cuda_dlls(home)
    if not dlls:
        return {"installed": False, "version": "", "dll": "", "major": 0,
                "dlls": [], "bin": bin_dir}
    name, major = dlls[0]
    path = os.path.join(bin_dir, name)
    version = _cuda_version_from_info(_file_version_info(path), major)
    return {"installed": True, "version": version or ("%d.x" % major),
            "dll": path, "major": major, "dlls": sorted(n for n, _m in dlls),
            "bin": bin_dir}


def probe_strata(home=None):
    home = home or HOME
    cfg = {}
    try:
        cfg = provider.load(provider.config_path(os.path.join(home, "monitor")))
    except Exception:
        cfg = {}
    try:
        exe = provider.find_exe(cfg, home=home)
    except TypeError:                      # старый slate_provider без home
        exe = provider.find_exe(cfg)
    if not exe:
        return {"installed": False, "version": "", "exe": "", "source": ""}
    version, source = "", ""
    marker = os.path.join(home, "tools", "strata", "version.json")
    try:
        with open(marker, encoding="utf-8") as fh:
            version = str((json.load(fh) or {}).get("version") or "")
            source = "marker" if version else ""
    except (OSError, ValueError):
        pass
    if not version:
        version = str(pins_for("strata", home).get("version") or "")
        source = "pin" if version else ""
    return {"installed": True, "version": version, "exe": exe, "source": source}


def _read_python_path(home):
    try:
        with open(os.path.join(home, "python.path"), encoding="utf-8") as fh:
            return fh.read().strip().splitlines()[0].strip().strip('"')
    except (OSError, IndexError):
        return ""


def python_candidates(home=None):
    home = home or HOME
    out = []
    path = _read_python_path(home)
    if path:
        out.append(path)
    out.append(os.path.join(home, "runtime", "python", *slate_platform.python_exe_rel()))
    out.append(sys.executable)
    seen, uniq = set(), []
    for p in out:
        key = os.path.normcase(os.path.abspath(p)) if p else ""
        if p and key not in seen:
            seen.add(key)
            uniq.append(p)
    return uniq


def probe_python(home=None):
    home = home or HOME
    for exe in python_candidates(home):
        if not exe or not os.path.isfile(exe):
            continue
        _rc, text = _cmd([exe, "--version"], 10)
        m = _PY_VER_RE.search(text or "")
        return {"installed": True, "version": m.group(1) if m else "", "exe": exe}
    return {"installed": False, "version": "", "exe": ""}


def _pkg_version(dist):
    try:
        return importlib.metadata.version(dist)
    except importlib.metadata.PackageNotFoundError:
        return ""
    except Exception:
        return ""


def probe_packages(home=None):
    rows = []
    for p in PACKAGES:
        rows.append({"name": p["name"], "dist": p["dist"], "installed": _pkg_version(p["dist"])})
    count = sum(1 for r in rows if r["installed"])
    return {"installed": count > 0, "count": count, "total": len(rows), "packages": rows}


def probe_slate(home=None):
    home = home or HOME
    if os.path.exists(os.path.join(home, ".git")):
        rc, text = _cmd(["git", "-C", home, "rev-parse", "--short", "HEAD"], 10)
        sha = (text or "").strip().splitlines()[0].strip() if rc == 0 and text.strip() else ""
        return {"installed": True, "version": ("git " + sha) if sha else "git"}
    return {"installed": True, "version": "zip"}


# ---------------------------------------------------------------- самообновление Slate

def install_type(home=None):
    """git-режим при наличии HOME/.git (каталог или файл linked worktree), иначе zip."""
    home = home or HOME
    return "git" if os.path.exists(os.path.join(home, ".git")) else "zip"


def _git(args, home=None, timeout=30):
    """git в HOME без интерактивных запросов пароля (detached-панель не должна висеть)."""
    home = home or HOME
    env = dict(os.environ)
    env["GIT_TERMINAL_PROMPT"] = "0"
    env.pop("GIT_ASKPASS", None)
    return _cmd(["git", "-C", home] + [str(a) for a in args], timeout, env=env)


def _git_tail(text, limit=3):
    lines = [x.strip() for x in str(text or "").strip().splitlines() if x.strip()]
    return "\n".join(lines[-limit:]) or "без вывода"


def _git_branch(home):
    rc, text = _git(["rev-parse", "--abbrev-ref", "HEAD"], home)
    branch = (text or "").strip().splitlines()[0].strip() if rc == 0 and (text or "").strip() else ""
    return branch


def _git_short(sha):
    return str(sha or "").strip()[:7]


def _git_counts(home, branch, local, remote):
    """(ahead, behind) по rev-list после fetch; None, если git не смог."""
    rc, text = _git(["rev-list", "--left-right", "--count",
                     "HEAD...origin/" + branch], home)
    if rc == 0 and text.strip():
        parts = text.split()
        if len(parts) >= 2 and parts[0].isdigit() and parts[1].isdigit():
            return int(parts[0]), int(parts[1])
    if local and remote:
        # fallback без rev-list: знаем только «сдвинулись ли» и в какую сторону
        return (0, 1) if local != remote else (0, 0)
    return None


def slate_check_git(home=None):
    """Проверка git-установки: ветка, SHA, dirty, ls-remote, fetch + ahead/behind."""
    home = home or HOME
    out = {"mode": "git", "status": "unknown", "error": "", "warning": "",
           "branch": "", "installed": "", "installed_short": "", "remote": "",
           "remote_short": "", "ahead": 0, "behind": 0, "dirty": False,
           "version": "", "upstream": ""}
    branch = _git_branch(home)
    if not branch or branch == "HEAD":
        out["error"] = ("не удалось определить текущую ветку git (detached HEAD?): "
                        "обновление доступно только из ветки")
        return out
    out["branch"] = branch
    out["upstream"] = "origin/" + branch
    rc, head = _git(["rev-parse", "HEAD"], home)
    if rc != 0 or not head.strip():
        out["error"] = "git rev-parse HEAD: " + _git_tail(head)
        return out
    out["installed"] = head.strip().splitlines()[0].strip()
    out["installed_short"] = _git_short(out["installed"])
    rc, status = _git(["status", "--porcelain"], home)
    if rc != 0:
        out["error"] = "git status: " + _git_tail(status)
        return out
    out["dirty"] = bool(status.strip())
    if out["dirty"]:
        out["warning"] = ("есть незакоммиченные изменения: обновление запрещено, "
                          "пока рабочее дерево не станет чистым")
    rc, remote = _git(["ls-remote", "origin", "refs/heads/" + branch], home, timeout=30)
    if rc != 0 or not remote.strip():
        out["error"] = "git ls-remote origin: " + _git_tail(remote)
        return out
    out["remote"] = remote.strip().splitlines()[0].split()[0].strip()
    out["remote_short"] = _git_short(out["remote"])
    rc, _txt = _git(["fetch", "--quiet", "origin", branch], home, timeout=60)
    counts = None
    if rc == 0:
        counts = _git_counts(home, branch, out["installed"], out["remote"])
    else:
        out["warning"] = ("не удалось обновить ссылки (git fetch): ahead/behind "
                          "по ls-remote")
        counts = ((0, 1) if out["installed"] != out["remote"] else (0, 0))
    if counts is None:
        out["error"] = "git rev-list: не удалось посчитать ahead/behind"
        return out
    out["ahead"], out["behind"] = counts
    if out["ahead"] > 0:
        out["status"] = "diverged"
        out["error"] = ("локальная ветка %s разошлась с origin/%s (впереди на %d): "
                        "автообновление только fast-forward" % (branch, branch, out["ahead"]))
        return out
    if out["dirty"]:
        out["status"] = "dirty"
        out["version"] = out["remote_short"]
        return out
    if out["behind"] > 0:
        out["status"] = "update-available"
        out["version"] = out["remote_short"]
        return out
    out["status"] = "up-to-date"
    return out


def _get_json_soft(url):
    """JSON или None на 404 (нет релизов/тегов — это не ошибка сети)."""
    try:
        return _get_json(url)
    except RuntimeError as exc:
        if "HTTP 404" in str(exc):
            return None
        raise


def _release_version(rel):
    return str((rel or {}).get("tag_name") or "").strip().lstrip("vV")


def _slate_zip_source():
    """(version, zipball, digest, error): release/latest -> tags -> «релизов нет»."""
    rel = _get_json_soft(_GH_SLATE)
    if isinstance(rel, dict) and rel.get("tag_name"):
        version = _release_version(rel)
        zipball = str(rel.get("zipball_url") or "").strip() or (_GH_SLATE_ZIPBALL % version)
        return version, zipball, "", ""
    tags = _get_json_soft(_GH_SLATE_TAGS)
    if isinstance(tags, list):
        for tag in tags:
            if isinstance(tag, dict) and tag.get("name"):
                version = str(tag["name"]).strip().lstrip("vV")
                zipball = str(tag.get("zipball_url") or "").strip() or (_GH_SLATE_ZIPBALL % tag["name"])
                return version, zipball, "", ""
    return "", "", "", "релизов нет: у SidneyXP/slate нет ни релизов, ни тегов"


def _installed_zip_tag(home):
    rec = read_update_backup(home)
    if rec.get("mode") == "zip":
        return str(rec.get("tag") or "")
    return ""


def slate_check_zip(home=None):
    """Проверка zip-установки: releases/latest -> tags -> unknown (мягко)."""
    home = home or HOME
    out = {"mode": "zip", "status": "unknown", "error": "", "warning": "",
           "branch": "", "installed": _installed_zip_tag(home), "installed_short": "",
           "remote": "", "remote_short": "", "ahead": 0, "behind": 0, "dirty": False,
           "version": "", "upstream": "", "zipball": "", "sha256": ""}
    try:
        version, zipball, digest, error = _slate_zip_source()
    except Exception as exc:
        out["error"] = "не удалось проверить релизы Slate: %s" % exc
        return out
    if error:
        out["error"] = error
        return out
    out.update({"version": version, "zipball": zipball, "sha256": digest})
    if out["installed"] and out["installed"] == version:
        out["status"] = "up-to-date"
    else:
        out["status"] = "update-available"
    return out


def slate_check(home=None):
    """Проверка обновления Slate: git-режим или zip-режим."""
    home = home or HOME
    if install_type(home) == "git":
        return slate_check_git(home)
    return slate_check_zip(home)


# ---------------------------------------------------------------- latest (сеть)

def _get_json(url):
    req = urllib.request.Request(url, headers={
        "User-Agent": AGENT, "Accept": "application/vnd.github+json, application/json"})
    try:
        with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT) as resp:
            raw = resp.read()
        return json.loads(raw.decode("utf-8", "replace"))
    except urllib.error.HTTPError as exc:
        if exc.code in (403, 429):
            raise RuntimeError("сервис ограничил частоту запросов (rate limit) - повторите позже")
        raise RuntimeError("HTTP %s: %s" % (exc.code, exc.reason))
    except Exception as exc:
        raise RuntimeError("%s: %s" % (exc.__class__.__name__, exc))


def _release_assets(rel):
    out = []
    for a in (rel or {}).get("assets") or []:
        if not isinstance(a, dict):
            continue
        out.append({
            "name": str(a.get("name") or ""),
            "url": str(a.get("browser_download_url") or ""),
            "size": int(a.get("size") or 0),
            "digest": str(a.get("digest") or ""),
        })
    return out


def _digest_sha(value):
    v = str(value or "").strip().lower()
    return v[7:] if v.startswith("sha256:") else v


def _pypi_version(dist):
    data = _get_json(_PYPI % urllib.parse.quote(dist))
    return str((data.get("info") or {}).get("version") or "")


_PY_ASSET_RE = re.compile(
    r"^cpython-(\d+\.\d+\.\d+)\+(\d+)-x86_64-pc-windows-msvc-install_only\.tar\.gz$")


def _check_python_asset(rel, home=None):
    """Тот же minor, что в пине (3.13): не тащим 3.14 мимо воли."""
    pinned = str(pins_for("python", home).get("version")
                 or FALLBACK_PINS["python"].get("version") or "3.13")
    minor = ".".join(pinned.split("+")[0].split(".")[:2])
    best = None
    for a in _release_assets(rel):
        m = _PY_ASSET_RE.match(a.get("name") or "")
        if not m or not (a["name"].startswith("cpython-" + minor + ".")):
            continue
        version = m.group(1) + "+" + m.group(2)
        if best is None or is_newer(version, best["version"]):
            best = {"version": version, "assets": [a]}
    if not best:
        raise RuntimeError("в latest-релизе python-build-standalone нет сборки для Windows (%s)" % minor)
    return best


def _release_with_assets(pattern, home=None, repo=None):
    """(tag, assets) свежего релиза llama.cpp, где ассеты матчатся pattern.

    `releases/latest` у ggml-org/llama.cpp бывает ночным плейсхолдером без
    бинарников (v1.1.1 -> один nightly-tag.txt). В этом случае смотрим список
    релизов и берём первый, где реально лежат нужные ассеты. Если latest уже
    подходит — второй запрос не делаем. Сетевые ошибки не глотаем: их
    обрабатывает check_latest (поле error).
    """
    latest_url, list_url = _llama_release_urls(home, repo)
    rel = _get_json(latest_url)
    tag = str((rel or {}).get("tag_name") or "").strip() if isinstance(rel, dict) else ""
    assets = _release_assets(rel)
    if any(pattern.match(a.get("name") or "") for a in assets):
        return tag, assets
    releases = _get_json(list_url)
    if isinstance(releases, list):
        for item in releases:
            if not isinstance(item, dict):
                continue
            assets = _release_assets(item)
            if any(pattern.match(a.get("name") or "") for a in assets):
                return str(item.get("tag_name") or "").strip(), assets
    return tag, []


def llama_release_entry(home=None, repo=None):
    """(tag, assets) свежего релиза llama.cpp с реальными сборками (репозиторий пина)."""
    return _release_with_assets(_LLAMA_BIN_RE, home, repo)


def check_latest(comp, home=None):
    """Проверить последнюю версию компонента (сеть). Ошибка — в поле error, не исключение."""
    home = home or HOME
    try:
        if comp in ("prism", "upstream"):
            repo = upstream_repo(home) if comp == "upstream" else llama_repo(home)
            tag, assets = llama_release_entry(home, repo)
            if not assets:
                return {"version": "", "assets": [],
                        "error": "в релизах %s нет сборок для Windows/macOS: "
                                 "проверьте релизы на GitHub" % repo}
            return {"version": tag, "assets": assets, "error": ""}
        if comp == "ik_llama":
            return {"version": "", "assets": [],
                    "error": "официальных сборок нет: ik_llama.cpp не публикует "
                             "Windows-релизы (единственный релиз t0002 без ассетов)"}
        if comp == "strata":
            rel = _get_json(_GH_STRATA)
            return {"version": str(rel.get("tag_name") or "").strip().lstrip("vV"),
                    "assets": _release_assets(rel), "error": ""}
        if comp == "python":
            rel = _get_json(_GH_PYTHON)
            got = _check_python_asset(rel, home)
            return {"version": got["version"], "assets": got["assets"], "error": ""}
        if comp == "cuda":
            release = cuda_release_entry(home)
            pick = cuda_latest_choice(release, cuda_major(home))
            return {"version": cuda_variant_norm(pick["variant"]),
                    "assets": [pick["asset"]],
                    "variants": [x["variant"] for x in cuda_variants(release)],
                    "error": ""}
        if comp == "slate":
            info = slate_check(home)
            return {"version": str(info.get("version") or ""), "assets": [],
                    "error": str(info.get("error") or ""), "slate": info}
        if comp == "packages":
            versions, errors = {}, []
            with concurrent.futures.ThreadPoolExecutor(max_workers=len(PACKAGES)) as pool:
                futures = {pool.submit(_pypi_version, p["dist"]): p for p in PACKAGES}
                for fut in concurrent.futures.as_completed(futures):
                    p = futures[fut]
                    try:
                        versions[p["dist"]] = fut.result()
                    except Exception as exc:
                        errors.append("%s: %s" % (p["name"], exc))
            return {"version": "", "assets": [], "packages": versions,
                    "error": "; ".join(errors)}
        raise ValueError("неизвестный компонент: %s" % comp)
    except Exception as exc:
        return {"version": "", "assets": [], "error": str(exc)}


def _check_worker(job, ids, home):
    state = load_cache(home)
    latest = state.setdefault("latest", {})
    total = max(1, len(ids))
    errors = []
    done = 0
    try:
        with concurrent.futures.ThreadPoolExecutor(max_workers=min(4, total)) as pool:
            futures = {pool.submit(check_latest, comp, home): comp for comp in ids}
            for fut in concurrent.futures.as_completed(futures):
                comp = futures[fut]
                result = fut.result()
                entry = {"checked_at": time.time(), "version": result.get("version") or "",
                         "assets": result.get("assets") or [],
                         "error": result.get("error") or ""}
                if result.get("slate") is not None:
                    entry["slate"] = result.get("slate") or {}
                if result.get("variants") is not None:
                    entry["variants"] = result.get("variants") or []
                if comp == "packages":
                    entry["packages"] = result.get("packages") or {}
                latest[comp] = entry
                if entry["error"]:
                    errors.append("%s: %s" % (comp, entry["error"]))
                save_cache(state, home)
                done += 1
                _set_job(job, progress=5 + int(90 * done / total),
                         message="проверено: %s" % comp)
        message = "проверка завершена" if not errors else "проверка завершена с ошибками"
        _set_job(job, progress=100, message=message, status="done")
        if errors:
            job["warnings"] = errors
    except Exception as exc:
        _set_job(job, message="ошибка проверки: %s" % exc, status="failed", error=str(exc))
    finally:
        with _CHECK_LOCK:
            if _ACTIVE.get("check") == job.get("id"):
                _ACTIVE["check"] = ""


def start_check(ids=None, home=None):
    """Проверка latest в фоне. ids=None — все компоненты (пакеты — параллельно внутри)."""
    home = home or HOME
    if self_update_restarting():
        return {"error": "панель перезапускается: проверка недоступна"}
    if ids is None:
        ids = [c["id"] for c in COMPONENTS]
    ids = [str(x or "").strip() for x in ids if str(x or "").strip()]
    bad = [x for x in ids if x not in BY_ID]
    if bad:
        return {"error": "неизвестный компонент: " + ", ".join(bad)}
    if not ids:
        return {"error": "не указан компонент"}
    with _CHECK_LOCK:
        active = JOBS.get(_ACTIVE.get("check") or "")
        if active and active.get("status") == "running":
            return {"ok": True, "job": active["id"], "running": True}
        job = _new_job("check", component=",".join(ids))
        _ACTIVE["check"] = job["id"]
    threading.Thread(target=_check_worker, args=(job, ids, home), daemon=True).start()
    return {"ok": True, "job": job["id"]}


# ---------------------------------------------------------------- скачивание

def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(262144), b""):
            h.update(chunk)
    return h.hexdigest()


def _download(url, dest, timeout=DOWNLOAD_TIMEOUT):
    """Скачать URL в dest атомарно через .part (чистый Python, без PowerShell)."""
    tmp = dest + ".part"
    req = urllib.request.Request(url, headers={"User-Agent": AGENT})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp, open(tmp, "wb") as fh:
            while True:
                chunk = resp.read(262144)
                if not chunk:
                    break
                fh.write(chunk)
        os.replace(tmp, dest)
    except Exception:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


def _member_parts(name):
    clean = str(name or "").replace("\\", "/").lstrip("/")
    parts = [p for p in clean.split("/") if p not in ("", ".")]
    if any(p == ".." for p in parts):
        raise RuntimeError("небезопасный путь в архиве: %s" % name)
    if re.match(r"^[A-Za-z]:", clean):
        raise RuntimeError("небезопасный путь в архиве: %s" % name)
    return parts


def _extract_zip(src, dest, strip_root=""):
    os.makedirs(dest, exist_ok=True)
    with zipfile.ZipFile(src) as zf:
        for info in zf.infolist():
            parts = _member_parts(info.filename)
            if strip_root and parts and parts[0] == strip_root:
                parts = parts[1:]
            if not parts:
                continue
            target = os.path.join(dest, *parts)
            if info.is_dir():
                os.makedirs(target, exist_ok=True)
                continue
            os.makedirs(os.path.dirname(target) or dest, exist_ok=True)
            with zf.open(info) as rf, open(target, "wb") as wf:
                shutil.copyfileobj(rf, wf)


def _extract_tar(src, dest, strip_root=""):
    os.makedirs(dest, exist_ok=True)
    with tarfile.open(src, "r:*") as tf:
        for member in tf.getmembers():
            parts = _member_parts(member.name)
            if strip_root and parts and parts[0] == strip_root:
                parts = parts[1:]
            if not parts:
                continue
            target = os.path.join(dest, *parts)
            if member.isdir():
                os.makedirs(target, exist_ok=True)
                continue
            if not member.isfile():
                continue                    # ссылки/устройства не распаковываем
            os.makedirs(os.path.dirname(target) or dest, exist_ok=True)
            src_file = tf.extractfile(member)
            if src_file is None:
                continue
            with src_file, open(target, "wb") as wf:
                shutil.copyfileobj(src_file, wf)
            _keep_exec_bit(target, member.mode)


def _keep_exec_bit(path, mode):
    """POSIX: сохранить бит исполнения из tar.

    Бандл Strata (bin/strata) и astral python (bin/python3) приходят как
    исполняемые файлы; копирование байтов без mode оставляло их не-x, и
    запуск падал с «Permission denied».
    """
    if os.name == "nt":
        return
    try:
        if int(mode or 0) & 0o111:
            os.chmod(path, (os.stat(path).st_mode & 0o7777) | (int(mode) & 0o777))
    except OSError:
        pass


def extract_archive(src, dest, strip_root=""):
    name = str(src or "").lower()
    if name.endswith(".zip"):
        _extract_zip(src, dest, strip_root)
    elif name.endswith((".tar.gz", ".tgz", ".tar")):
        _extract_tar(src, dest, strip_root)
    else:
        raise RuntimeError("неизвестный формат архива: %s" % os.path.basename(str(src)))
    return dest


def fetch_verified(url, sha256="", cache_dir="", archive="", job_cb=None, downloader=None):
    """Скачать/взять из кэша и сверить SHA256. Возвращает путь к архиву.

    downloader(url, dest) можно подменить в тестах; без него — urllib.
    Битая контрольная сумма удаляет архив из кэша (офлайн-повтор скачает заново).
    """
    name = archive or os.path.basename(urllib.parse.urlparse(url).path) or "download"
    cache_dir = cache_dir or os.path.join(HOME, "tools", "downloads")
    os.makedirs(cache_dir, exist_ok=True)
    path = os.path.join(cache_dir, name)
    want = _digest_sha(sha256)
    if not os.path.isfile(path):
        if job_cb:
            job_cb(5, "скачивание %s" % name)
        try:
            (downloader or _download)(url, path)
        except Exception as exc:
            raise RuntimeError("не удалось скачать %s: %s" % (url, exc))
    if want:
        if job_cb:
            job_cb(50, "проверка sha256: %s" % name)
        got = sha256_file(path)
        if got != want:
            try:
                os.remove(path)
            except OSError:
                pass
            raise RuntimeError("sha256 не совпал: %s (ожидается %s, получен %s)"
                               % (name, want, got))
        if job_cb:
            job_cb(60, "sha256 совпал: %s" % name)
    elif job_cb:
        job_cb(60, "sha256 не задан: %s" % name)
    return path


def download_verify_extract(url, sha256="", dest="", job_cb=None, cache_dir="",
                            archive="", digest="", downloader=None, strip_root=""):
    """Общая обёртка Task 8a: скачать, сверить (sha256/digest), распаковать."""
    src = fetch_verified(url, sha256=sha256 or digest, cache_dir=cache_dir,
                         archive=archive, job_cb=job_cb, downloader=downloader)
    if job_cb:
        job_cb(70, "распаковка %s" % os.path.basename(src))
    extract_archive(src, dest, strip_root=strip_root)
    if job_cb:
        job_cb(90, "распаковано %s" % os.path.basename(src))
    return dest


# ---------------------------------------------------------------- установка

def _backup_path_for(path):
    """Свободный путь <path>.backup-<ts> (без перемещения самого каталога)."""
    stamp = time.strftime("%Y%m%d-%H%M%S")
    backup = path + ".backup-" + stamp
    n = 1
    while os.path.exists(backup):
        backup = path + ".backup-" + stamp + "-" + str(n)
        n += 1
    return backup


def _backup_dir(path):
    """Сдвинуть каталог в <path>.backup-<ts>; вернуть путь бэкапа ('' если нет)."""
    if not os.path.exists(path):
        return ""
    backup = _backup_path_for(path)
    shutil.move(path, backup)
    return backup


def _restore_dir(path, backup):
    if not backup:
        return
    try:
        if os.path.exists(path):
            shutil.rmtree(path, ignore_errors=True)
        if os.path.exists(backup):
            shutil.move(backup, path)
    except OSError:
        pass


def pip_command(python_exe, upgrade=False):
    cmd = [python_exe, "-m", "pip", "install"]
    if upgrade:
        cmd.append("--upgrade")
    cmd += [p["dist"] for p in PACKAGES]
    return cmd


def _has_nvidia():
    hook = _HOOKS.get("has_nvidia")
    try:
        return bool(hook()) if hook else False
    except Exception:
        return False


def _latest_entry(comp, home, fresh=True):
    return cached_latest(comp, home=home, fresh=fresh)


def _github_pinned_artifacts(comp, home):
    arts = pins_for(comp, home).get("artifacts") or []
    if not arts:
        raise RuntimeError("в pins.json нет артефактов %s" % comp)
    for art in arts:
        if not _digest_sha(art.get("sha256")):
            raise RuntimeError("пин %s без sha256: %s" % (comp, art.get("file") or "?"))
    return [{"name": art.get("file") or "",
             "url": art.get("url") or "",
             "sha256": _digest_sha(art.get("sha256")),
             "extract": art.get("extract") or ""} for art in arts]


_LLAMA_ASSET_RE = re.compile(r"^llama-.*?-bin-win-(cuda-[\d.]+|cpu)-x64\.zip$", re.I)
# Любая реальная сборка llama.cpp: win-cuda/cpu zip или macos tar.gz.
_LLAMA_BIN_RE = re.compile(
    r"^llama-.*?-bin-(?:win-(?:cuda-[\d.]+|cpu)-x64\.zip|macos-[^/]+\.tar\.gz)$", re.I)
_CUDART_RE = re.compile(r"^cudart-llama-bin-win-(cuda-[\d.]+)-x64\.zip$", re.I)


_CUDA_VARIANT_PREFIX = "cuda-"


def cuda_variant_norm(value):
    """Единый вид CUDA-варианта для сравнений.

    Ассеты llama.cpp зовут вариант «cuda-13.5», а пин llama.cuda — «13.5».
    Любое сравнение вариантов идёт через этот helper: 'cuda-13.5', 'CUDA-13.5 ',
    '13.5' -> '13.5'.
    """
    s = str(value or "").strip()
    if s.lower().startswith(_CUDA_VARIANT_PREFIX):
        s = s[len(_CUDA_VARIANT_PREFIX):].strip()
    return s


def _cuda_key(version):
    return tuple(int(x) for x in re.findall(r"\d+", version or "")) or (0,)


def llama_artifacts(home, target="pinned", entry=None):
    """Артефакты llama.cpp: pinned (cuda/cpu по наличию NVIDIA) или latest-ассеты."""
    if target == "pinned":
        arts = _github_pinned_artifacts("prism", home)
        if _has_nvidia():
            chosen = [a for a in arts if "cuda" in a["name"].lower()]
        else:
            chosen = [a for a in arts if "cpu" in a["name"].lower()]
        if not chosen:
            raise RuntimeError("в пине llama.cpp нет сборки под %s"
                               % ("CUDA" if _has_nvidia() else "CPU"))
        for art in chosen:
            art["extract"] = art.get("extract") or "bin/"
        return chosen

    entry = entry or _latest_entry("prism", home, fresh=False)
    assets = entry.get("assets") or []
    mains, cudarts = [], []
    for a in assets:
        name = a.get("name") or ""
        m = _LLAMA_ASSET_RE.match(name)
        if m:
            mains.append((a, m.group(1).lower()))
            continue
        m = _CUDART_RE.match(name)
        if m:
            cudarts.append((a, m.group(1).lower()))
    chosen = []
    if _has_nvidia():
        cuda = sorted([x for x in mains if x[1].startswith("cuda-")],
                      key=lambda x: _cuda_key(x[1]), reverse=True)
        if not cuda:
            raise RuntimeError("в latest-релизе llama.cpp нет CUDA-сборки для Windows")
        # приоритет — та же CUDA, что в пине: не апгрейдим драйвер молча
        want_cuda = cuda_variant_norm(pins_for("prism", home).get("cuda"))
        main, variant = cuda[0]
        if want_cuda:
            for art, ver in cuda:
                if cuda_variant_norm(ver) == want_cuda:
                    main, variant = art, ver
                    break
        chosen.append(main)
        cuda_version = cuda_variant_norm(variant)
        for art, version in sorted(cudarts, key=lambda x: _cuda_key(x[1]), reverse=True):
            if cuda_variant_norm(version) == cuda_version:
                chosen.append(art)
                break
    else:
        cpu = [x for x in mains if x[1] == "cpu"]
        if not cpu:
            raise RuntimeError("в latest-релизе llama.cpp нет CPU-сборки для Windows")
        chosen.append(cpu[0][0])
    return [{"name": a.get("name") or "",
             "url": a.get("url") or "",
             "sha256": _digest_sha(a.get("digest")),
             "digest": a.get("digest") or "",
             "extract": "bin/"} for a in chosen]


def cuda_pinned_variant(home=None):
    """CUDA-вариант пина (pins llama.cuda) в едином виде, например 13.5."""
    return cuda_variant_norm(pins_for("prism", home).get("cuda")
                             or FALLBACK_PINS["prism"].get("cuda") or "")


def cuda_pinned_artifact(home=None):
    """cudart-артефакт пина llama.cpp; SHA256 обязателен (пин-сборка)."""
    home = home or HOME
    cfg = pins_for("prism", home)
    arts = [a for a in (cfg.get("artifacts") or [])
            if _CUDART_RE.match(str(a.get("file") or ""))]
    if not arts:
        raise RuntimeError("в pins.json нет cudart-артефакта llama.cpp")
    want = cuda_variant_norm(cfg.get("cuda"))
    art = arts[0]
    if want:
        for cand in arts:
            m = _CUDART_RE.match(str(cand.get("file") or ""))
            if m and cuda_variant_norm(m.group(1)) == want:
                art = cand
                break
    sha = _digest_sha(art.get("sha256"))
    if not sha:
        raise RuntimeError("пин cudart без sha256: %s" % (art.get("file") or "?"))
    return {"name": art.get("file") or "", "url": art.get("url") or "",
            "sha256": sha, "digest": "sha256:" + sha,
            "extract": art.get("extract") or "bin/"}


def cuda_variants(entry):
    """cudart-варианты latest-релиза llama.cpp: [{'variant','asset'}] в порядке ассетов."""
    out = []
    for art in (entry or {}).get("assets") or []:
        m = _CUDART_RE.match(str(art.get("name") or ""))
        if m:
            out.append({"variant": m.group(1).lower(), "asset": art})
    return out


def cuda_latest_choice(entry, major):
    """Свежий cudart-вариант той же мажорной версии: CUDA молча не апгрейдим."""
    items = cuda_variants(entry)
    if not items:
        raise RuntimeError("в latest-релизе llama.cpp нет cudart-сборки для Windows")
    same = [x for x in items
            if not major or _cuda_key(cuda_variant_norm(x["variant"]))[0] == int(major)]
    if not same:
        raise RuntimeError("в latest-релизе llama.cpp нет cudart для CUDA %d.x "
                           "(доступны: %s)"
                           % (int(major), ", ".join(x["variant"] for x in items)))
    return max(same, key=lambda x: _cuda_key(cuda_variant_norm(x["variant"])))


def cuda_major(home=None):
    """Мажор CUDA: старший из установленного DLL и пина.

    Пин 13.5 при старом cudart64_12.dll в bin/ -> 13: проверка обновления не
    должна упираться в мажор, который сам пин уже перерос.
    """
    majors = [major for _name, major in cuda_dlls(home)]
    m = re.match(r"(\d+)", cuda_pinned_variant(home))
    if m:
        majors.append(int(m.group(1)))
    return max(majors) if majors else 0


def cuda_release_entry(home=None):
    """Ассеты свежего релиза llama.cpp, где есть Windows cudart.

    У ggml-org/llama.cpp «latest» бывает nightly-тегом без сборок (v1.1.1 ->
    один nightly-tag.txt): тогда берём самый свежий релиз списка, в котором
    cudart-ассеты действительно есть. Pinned-путь это не затрагивает.
    Репозиторий — из пина llama.repo (форк PrismML), cudart живёт там же.
    """
    _tag, assets = _release_with_assets(_CUDART_RE, home)
    return {"assets": assets}


def cuda_artifact(home, target="pinned", entry=None):
    if target == "pinned":
        return cuda_pinned_artifact(home)
    entry = entry or _latest_entry("cuda", home, fresh=False)
    assets = entry.get("assets") or []
    if not assets:
        raise RuntimeError("в кэше нет cudart-ассета: сначала проверьте обновление")
    art = assets[0]
    return {"name": art.get("name") or "", "url": art.get("url") or "",
            "sha256": _digest_sha(art.get("digest")), "digest": art.get("digest") or "",
            "extract": "bin/"}


def strata_artifact(home, target="pinned", entry=None):
    if target == "pinned":
        arts = _github_pinned_artifacts("strata", home)
        art = arts[0]
        art["extract"] = art.get("extract") or "tools/strata/"
        return art
    entry = entry or _latest_entry("strata", home, fresh=False)
    windows = [a for a in entry.get("assets") or []
               if a.get("name", "").lower().endswith(".zip") and "windows" in a.get("name", "").lower()]
    if not windows:
        raise RuntimeError("в latest-релизе Strata нет Windows-архива")
    windows.sort(key=lambda a: ("x86_64" not in a["name"].lower(), a["name"]))
    art = windows[0]
    return {"name": art.get("name") or "", "url": art.get("url") or "",
            "sha256": _digest_sha(art.get("digest")), "digest": art.get("digest") or "",
            "extract": "tools/strata/"}


def python_artifact(home, target="pinned", entry=None):
    if target == "pinned":
        arts = _github_pinned_artifacts("python", home)
        art = arts[0]
        art["extract"] = art.get("extract") or "runtime/python/"
        return art
    entry = entry or _latest_entry("python", home, fresh=False)
    assets = entry.get("assets") or []
    if not assets:
        raise RuntimeError("в кэше нет ассета Python: сначала проверьте обновление")
    art = assets[0]
    return {"name": art.get("name") or "", "url": art.get("url") or "",
            "sha256": _digest_sha(art.get("digest")), "digest": art.get("digest") or "",
            "extract": "runtime/python/"}


def _warn_unverified(job, artifacts):
    missing = [a["name"] for a in artifacts if not a.get("sha256")]
    if missing:
        _set_job(job, message="внимание: GitHub не отдал SHA256 для %s - целостность не проверена"
                 % ", ".join(missing))
        job["warning"] = "SHA256 недоступен: " + ", ".join(missing)


def _stop_engine(job, hook_name, message):
    hook = _HOOKS.get(hook_name)
    _set_job(job, message=message)
    if not hook:
        return None
    try:
        return hook()
    except Exception as exc:
        raise RuntimeError("не удалось остановить движок: %s" % exc)


def _install_llama(job, target, home):
    entry = _latest_entry("prism", home, fresh=False) if target == "latest" else {}
    artifacts = llama_artifacts(home, target, entry)
    _warn_unverified(job, artifacts)
    cache = os.path.join(home, "tools", "llama-src")
    dl = {}
    for index, art in enumerate(artifacts):
        base = 10 + int(45 * index / max(1, len(artifacts)))
        span = max(1, 45 // max(1, len(artifacts)))
        src = fetch_verified(art["url"], sha256=art.get("sha256"), cache_dir=cache,
                             archive=art["name"],
                             job_cb=lambda p, m, b=base, s=span: _set_job(
                                 job, progress=b + int(p * s / 100), message=m))
        dl[art["name"]] = src
    _stop_engine(job, "stop_llama", "останавливаю движок (llama.cpp)")
    bin_dir = os.path.join(home, "bin")
    backup = _backup_dir(bin_dir)
    if backup:
        _set_job(job, progress=60, message="бэкап bin/: %s" % os.path.basename(backup))
    try:
        os.makedirs(bin_dir, exist_ok=True)
        for index, art in enumerate(artifacts):
            _set_job(job, progress=65 + int(30 * index / max(1, len(artifacts))),
                     message="распаковка %s" % art["name"])
            extract_archive(dl[art["name"]], bin_dir)
    except Exception:
        _restore_dir(bin_dir, backup)
        raise
    return {"backup": backup, "files": [a["name"] for a in artifacts]}


def upstream_artifacts(home, target="pinned", entry=None):
    """Артефакты upstream llama.cpp (ggml-org) для отдельного каталога.

    В пине только сама сборка: общие CUDA DLL (cudart*/cublas*) живут в bin/ и
    принадлежат рабочему слоту — вторая копия в engines/upstream не нужна.
    """
    if target == "pinned":
        arts = _github_pinned_artifacts("upstream", home)
        if _has_nvidia():
            chosen = [a for a in arts if "cuda" in a["name"].lower()]
        else:
            chosen = [a for a in arts if "cpu" in a["name"].lower()]
        if not chosen:
            raise RuntimeError("в пине upstream нет сборки под %s"
                               % ("CUDA" if _has_nvidia() else "CPU"))
        for art in chosen:
            art["extract"] = art.get("extract") or "engines/upstream/"
        return chosen
    entry = entry or _latest_entry("upstream", home, fresh=False)
    assets = entry.get("assets") or []
    mains = [(a, m.group(1).lower()) for a in assets
             for m in [_LLAMA_ASSET_RE.match(a.get("name") or "")] if m]
    if _has_nvidia():
        cuda = sorted([x for x in mains if x[1].startswith("cuda-")],
                      key=lambda x: _cuda_key(x[1]), reverse=True)
        if not cuda:
            raise RuntimeError("в latest-релизе upstream нет CUDA-сборки для Windows")
        chosen = [cuda[0][0]]
        want_cuda = cuda_variant_norm(pins_for("upstream", home).get("cuda"))
        for art, ver in cuda:
            if want_cuda and cuda_variant_norm(ver) == want_cuda:
                chosen = [art]
                break
    else:
        cpu = [x for x in mains if x[1] == "cpu"]
        if not cpu:
            raise RuntimeError("в latest-релизе upstream нет CPU-сборки для Windows")
        chosen = [cpu[0][0]]
    return [{"name": a.get("name") or "", "url": a.get("url") or "",
             "sha256": _digest_sha(a.get("digest")), "digest": a.get("digest") or "",
             "extract": "engines/upstream/"} for a in chosen]


def _install_side_engine(job, comp, target, home):
    """Установка движка в СВОЙ каталог (bin/ и общие DLL не трогаются).

    Движок останавливать не нужно: каталог не пересекается с рабочим слотом,
    поэтому загрузка модели не прерывается.
    """
    eng = engines.get(comp)
    if not eng:
        raise RuntimeError("неизвестный движок: %s" % comp)
    if not engines.supported(eng):
        raise RuntimeError("у %s нет сборки для этой платформы" % eng["title"])
    entry = _latest_entry(comp, home, fresh=False) if target == "latest" else {}
    artifacts = upstream_artifacts(home, target, entry)
    _warn_unverified(job, artifacts)
    cache = os.path.join(home, "tools", "engines-src")
    dest = engines.dir_path(eng, home)
    dl = {}
    for index, art in enumerate(artifacts):
        base = 10 + int(45 * index / max(1, len(artifacts)))
        span = max(1, 45 // max(1, len(artifacts)))
        dl[art["name"]] = fetch_verified(
            art["url"], sha256=art.get("sha256"), cache_dir=cache, archive=art["name"],
            job_cb=lambda p, m, b=base, s=span: _set_job(
                job, progress=b + int(p * s / 100), message=m))
    backup = _backup_dir(dest)
    if backup:
        _set_job(job, progress=60, message="бэкап %s: %s"
                 % (eng["dir"] and "/".join(eng["dir"]), os.path.basename(backup)))
    try:
        os.makedirs(dest, exist_ok=True)
        for index, art in enumerate(artifacts):
            _set_job(job, progress=65 + int(30 * index / max(1, len(artifacts))),
                     message="распаковка %s" % art["name"])
            extract_archive(dl[art["name"]], dest)
        exe = engines.find_exe(eng, home)
        if not exe:
            raise RuntimeError("после распаковки не найден %s в %s"
                               % (", ".join(engines.exe_names(eng)), dest))
    except Exception:
        _restore_dir(dest, backup)
        raise
    return {"backup": backup, "exe": exe, "dir": dest,
            "files": [a["name"] for a in artifacts]}


def cuda_dll_files(bin_dir):
    """cudart*/cublas* DLL в bin/: ggml-cuda.dll принадлежит сборке llama.cpp."""
    try:
        names = os.listdir(bin_dir)
    except OSError:
        return []
    return sorted(n for n in names if _CUDA_DLL_RE.match(n))


def _backup_cuda_dlls(bin_dir):
    """Копия ТОЛЬКО cudart*/cublas* DLL в bin.backup-<ts>; оригиналы остаются в bin/.

    Копия, а не перенос: неудачная распаковка восстанавливается поверх
    наполовину записанных файлов, не оставляя bin/ без runtime.
    """
    names = cuda_dll_files(bin_dir)
    if not names:
        return {"dir": "", "files": []}
    backup = _backup_path_for(os.path.normpath(bin_dir))
    os.makedirs(backup, exist_ok=True)
    for name in names:
        shutil.copy2(os.path.join(bin_dir, name), os.path.join(backup, name))
    return {"dir": backup, "files": names}


def _restore_cuda_dlls(bin_dir, backup):
    """Распаковка не удалась: вернуть прежние cudart/cublas DLL."""
    if not backup or not backup.get("dir"):
        return
    for name in backup.get("files") or []:
        src = os.path.join(backup["dir"], name)
        if not os.path.isfile(src):
            continue
        try:
            shutil.copy2(src, os.path.join(bin_dir, name))
        except OSError:
            pass


def _install_cuda(job, target, home):
    """cudart-архив в bin/: движок стоп (DLL залочены), бэкап только cudart/cublas.

    Движок после установки НЕ стартует: llama.cpp поднимется при загрузке модели.
    """
    entry = _latest_entry("cuda", home, fresh=False) if target == "latest" else {}
    art = cuda_artifact(home, target, entry)
    _warn_unverified(job, [art])
    cache = os.path.join(home, "tools", "cuda-src")
    src = fetch_verified(art["url"], sha256=art.get("sha256"), cache_dir=cache,
                         archive=art["name"], job_cb=_job_cb(job))
    _stop_engine(job, "stop_llama",
                 "останавливаю движок (DLL CUDA заняты llama-server)")
    bin_dir = os.path.join(home, "bin")
    backup = _backup_cuda_dlls(bin_dir)
    if backup["dir"]:
        _set_job(job, progress=70, message="бэкап DLL: %s (%d)"
                 % (os.path.basename(backup["dir"]), len(backup["files"])))
    try:
        os.makedirs(bin_dir, exist_ok=True)
        _set_job(job, progress=80, message="распаковка %s" % art["name"])
        extract_archive(src, bin_dir)
    except Exception:
        _restore_cuda_dlls(bin_dir, backup)
        raise
    _set_job(job, progress=93,
             message="движок не запускаю: он поднимется при загрузке модели")
    return {"backup": backup["dir"], "files": backup["files"],
            "artifact": art["name"], "engine_started": False}


def _install_strata(job, target, home):
    entry = _latest_entry("strata", home, fresh=False) if target == "latest" else {}
    art = strata_artifact(home, target, entry)
    _warn_unverified(job, [art])
    cache = os.path.join(home, "tools", "strata-src")
    src = fetch_verified(art["url"], sha256=art.get("sha256"), cache_dir=cache,
                         archive=art["name"], job_cb=_job_cb(job))
    _stop_engine(job, "stop_strata", "останавливаю Strata")
    target_dir = os.path.join(home, "tools", "strata")
    backup = _backup_dir(target_dir)
    if backup:
        _set_job(job, progress=70, message="бэкап tools/strata: %s" % os.path.basename(backup))
    try:
        os.makedirs(target_dir, exist_ok=True)
        _set_job(job, progress=80, message="распаковка %s" % art["name"])
        extract_archive(src, target_dir)
        _set_job(job, progress=88, message="проверка точки входа Strata")
        exe = provider.find_bundle_entry(target_dir)
        if not exe:
            raise RuntimeError(
                "после распаковки не найдена точка входа Strata: искали %s в %s"
                % (provider.searched_entry_names(), target_dir))
        version = (entry.get("version") if target == "latest"
                   else str(pins_for("strata", home).get("version") or ""))
        with open(os.path.join(target_dir, "version.json"), "w", encoding="utf-8") as fh:
            json.dump({"version": version, "installed_at": time.time(),
                       "source": target}, fh, ensure_ascii=False, indent=1)
    except Exception:
        _restore_dir(target_dir, backup)
        raise
    return {"backup": backup, "exe": exe, "version": version}


def _flatten_python_dir(stage):
    """astral-архив кладёт python.exe в python/: после strip_root он должен быть в корне.

    POSIX-сборка (aarch64-apple-darwin) приходит как python/bin/python3 —
    поэтому наличие интерпретатора проверяем платформенным путём.
    """
    rel = slate_platform.python_exe_rel()
    if os.path.isfile(os.path.join(stage, *rel)):
        return stage
    nested = os.path.join(stage, "python")
    if os.path.isfile(os.path.join(nested, *rel)):
        tmp = stage + ".flat"
        if os.path.exists(tmp):
            shutil.rmtree(tmp, ignore_errors=True)
        os.makedirs(tmp)
        for name in os.listdir(nested):
            shutil.move(os.path.join(nested, name), os.path.join(tmp, name))
        shutil.rmtree(nested, ignore_errors=True)
        return tmp if os.path.isfile(os.path.join(tmp, *rel)) else stage
    for root, _dirs, _files in os.walk(stage):
        if os.path.isfile(os.path.join(root, *rel)):
            return root
    raise RuntimeError("в архиве Python нет %s" % os.path.join(*rel))


def _same_path(a, b):
    if not a or not b:
        return False
    return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))


def _install_python(job, target, home):
    entry = _latest_entry("python", home, fresh=False) if target == "latest" else {}
    art = python_artifact(home, target, entry)
    _warn_unverified(job, [art])
    cache = os.path.join(home, "tools", "python-src")
    src = fetch_verified(art["url"], sha256=art.get("sha256"), cache_dir=cache,
                         archive=art["name"], job_cb=_job_cb(job))
    runtime = os.path.join(home, "runtime")
    os.makedirs(runtime, exist_ok=True)
    stem = (art["name"] or "python").replace(".tar.gz", "").replace(".zip", "")
    stage = os.path.join(runtime, ".stage-" + re.sub(r"[^\w.\-]+", "_", stem))
    if os.path.exists(stage):
        shutil.rmtree(stage, ignore_errors=True)
    _set_job(job, progress=70, message="распаковка %s" % art["name"])
    target_dir = os.path.join(runtime, "python")
    target_exe = os.path.join(target_dir, *slate_platform.python_exe_rel())
    backup = ""
    try:
        extract_archive(src, stage, strip_root="python")
        payload = _flatten_python_dir(stage)
        in_use = (_same_path(sys.executable, target_exe)
                  or _same_path(probe_python(home).get("exe", ""), target_exe))
        if in_use:
            new_dir = target_dir + ".new"
            if os.path.exists(new_dir):
                shutil.rmtree(new_dir, ignore_errors=True)
            shutil.move(payload, new_dir)
            if os.path.exists(stage):
                shutil.rmtree(stage, ignore_errors=True)
            message = ("Python %s подготовлен в runtime/python.new: применится при "
                       "перезапуске панели (самообновление Slate)" % (entry.get("version") or target))
            _set_job(job, progress=95, message=message)
            return {"staged": new_dir, "applied": False}
        backup = _backup_dir(target_dir)
        shutil.move(payload, target_dir)
        if payload != stage and os.path.exists(stage):
            shutil.rmtree(stage, ignore_errors=True)
        if not os.path.isfile(target_exe):
            raise RuntimeError("после распаковки нет %s" % target_exe)
        return {"backup": backup, "applied": True,
                "version": entry.get("version") or str(pins_for("python", home).get("version") or "")}
    except Exception:
        _restore_dir(target_dir, backup)
        if os.path.exists(stage):
            shutil.rmtree(stage, ignore_errors=True)
        raise


def _install_packages(job, target, home):
    probe = probe_python(home)
    exe = probe.get("exe") or ""
    if not exe:
        raise RuntimeError("Python не найден: нечем ставить пакеты")
    cmd = pip_command(exe, upgrade=(target == "latest"))
    _set_job(job, progress=10, message="pip install: " + " ".join(PACKAGES_NAMES()))
    rc, text = _cmd(cmd, 900)
    tail = "\n".join((text or "").strip().splitlines()[-15:])
    if rc != 0:
        raise RuntimeError("pip завершился с кодом %s: %s" % (rc, tail or "без вывода"))
    return {"command": cmd, "output": tail}


def PACKAGES_NAMES():
    return [p["dist"] for p in PACKAGES]


def _install_worker(job, comp, target, home):
    try:
        if comp == "prism":
            info = _install_llama(job, target, home)
        elif comp == "upstream":
            info = _install_side_engine(job, comp, target, home)
        elif comp == "strata":
            info = _install_strata(job, target, home)
        elif comp == "python":
            info = _install_python(job, target, home)
        elif comp == "packages":
            info = _install_packages(job, target, home)
        elif comp == "cuda":
            info = _install_cuda(job, target, home)
        else:
            raise RuntimeError("для %s установка не поддерживается" % comp)
        _set_job(job, progress=100, message="установлено", status="done")
        job["result"] = info
    except Exception as exc:
        _set_job(job, message="ошибка установки: %s" % exc, status="failed", error=str(exc))
    finally:
        with _INSTALL_LOCK:
            if _ACTIVE.get("install") == job.get("id"):
                _ACTIVE["install"] = ""


def start_install(comp, target="pinned", home=None):
    """Запустить установку/обновление одного компонента. Один job за раз (глобальный лок)."""
    home = home or HOME
    comp = str(comp or "").strip()
    target = str(target or "pinned").strip()
    if comp not in BY_ID:
        if comp == "cuda":
            return {"error": "CUDA-компонент есть только в Windows-сборке: на этой "
                             "платформе llama.cpp работает через Metal/CPU"}
        return {"error": "неизвестный компонент: " + (comp or "(пусто)")}
    if comp == "slate":
        return {"error": "самообновление Slate перезапускает панель: используется "
                         "start_self_update (роут /api/components/install)"}
    eng = engines.get(comp)
    if eng and not slate_platform.is_windows():
        return {"error": "движки на macOS ставит installer/mac (pins-mac.json): "
                         "страница компонентов пишет Windows-пины"}
    if eng and not engines.supported(eng):
        if eng["id"] == "ik_llama":
            return {"error": "у ik_llama.cpp нет официальных сборок: ikawrakow не "
                             "публикует Windows-релизы (единственный релиз t0002 без "
                             "ассетов). Движок остаётся слотом без сборки."}
        return {"error": "%s не ставится на этой платформе (сборка только для %s)"
                         % (eng["title"], ", ".join(eng.get("platforms") or ()) or "—")}
    if self_update_restarting():
        return {"busy": True, "error": "панель перезапускается: подождите несколько секунд"}
    if target not in ("pinned", "latest"):
        return {"error": "target должен быть pinned или latest"}
    if eng and target == "latest":
        # «Обновить» движка = запиненная сборка из installer/pins.json:
        # свежий релиз GitHub ставится только через bump пина коммитом.
        target = "pinned"
    if target == "latest" and comp not in ("packages",):
        entry = _latest_entry(comp, home, fresh=False)
        if not entry.get("version"):
            return {"error": "сначала проверьте обновление: нет данных о latest-версии"}
    if target == "pinned":
        try:
            if comp == "cuda":
                cuda_pinned_artifact(home)
            elif comp in ("prism", "upstream", "strata", "python"):
                _github_pinned_artifacts(comp, home)
        except Exception as exc:
            return {"error": str(exc)}
    with _INSTALL_LOCK:
        active = _active_install_job()
        if active:
            return {"busy": True, "job": _job_summary(active),
                    "error": "идёт установка компонента: %s" % (active.get("component") or "?")}
        job = _new_job("install", component=comp, target=target)
        job["started_at"] = time.time()
        _ACTIVE["install"] = job["id"]
    threading.Thread(target=_install_worker, args=(job, comp, target, home), daemon=True).start()
    return {"ok": True, "job": job["id"]}


def delete_engine(comp, home=None, active=None):
    """Удалить каталог движка: только движок, модели и общие CUDA DLL не трогаются.

    Активный движок — тот, на который ссылается текущая конфигурация сервера
    (запущен он или нет); его удалить нельзя. Если файлы держит процесс, отказ
    «остановите сервер» и ничего не удалено (переименование идёт первым).
    """
    home = home or HOME
    comp = str(comp or "").strip()
    eng = engines.get(comp)
    if not eng:
        return {"error": "удалять можно только движки (%s): компонент %s не движок"
                         % (", ".join(engines.ids()), comp or "(пусто)"), "code": 400}
    if self_update_restarting():
        return {"busy": True, "error": "панель перезапускается: подождите несколько секунд"}
    busy = _active_install_job()
    if busy:
        return {"busy": True, "error": "идёт установка компонента: %s"
                                       % (busy.get("component") or "?")}
    active = active_engine_id(home) if active is None else str(active or "")
    try:
        info = engines.delete_engine(comp, home, active=active)
    except engines.EngineError as exc:
        return {"error": str(exc), "code": exc.code}
    return {"ok": True, "deleted": info.get("dir") or "", "engine": comp,
            "title": info.get("title") or eng["title"],
            "removed": info.get("removed") or 0, "kept": info.get("kept") or []}


# ---------------------------------------------------------------- самообновление Slate

def self_update_restarting():
    """Панель уже перезапускается: load_model и новые установки отвечают 409."""
    return bool(_RESTARTING.get("value"))


def reset_self_update(home=None):
    """Сброс флага перезапуска (тесты и ручное восстановление после сбоя spawn)."""
    _RESTARTING.update({"value": False, "mode": "", "since": 0.0})


def update_backup_path(home=None):
    return os.path.join(home or HOME, "monitor", updater.BACKUP_JSON)


def read_update_backup(home=None):
    """Точка отката из monitor/update-backup.json ({} если нет/битая/устарела)."""
    home = home or HOME
    path = update_backup_path(home)
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    mode = str(data.get("mode") or "")
    if mode == "git":
        return data if data.get("sha") else {}
    if mode == "zip":
        rel = str(data.get("dir") or "")
        if not rel or not os.path.isdir(os.path.join(home, "monitor", rel)):
            return {}
        return data
    return {}


def _clear_update_backup(home=None):
    try:
        os.remove(update_backup_path(home))
    except OSError:
        pass


def _backup_label(rec):
    if not rec:
        return ""
    if rec.get("mode") == "git":
        return "git " + _git_short(rec.get("sha"))
    if rec.get("mode") == "zip":
        return ("zip " + str(rec.get("tag") or "")).strip()
    return str(rec.get("mode") or "")


def _finish_install(job):
    with _INSTALL_LOCK:
        if _ACTIVE.get("install") == job.get("id"):
            _ACTIVE["install"] = ""


def write_update_argv(home, argv, python="", port=0, pid=0):
    """Сохранить argv Slate для апдейтера: он поднимет панель с теми же аргументами."""
    home = home or HOME
    path = os.path.join(home, "monitor", updater.ARGV_JSON)
    data = {"argv": [str(a) for a in (argv or [])], "python": str(python or sys.executable),
            "port": int(port or 0), "pid": int(pid or 0), "saved_at": time.time()}
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=1)
    os.replace(tmp, path)
    return path


def updater_command(python_exe, home, pid=0, port=0, mode="git", stage="", backup="",
                    argv_json="", timeout=None):
    """Команда detached-апдейтера; pythonw — если он есть рядом с python.exe."""
    python_exe = str(python_exe or sys.executable)
    script = os.path.join(home or HOME, "monitor", "slate_update.py")
    exe = python_exe
    if python_exe.lower().endswith("python.exe"):
        pyw = python_exe[:-len("python.exe")] + "pythonw.exe"
        if os.path.isfile(pyw):
            exe = pyw
    cmd = [exe, script,
           "--pid", str(int(pid or 0)), "--port", str(int(port or 0)),
           "--mode", str(mode or "git"), "--home", str(home or HOME),
           "--python", python_exe,
           "--timeout", str(int(timeout or updater.WAIT_TIMEOUT))]
    if stage:
        cmd += ["--stage", stage]
    if backup:
        cmd += ["--backup", backup]
    if argv_json:
        cmd += ["--argv-json", argv_json]
    return cmd


def spawn_updater(home=None, python="", pid=0, port=0, mode="git", stage="", backup="",
                  argv_json="", popen=None, timeout=None):
    """Запустить апдейтер отдельным процессом без консоли и без ожидания."""
    home = home or HOME
    cmd = updater_command(python or sys.executable, home, pid=pid, port=port, mode=mode,
                          stage=stage, backup=backup, argv_json=argv_json, timeout=timeout)
    flags = 0
    if os.name == "nt":
        flags = (updater.CREATE_NO_WINDOW | updater.DETACHED_PROCESS
                 | updater.CREATE_NEW_PROCESS_GROUP)
    proc = (popen or subprocess.Popen)(
        cmd, cwd=os.path.join(home, "monitor"),
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        creationflags=flags, close_fds=True)
    return proc


def _undo_update(home, mode, info):
    """Апдейтер не запустился: вернуть прежнее состояние, чтобы панель не осталась «полуобновлённой»."""
    try:
        if mode == "git" and info.get("backup"):
            _git(["reset", "--hard", info["backup"]], home)
            _clear_update_backup(home)
        elif info.get("stage"):
            shutil.rmtree(info["stage"], ignore_errors=True)
    except Exception:
        pass


def slate_git_update(job, home):
    """git-обновление: чистый tracked-дерево + fetch + merge --ff-only; движок не трогаем."""
    home = home or HOME
    _set_job(job, progress=5, message="проверяю состояние git")
    rc, out = _git(["status", "--porcelain", "-uno"], home)
    if rc != 0:
        raise SlateUpdateError("git недоступен: " + _git_tail(out))
    if out.strip():
        raise SlateUpdateError("есть незакоммиченные изменения в файлах под git: "
                               "обновление отменено (закоммитьте или отмените их)")
    branch = _git_branch(home)
    if not branch or branch == "HEAD":
        raise SlateUpdateError("не удалось определить ветку git (detached HEAD): "
                               "обновление доступно только из ветки")
    rc, head = _git(["rev-parse", "HEAD"], home)
    if rc != 0 or not head.strip():
        raise SlateUpdateError("git rev-parse HEAD: " + _git_tail(head))
    head = head.strip().splitlines()[0].strip()
    _set_job(job, progress=15, message="git fetch origin %s" % branch)
    rc, out = _git(["fetch", "--quiet", "origin", branch], home, timeout=120)
    if rc != 0:
        raise SlateUpdateError("git fetch origin %s не удался: %s" % (branch, _git_tail(out)))
    counts = _git_counts(home, branch, head, "")
    if counts is None:
        raise SlateUpdateError("не удалось посчитать ahead/behind для origin/" + branch)
    ahead, behind = counts
    if ahead:
        raise SlateUpdateError("локальная ветка %s разошлась с origin/%s (впереди на %d): "
                               "автообновление только fast-forward, обновитесь вручную"
                               % (branch, branch, ahead))
    if not behind:
        _set_job(job, progress=100, message="обновлений нет: ветка %s актуальна" % branch)
        return {"mode": "git", "up_to_date": True,
                "message": "обновлений нет: ветка %s актуальна" % branch}
    _set_job(job, progress=30, message="точка отката: git %s" % _git_short(head))
    path = update_backup_path(home)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump({"mode": "git", "sha": head, "branch": branch, "at": time.time()},
                  fh, ensure_ascii=False, indent=1)
    os.replace(tmp, path)
    _set_job(job, progress=55, message="merge --ff-only origin/%s (за %d)" % (branch, behind))
    rc, out = _git(["merge", "--ff-only", "origin/" + branch], home, timeout=120)
    if rc != 0:
        _clear_update_backup(home)
        raise SlateUpdateError("fast-forward не удался: %s" % _git_tail(out))
    rc, new_head = _git(["rev-parse", "--short", "HEAD"], home)
    short = new_head.strip().splitlines()[0].strip() if rc == 0 and new_head.strip() else ""
    return {"mode": "git", "backup": head, "behind": behind, "version": short,
            "message": "обновлено до %s (git %s)" % (branch, short or "HEAD")}


def slate_zip_update(job, home):
    """zip-обновление: скачать zipball релиза, staged overlay только кода/ассетов."""
    home = home or HOME
    entry = cached_latest("slate", home=home, fresh=False)
    info = (entry or {}).get("slate") or {}
    version = str(info.get("version") or (entry or {}).get("version") or "")
    url = str(info.get("zipball") or "")
    if not url:
        raise SlateUpdateError("сначала проверьте обновление: нет ссылки на архив релиза")
    _set_job(job, progress=10, message="скачивание Slate %s" % (version or "latest"))
    archive = "slate-%s.zip" % re.sub(r"[^\w.\-]+", "_", version or "latest")
    src = fetch_verified(url, sha256=str(info.get("sha256") or ""),
                         cache_dir=os.path.join(home, "tools", "slate-src"),
                         archive=archive, job_cb=_job_cb(job))
    extract_root = os.path.join(home, "tools", "slate-src",
                                "extract-%d" % int(time.time() * 1000))
    stage = os.path.join(home, "monitor", updater.STAGE_DIR)
    try:
        _set_job(job, progress=55, message="распаковка %s" % archive)
        extract_archive(src, extract_root)
        try:
            root = updater.find_repo_root(extract_root)
        except RuntimeError as exc:
            raise SlateUpdateError(str(exc))
        _set_job(job, progress=70, message="подготовка обновления (только код и ассеты)")
        got = updater.stage_overlay(root, stage, home, meta={"tag": version, "url": url})
    finally:
        shutil.rmtree(extract_root, ignore_errors=True)
    if not got["files"]:
        raise SlateUpdateError("в архиве релиза нет файлов кода Slate "
                               "(monitor/*.py, monitor/web/**)")
    backup_dir = os.path.join(home, "monitor",
                              updater.BACKUP_PREFIX + time.strftime("%Y%m%d-%H%M%S"))
    _set_job(job, progress=85, message="подготовлено файлов: %d" % len(got["files"]))
    return {"mode": "zip", "stage": stage, "backup_dir": backup_dir,
            "files": len(got["files"]), "version": version,
            "message": "подготовлено файлов: %d" % len(got["files"])}


def start_self_update(target="latest", home=None, argv=None, python="", port=0, pid=0,
                      popen=None):
    """Обновить Slate и перезапустить панель detached-апдейтером.

    Merge/stage выполняются здесь же (пока Slate работает), затем апдейтер ждёт
    выхода, применяет файлы и поднимает панель с сохранённым argv. Движок и
    модель не затрагиваются.
    """
    home = home or HOME
    if self_update_restarting():
        return {"error": "панель уже перезапускается", "code": 409}
    with _INSTALL_LOCK:
        active = _active_install_job()
        if active:
            return {"busy": True, "code": 409, "job": _job_summary(active),
                    "error": "идёт установка компонента: %s" % (active.get("component") or "?")}
        job = _new_job("install", component="slate", target=target)
        job["kind"] = "self-update"
        job["started_at"] = time.time()
        _ACTIVE["install"] = job["id"]
    mode = install_type(home)
    try:
        info = slate_git_update(job, home) if mode == "git" else slate_zip_update(job, home)
    except SlateUpdateError as exc:
        _set_job(job, status="failed", message=str(exc), error=str(exc))
        _finish_install(job)
        return {"error": str(exc), "code": exc.code}
    except Exception as exc:
        message = "ошибка самообновления: %s" % exc
        _set_job(job, status="failed", message=message, error=str(exc))
        _finish_install(job)
        return {"error": message, "code": 500}
    if info.get("up_to_date"):
        _set_job(job, progress=100, status="done", message=info.get("message") or "обновлений нет")
        _finish_install(job)
        return {"ok": True, "restarting": False, "up_to_date": True, "job": job["id"],
                "mode": mode, "message": info.get("message") or "обновлений нет"}
    # Апдейтер обязан существовать до выхода панели. В zip-режиме первый раз его
    # может не быть (обновление с версии без Task 10) — берём копию из stage.
    updater_py = os.path.join(home, "monitor", "slate_update.py")
    if not os.path.isfile(updater_py):
        staged = os.path.join(info.get("stage") or "", "monitor", "slate_update.py")
        if os.path.isfile(staged):
            shutil.copy2(staged, updater_py)
        else:
            message = ("не найден monitor/slate_update.py: обновление невозможно, "
                       "переустановите Slate")
            _set_job(job, status="failed", message=message, error=message)
            _finish_install(job)
            _undo_update(home, mode, info)
            return {"error": message, "code": 500}
    argv_json = write_update_argv(home, argv or [], python=python or sys.executable,
                                  port=port, pid=pid)
    _set_job(job, progress=95,
             message="перезапуск… панель вернётся через несколько секунд")
    try:
        proc = spawn_updater(home=home, python=python or sys.executable, pid=pid, port=port,
                             mode=info.get("mode") or mode, stage=info.get("stage") or "",
                             backup=info.get("backup_dir") or "",
                             argv_json=argv_json, popen=popen)
    except Exception as exc:
        message = "не удалось запустить апдейтер: %s" % exc
        _set_job(job, status="failed", message=message, error=str(exc))
        _finish_install(job)
        _undo_update(home, mode, info)
        return {"error": message, "code": 500}
    job["updater_pid"] = getattr(proc, "pid", 0)
    job["status"] = "restarting"
    job["message"] = "перезапуск… панель вернётся через несколько секунд"
    _ACTIVE["install"] = ""
    _RESTARTING.update({"value": True, "mode": info.get("mode") or mode, "since": time.time()})
    return {"ok": True, "restarting": True, "job": job["id"],
            "mode": info.get("mode") or mode,
            "backup": info.get("backup") or info.get("backup_dir") or "",
            "files": info.get("files") or 0, "version": info.get("version") or "",
            "message": job["message"]}


def start_restart(mode="restart", home=None, argv=None, python="", port=0, pid=0, popen=None):
    """Перезапуск Slate через апдейтер без обновления файлов (python — применить staged)."""
    home = home or HOME
    if self_update_restarting():
        return {"error": "панель уже перезапускается", "code": 409}
    if mode == "python" and not os.path.isdir(os.path.join(home, "runtime", "python.new")):
        return {"error": "нет подготовленного Python (runtime/python.new)", "code": 400}
    argv_json = write_update_argv(home, argv or [], python=python or sys.executable,
                                  port=port, pid=pid)
    try:
        spawn_updater(home=home, python=python or sys.executable, pid=pid, port=port,
                      mode=mode, argv_json=argv_json, popen=popen)
    except Exception as exc:
        return {"error": "не удалось запустить апдейтер: %s" % exc, "code": 500}
    _RESTARTING.update({"value": True, "mode": mode, "since": time.time()})
    return {"ok": True, "restarting": True, "mode": mode,
            "message": "перезапуск… панель вернётся через несколько секунд"}


def rollback_slate(home=None):
    """Откат последнего самообновления: git reset --hard или восстановление zip-бэкапа."""
    home = home or HOME
    rec = read_update_backup(home)
    if not rec:
        return {"error": "нет точки отката: обновление ещё не выполнялось"}
    if rec.get("mode") == "git":
        rc, out = _git(["status", "--porcelain", "-uno"], home)
        if rc != 0:
            return {"error": "git недоступен: " + _git_tail(out)}
        if out.strip():
            return {"error": "есть незакоммиченные изменения: откат отменит их — "
                             "закоммитьте или отмените правки"}
        sha = str(rec.get("sha") or "")
        if not sha:
            return {"error": "в точке отката нет SHA"}
        rc, out = _git(["reset", "--hard", sha], home)
        if rc != 0:
            return {"error": "git reset --hard не удался: " + _git_tail(out)}
        _clear_update_backup(home)
        return {"ok": True, "mode": "git", "version": _git_short(sha)}
    if rec.get("mode") == "zip":
        rel = str(rec.get("dir") or "")
        base = os.path.normpath(os.path.join(home, "monitor"))
        path = os.path.normpath(os.path.join(base, rel))
        if not rel or not os.path.commonpath([path, base]) == base or not os.path.isdir(path):
            return {"error": "бэкап не найден: %s" % rel}
        try:
            count = updater.restore_backup(home, path)
        except Exception as exc:
            return {"error": "не удалось восстановить бэкап: %s" % exc}
        shutil.rmtree(path, ignore_errors=True)
        _clear_update_backup(home)
        return {"ok": True, "mode": "zip", "files": count,
                "version": str(rec.get("tag") or "")}
    return {"error": "неизвестный тип точки отката: %s" % rec.get("mode")}


# ---------------------------------------------------------------- сводка для UI

def _merge_packages(probe, entry):
    latest = (entry or {}).get("packages") or {}
    rows, updates = [], 0
    for row in probe["packages"]:
        cur = row["installed"]
        new = str(latest.get(row["dist"]) or "")
        newer = bool(cur and new and is_newer(new, cur))
        if newer:
            updates += 1
        rows.append({"name": row["name"], "dist": row["dist"],
                     "installed": cur, "latest": new, "update": newer})
    return rows, updates


def list_components(home=None):
    """GET /api/components: реестр с installed/pinned/latest/status. Сеть не трогает."""
    home = home or HOME
    pins_all = pins(home)
    cache = load_cache(home)
    items = []
    for comp in COMPONENTS:
        cid = comp["id"]
        entry = cached_latest(cid, home=home, fresh=True)
        latest_error = str((entry.get("error") or "")) if entry else ""
        if cid in ("prism", "upstream", "ik_llama"):
            eng = engines.get(cid)
            entry = {}                        # «Обновить» = пин, latest не предлагаем
            latest_error = ""
            probe = probe_engine(cid, home)
            pin_key = engines.pin_key(eng)
            pinned = str((pins_all.get(pin_key) or {}).get("version") or "") if pin_key else ""
            latest = ""
            status = component_status(probe["version"], pinned, "", installed=probe["installed"])
            installed_version = probe["version"]
            if not engines.supported(eng):
                status = "no-build"
        elif cid == "strata":
            probe = probe_strata(home)
            pinned = str((pins_all.get("strata") or {}).get("version") or "")
            latest = str(entry.get("version") or "")
            status = component_status(probe["version"], pinned, latest,
                                      installed=probe["installed"])
            installed_version = probe["version"]
        elif cid == "python":
            probe = probe_python(home)
            pinned = str((pins_all.get("python") or {}).get("version") or "")
            latest = str(entry.get("version") or "")
            status = component_status(probe["version"], pinned, latest,
                                      installed=probe["installed"])
            installed_version = probe["version"]
        elif cid == "cuda":
            probe = probe_cuda(home)
            pinned = cuda_pinned_variant(home)
            latest = str(entry.get("version") or "")
            status = component_status(probe["version"], pinned, latest,
                                      installed=probe["installed"])
            installed_version = probe["version"]
        elif cid == "packages":
            probe = probe_packages(home)
            pinned = ""
            latest = ""
            rows, updates = _merge_packages(probe, entry)
            probe["rows"], probe["updates"] = rows, updates
            installed_version = "%d/%d" % (probe["count"], probe["total"])
            if probe["count"] == 0:
                status = "missing"
            elif entry and entry.get("checked_at"):
                if updates:
                    status = "update-available"
                elif entry.get("packages"):
                    status = "up-to-date"
                else:
                    status = "unknown"
            else:
                status = "installed"
        else:                                   # slate
            probe = probe_slate(home)
            info = dict((entry or {}).get("slate") or {})
            mode = str(info.get("mode") or install_type(home))
            pinned = ""
            latest = ""
            installed_version = probe["version"]
            if mode == "zip":
                tag = _installed_zip_tag(home)
                if tag and probe["version"] == "zip":
                    installed_version = "zip " + tag
            status = str(info.get("status") or "installed")
            if self_update_restarting():
                status = "restarting"
            if info.get("status") == "update-available" and info.get("version"):
                latest = str(info["version"])
        if entry and entry.get("error") and not latest and status in ("installed", "up-to-date"):
            status = "unknown"
        item = {
            "id": cid,
            "title": comp["title"],
            "desc": comp["desc"],
            "kind": comp["kind"],
            "engine": comp["engine"],
            "installed": bool(probe.get("installed")),
            "installed_version": installed_version,
            "pinned_version": pinned,
            "latest_version": latest,
            "latest_checked": float((entry or {}).get("checked_at") or 0),
            "latest_error": latest_error,
            "status": status,
            "update_disabled": False,
            "update_note": "",
            "notes": [],
        }
        if cid == "prism":
            item["notes"] = ["при обновлении движок останавливается",
                             "bin/ сохраняется в bin.backup-<ts>"]
        elif cid == "upstream":
            item["notes"] = ["отдельный каталог engines/upstream: модель не прерывается",
                             "общие CUDA DLL (cudart/cublas) берутся из bin/",
                             "удаление движка не трогает модели и bin/"]
        elif cid == "ik_llama":
            item["notes"] = ["официальных Windows-сборок нет (релиз t0002 без ассетов)",
                             "слот остаётся в реестре: установка недоступна"]
            item["update_disabled"] = True
            item["update_note"] = "нет сборки: ik_llama.cpp не публикует Windows-релизы"
        elif cid == "strata":
            item["notes"] = ["обновление останавливает Strata CLI",
                             "tools/strata сохраняется в backup"]
        elif cid == "python":
            item["notes"] = ["если Python используется Slate, обновление применится при "
                             "перезапуске панели (самообновление Slate)"]
            item["python_staged"] = os.path.isdir(os.path.join(home, "runtime", "python.new"))
        elif cid == "packages":
            item["notes"] = ["трей перезапустится после обновления pystray/Pillow"]
            item["packages"] = probe.get("rows") or []
            item["packages_installed"] = probe.get("count") or 0
            item["packages_total"] = probe.get("total") or 0
            item["packages_updates"] = probe.get("updates") or 0
        elif cid == "cuda":
            item["notes"] = ["обновление останавливает движок (DLL заняты llama-server)",
                             "cudart/cublas DLL сохраняются в bin.backup-<ts>",
                             "ggml-cuda.dll приходит со сборкой llama.cpp"]
            variants = [str(v) for v in (entry or {}).get("variants") or []]
            if variants:
                item["notes"].append("доступные варианты: " + ", ".join(variants))
        elif cid == "slate":
            item["notes"] = ["обновление не трогает движок и модель",
                             "панель перезапустится автоматически"]
            backup = read_update_backup(home)
            item["self_update"] = {
                "mode": mode,
                "branch": str(info.get("branch") or ""),
                "upstream": str(info.get("upstream") or ""),
                "dirty": bool(info.get("dirty")),
                "behind": int(info.get("behind") or 0),
                "ahead": int(info.get("ahead") or 0),
                "zipball": str(info.get("zipball") or ""),
                "warning": str(info.get("warning") or ""),
                "error": str(info.get("error") or ""),
                "restarting": self_update_restarting(),
            }
            item["rollback_available"] = bool(backup)
            item["rollback_label"] = _backup_label(backup)
            item["latest_error"] = latest_error or str(info.get("error") or "")
        if engines.is_engine(cid):
            eng = engines.get(cid)
            item["engine_dir"] = engines.dir_path(eng, home)
            item["engine_exe"] = engines.exe_path(eng, home)
            item["engine_flavor"] = str(eng.get("flavor") or "")
            item["engine_build"] = str(eng.get("build") or "pinned")
            item["engine_repo"] = engines.repo(eng)
            item["engine_shared_cuda"] = bool(eng.get("shared_cuda"))
            item["engine_serve_slot"] = bool(eng.get("serve"))
            item["engine_active"] = cid == active_engine_id(home)
            item["engine_pin_matches"] = _pin_version_matches(pinned,
                                                              probe.get("version") or "")
            item["deletable"] = bool(engines.supported(eng) and not item["engine_active"])
        items.append(item)
    if not slate_platform.is_windows():
        items.append(_platform_note_item())
    checked = [float((cache.get("latest", {}).get(c["id"]) or {}).get("checked_at") or 0)
               for c in COMPONENTS]
    return {"components": items,
            "job": _job_summary(_active_install_job()),
            "busy": bool(_active_install_job()),
            "cache_ttl": CACHE_TTL,
            "checked_at": max(checked) if checked else 0}


def _platform_note_item():
    """Строка-примечание вместо CUDA на macOS/Linux: установки нет, гейта нет.

    Ускорение даёт сам бинарник llama.cpp (Metal на macOS), отдельного runtime,
    как CUDA на Windows, здесь не бывает. id "platform" не входит в BY_ID:
    start_install по нему отвечает «неизвестный компонент».
    """
    mac = slate_platform.is_macos()
    return {
        "id": "platform",
        "title": "Metal/CPU" if mac else "CPU",
        "desc": ("llama.cpp на macOS ускоряется Metal; CUDA-компонент — только в "
                 "Windows-сборке" if mac else
                 "llama.cpp на Linux использует CPU-сборку; CUDA-компонент — только "
                 "в Windows-сборке"),
        "kind": "info",
        "engine": False,
        "installable": False,
        "info": True,
        "installed": True,
        "installed_version": "Metal" if mac else "CPU",
        "pinned_version": "",
        "latest_version": "",
        "latest_checked": 0.0,
        "latest_error": "",
        "status": "info",
        "update_disabled": True,
        "update_note": "",
        "notes": (["Metal включён в macos-сборку llama.cpp (arm64/x64)",
                   "CUDA runtime и DLL на macOS не нужны и не ставятся"]
                  if mac else
                  ["Linux-сборка llama.cpp — CPU (или своя CUDA/ROCm сборка)",
                   "CUDA-компонент Slate ставится только на Windows"]),
    }


def get_job(job_id):
    return JOBS.get(str(job_id or ""))