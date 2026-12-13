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
import subprocess
import sys
import tarfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile

import slate_provider as provider

AGENT = "Slate-Components/1.0"
CACHE_TTL = 3600.0            # час: реже дёргаем GitHub/PyPI
HTTP_TIMEOUT = 8
DOWNLOAD_TIMEOUT = 120

HOME = os.environ.get("SLATE_HOME") or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# Реестр компонентов. engine=True: установка останавливает движок и блокирует load_model.
COMPONENTS = [
    {"id": "llama", "title": "llama.cpp", "desc": "движок GGUF: llama-server",
     "engine": True, "kind": "runtime"},
    {"id": "strata", "title": "Strata", "desc": "внешний движок (stock CLI)",
     "engine": True, "kind": "runtime"},
    {"id": "python", "title": "Python", "desc": "рантайм Slate и движка",
     "engine": False, "kind": "runtime"},
    {"id": "packages", "title": "Пакеты Python",
     "desc": "pystray · Pillow · psutil · nvidia-ml-py",
     "engine": False, "kind": "packages"},
    {"id": "slate", "title": "Slate", "desc": "панель и сервер",
     "engine": False, "kind": "self"},
]
BY_ID = {c["id"]: c for c in COMPONENTS}
ENGINE_COMPONENTS = {c["id"] for c in COMPONENTS if c["engine"]}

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
    "llama": {
        "version": "b13146",
        "cuda": "13.5",
        "artifacts": [
            {"file": "llama-b13146-bin-win-cuda-13.5-x64.zip",
             "url": "https://github.com/ggml-org/llama.cpp/releases/download/b13146/llama-b13146-bin-win-cuda-13.5-x64.zip",
             "sha256": "131525629ffb25a675002e8a106d2e7f5225c74eae80a2e696d8fde6991e8b3b",
             "extract": "bin/"},
            {"file": "cudart-llama-bin-win-cuda-13.5-x64.zip",
             "url": "https://github.com/ggml-org/llama.cpp/releases/download/b13146/cudart-llama-bin-win-cuda-13.5-x64.zip",
             "sha256": "c2bf4cc202bfbaaa7a0b75f5082457c3811326947bb216059b72839d844e9cba",
             "extract": "bin/"},
            {"file": "llama-b13146-bin-win-cpu-x64.zip",
             "url": "https://github.com/ggml-org/llama.cpp/releases/download/b13146/llama-b13146-bin-win-cpu-x64.zip",
             "sha256": "8664888616ebdfbccf2c0bc0f41506631c36eaff766e220deaf40a5d8a28cdc8",
             "extract": "bin/", "cpu_fallback": True},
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
        "version": "0.2.30",
        "engine": "0.1.74",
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
_GH_STRATA = "https://api.github.com/repos/Niko1221/Strata/releases/latest"
_GH_PYTHON = "https://api.github.com/repos/astral-sh/python-build-standalone/releases/latest"
_GH_SLATE = "https://api.github.com/repos/SidneyXP/slate/releases/latest"
_PYPI = "https://pypi.org/pypi/%s/json"

# ---------------------------------------------------------------- состояние jobs

JOBS = {}                       # id -> {id,status,progress,message,log,kind,component,target}
_INSTALL_LOCK = threading.Lock()
_CHECK_LOCK = threading.Lock()
_ACTIVE = {"install": "", "check": ""}
_HOOKS = {}
_LOG_KEEP = 200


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
_SEMVER_RE = re.compile(r"^v?(\d+)(?:\.(\d+))?(?:\.(\d+))?(?:\.(\d+))?(?:\+([0-9A-Za-z.\-]+))?$")
_PY_VER_RE = re.compile(r"Python\s+(\d+\.\d+\.\d+)", re.I)


def parse_version(value):
    """'b13146' -> ('llama', 13146); '3.13.18+20261211' -> ('semver', (...), build)."""
    s = str(value or "").strip()
    m = _B_RE.match(s)
    if m:
        return ("llama", int(m.group(1)), "")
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

def _cmd(args, timeout=10):
    """(returncode, stdout+stderr) без исключений на таймауте/отсутствии файла."""
    try:
        cp = subprocess.run(args, capture_output=True, timeout=timeout)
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
    m = re.search(r"version[:\s]+(\d{4,})", text, re.I)
    if m:
        return "b" + m.group(1)
    return ""


def probe_llama(home=None):
    home = home or HOME
    exe = os.path.join(home, "bin", "llama-server.exe")
    if not os.path.isfile(exe):
        return {"installed": False, "version": "", "exe": exe}
    return {"installed": True, "version": _llama_version(exe), "exe": exe}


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
    out.append(os.path.join(home, "runtime", "python", "python.exe"))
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


def check_latest(comp, home=None):
    """Проверить последнюю версию компонента (сеть). Ошибка — в поле error, не исключение."""
    home = home or HOME
    try:
        if comp == "llama":
            rel = _get_json(_GH_LLAMA)
            return {"version": str(rel.get("tag_name") or "").strip(),
                    "assets": _release_assets(rel), "error": ""}
        if comp == "strata":
            rel = _get_json(_GH_STRATA)
            return {"version": str(rel.get("tag_name") or "").strip().lstrip("vV"),
                    "assets": _release_assets(rel), "error": ""}
        if comp == "python":
            rel = _get_json(_GH_PYTHON)
            got = _check_python_asset(rel, home)
            return {"version": got["version"], "assets": got["assets"], "error": ""}
        if comp == "slate":
            rel = _get_json(_GH_SLATE)
            return {"version": str(rel.get("tag_name") or "").strip().lstrip("vV"),
                    "assets": _release_assets(rel), "error": ""}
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

def _backup_dir(path):
    """Сдвинуть каталог в <path>.backup-<ts>; вернуть путь бэкапа ('' если нет)."""
    if not os.path.exists(path):
        return ""
    stamp = time.strftime("%Y%m%d-%H%M%S")
    backup = path + ".backup-" + stamp
    n = 1
    while os.path.exists(backup):
        backup = path + ".backup-" + stamp + "-" + str(n)
        n += 1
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
_CUDART_RE = re.compile(r"^cudart-llama-bin-win-(cuda-[\d.]+)-x64\.zip$", re.I)


def _cuda_key(version):
    return tuple(int(x) for x in re.findall(r"\d+", version or "")) or (0,)


def llama_artifacts(home, target="pinned", entry=None):
    """Артефакты llama.cpp: pinned (cuda/cpu по наличию NVIDIA) или latest-ассеты."""
    if target == "pinned":
        arts = _github_pinned_artifacts("llama", home)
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

    entry = entry or _latest_entry("llama", home, fresh=False)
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
        want_cuda = str(pins_for("llama", home).get("cuda") or "")
        main, variant = cuda[0]
        if want_cuda:
            for art, ver in cuda:
                if ver == "cuda-" + want_cuda:
                    main, variant = art, ver
                    break
        chosen.append(main)
        cuda_version = variant.split("cuda-", 1)[1]
        for art, version in sorted(cudarts, key=lambda x: _cuda_key(x[1]), reverse=True):
            if version == cuda_version:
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
    entry = _latest_entry("llama", home, fresh=False) if target == "latest" else {}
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
        exe = ""
        for root, _dirs, files in os.walk(target_dir):
            if "strata.exe" in files:
                exe = os.path.join(root, "strata.exe")
                break
        if not exe:
            raise RuntimeError("strata.exe не найден после распаковки")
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
    """astral-архив кладёт python.exe в python/: после strip_root он должен быть в корне."""
    if os.path.isfile(os.path.join(stage, "python.exe")):
        return stage
    nested = os.path.join(stage, "python")
    if os.path.isfile(os.path.join(nested, "python.exe")):
        tmp = stage + ".flat"
        if os.path.exists(tmp):
            shutil.rmtree(tmp, ignore_errors=True)
        os.makedirs(tmp)
        for name in os.listdir(nested):
            shutil.move(os.path.join(nested, name), os.path.join(tmp, name))
        shutil.rmtree(nested, ignore_errors=True)
        return tmp if os.path.isfile(os.path.join(tmp, "python.exe")) else stage
    for root, _dirs, files in os.walk(stage):
        if "python.exe" in files:
            return root
    raise RuntimeError("в архиве Python нет python.exe")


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
    target_exe = os.path.join(target_dir, "python.exe")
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
                       "перезапуске (Task 10)" % (entry.get("version") or target))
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
        if comp == "llama":
            info = _install_llama(job, target, home)
        elif comp == "strata":
            info = _install_strata(job, target, home)
        elif comp == "python":
            info = _install_python(job, target, home)
        elif comp == "packages":
            info = _install_packages(job, target, home)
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
        return {"error": "неизвестный компонент: " + (comp or "(пусто)")}
    if comp == "slate":
        return {"error": "самообновление подключается отдельно (Task 10)"}
    if target not in ("pinned", "latest"):
        return {"error": "target должен быть pinned или latest"}
    if target == "latest" and comp not in ("packages",):
        entry = _latest_entry(comp, home, fresh=False)
        if not entry.get("version"):
            return {"error": "сначала проверьте обновление: нет данных о latest-версии"}
    if target == "pinned" and comp in ("llama", "strata", "python"):
        try:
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
        if cid == "llama":
            probe = probe_llama(home)
            pinned = str((pins_all.get("llama") or {}).get("version") or "")
            latest = str(entry.get("version") or "")
            status = component_status(probe["version"], pinned, latest,
                                      installed=probe["installed"])
            installed_version = probe["version"]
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
            pinned = ""
            latest = str(entry.get("version") or "")
            installed_version = probe["version"]
            status = "installed"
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
            "update_disabled": cid == "slate",
            "update_note": ("самообновление подключается отдельно (Task 10)"
                            if cid == "slate" else ""),
            "notes": [],
        }
        if cid == "llama":
            item["notes"] = ["при обновлении движок останавливается",
                             "bin/ сохраняется в bin.backup-<ts>"]
        elif cid == "strata":
            item["notes"] = ["обновление останавливает Strata CLI",
                             "tools/strata сохраняется в backup"]
        elif cid == "python":
            item["notes"] = ["если Python используется Slate, обновление применится при перезапуске (Task 10)"]
        elif cid == "packages":
            item["notes"] = ["трей перезапустится после обновления pystray/Pillow"]
            item["packages"] = probe.get("rows") or []
            item["packages_installed"] = probe.get("count") or 0
            item["packages_total"] = probe.get("total") or 0
            item["packages_updates"] = probe.get("updates") or 0
        elif cid == "slate":
            item["notes"] = ["самообновление подключается отдельно (Task 10)"]
        items.append(item)
    checked = [float((cache.get("latest", {}).get(c["id"]) or {}).get("checked_at") or 0)
               for c in COMPONENTS]
    return {"components": items,
            "job": _job_summary(_active_install_job()),
            "busy": bool(_active_install_job()),
            "cache_ttl": CACHE_TTL,
            "checked_at": max(checked) if checked else 0}


def get_job(job_id):
    return JOBS.get(str(job_id or ""))