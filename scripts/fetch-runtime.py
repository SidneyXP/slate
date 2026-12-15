#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""fetch-runtime.py - кроссплатформенная установка рантайма Slate по пинам.

Кому: installer/mac/install.command (macOS, double-click, без root) и ручная
проверка на Linux; запускается и на Windows, но Windows-установщик остаётся на
installer/payload/fetch-runtime.ps1 (его не трогаем).

Пины: installer/pins-mac.json — единственный источник для mac (см.
_source_of_truth в файле). Windows-пин installer/pins.json живёт отдельно:
смешивать артефакты двух платформ в одном файле нельзя, иначе Windows-
установщик начнёт качать mac-архивы.

Что делает: скачивает артефакт (или берёт из --offline-dir / кэша), сверяет
SHA256, распаковывает zip (zipfile) или tar.gz (tarfile) в каталог компонента,
сохраняет exec-биты POSIX (bin/strata, runtime/python/bin/python3) и пишет
маркер runtime/.installed.json. Повторный запуск с той же версией — skip;
--force переустанавливает. Сеть — только urllib с таймаутами; при ошибке
выход 1 и понятное сообщение "[fetch-runtime] ...".
"""
import argparse
import hashlib
import json
import os
import platform as py_platform
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.error
import urllib.request
import zipfile

AGENT = "Slate-Fetch-Runtime/1.0"
HTTP_TIMEOUT = 60
MARKER_NAME = ".installed.json"
# id движков = id из реестра monitor/slate_engines.py; python — не движок
COMPONENT_ORDER = ("prism", "upstream", "python", "strata")
# Старые имена (pins-mac до миграции): llama -> prism, без перекачивания.
LEGACY_COMPONENTS = {"llama": "prism", "llama-upstream": "upstream"}
STRATA_ENTRY_NAMES = ("strata", "strata.cmd", "strata.exe", "strata.bat")


def info(message):
    sys.stderr.write("[fetch-runtime] %s\n" % message)
    sys.stderr.flush()


def fail(message):
    sys.stderr.write("[fetch-runtime] ОШИБКА: %s\n" % message)
    sys.stderr.flush()
    raise SystemExit(1)


def normalize_platform(value):
    text = str(value or "").strip().lower()
    if text.startswith("win"):
        return "nt"
    if text.startswith("darwin") or text in ("mac", "macos"):
        return "darwin"
    if text.startswith("linux"):
        return "linux"
    return text


def current_platform():
    return normalize_platform(sys.platform)


def detect_arch():
    """arm64 (Apple Silicon/aarch64) или x64; имена llama.cpp/astral."""
    machine = (py_platform.machine() or "").lower()
    if machine in ("arm64", "aarch64"):
        return "arm64"
    if machine in ("x86_64", "amd64", "x64"):
        return "x64"
    fail("неизвестная архитектура %r: укажите --arch arm64|x64" % machine)


def default_pins_path():
    repo = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(repo, "installer", "pins-mac.json")


def default_install_dir(platform_name):
    home = os.path.expanduser("~")
    if platform_name == "darwin":
        return os.path.join(home, "Applications", "Slate")
    if platform_name == "nt":
        base = os.environ.get("LOCALAPPDATA") or os.path.join(home, "AppData", "Local")
        return os.path.join(base, "Slate")
    base = os.environ.get("XDG_DATA_HOME") or os.path.join(home, ".local", "share")
    return os.path.join(base, "Slate")


_REGISTRY = None


def registry_module():
    """Реестр движков (monitor/slate_engines.py) рядом со скриптом; None — без него.

    В DMG лежит APP/scripts/fetch-runtime.py и APP/monitor/slate_engines.py;
    в репозитории — scripts/ и monitor/ на уровень выше. Каталоги движков,
    поддержка платформы и архитектуры берутся из реестра, а не из пинов.
    """
    global _REGISTRY
    if _REGISTRY is not None:
        return _REGISTRY or None
    repo = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    for cand in (os.path.join(repo, "monitor"), os.path.join(repo, "..", "monitor")):
        if os.path.isfile(os.path.join(cand, "slate_engines.py")):
            cand = os.path.abspath(cand)
            if cand not in sys.path:
                sys.path.insert(0, cand)
            try:
                import slate_engines
            except Exception as exc:           # без реестра — старый путь по extract
                info("реестр движков недоступен: %s" % exc)
                _REGISTRY = False
                return None
            _REGISTRY = slate_engines
            return _REGISTRY
    _REGISTRY = False
    return None


def canonical_component(name):
    """Имя компонента из CLI: старый llama -> prism."""
    key = str(name or "").strip().lower()
    return LEGACY_COMPONENTS.get(key, key)


def pin_key(component, pins):
    """Ключ в пинах: id движка, а для старых пинов — их прежнее имя."""
    if component in pins:
        return component
    for old, new in LEGACY_COMPONENTS.items():
        if new == component and old in pins:
            return old
    return component


def default_extract(component, registry=None):
    """Каталог компонента по реестру (движки) или по умолчанию (python/старые пины)."""
    eng = registry.get(component) if registry is not None else None
    if eng is not None:
        return tuple(eng.get("dir") or ())
    if component == "python":
        return ("runtime", "python")
    if component == "strata":
        return ("tools", "strata")
    return ("bin",)


def python_rel_path(platform_name):
    """Интерпретатор рантайма astral относительно runtime/python."""
    if platform_name == "nt":
        return ("python.exe",)
    return ("bin", "python3")


def load_pins(path):
    if not os.path.isfile(path):
        fail("файл пинов не найден: %s" % path)
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError) as exc:
        fail("не удалось прочитать пины %s: %s" % (path, exc))
    if not isinstance(data, dict):
        fail("пины %s: ожидался JSON-объект" % path)
    return data


def sha256_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(262144), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _parts(name):
    clean = str(name or "").replace("\\", "/").lstrip("/")
    parts = [p for p in clean.split("/") if p not in ("", ".")]
    if any(p == ".." for p in parts) or re.match(r"^[A-Za-z]:", clean):
        raise RuntimeError("небезопасный путь в архиве: %s" % name)
    return parts


def _chmod_like(path, mode):
    if os.name == "nt" or not mode:
        return
    try:
        if int(mode) & 0o111:
            os.chmod(path, (os.stat(path).st_mode & 0o7777) | (int(mode) & 0o777))
    except OSError:
        pass


def extract_archive(src, dest):
    """zip -> zipfile, tar.gz/tgz/tar -> tarfile.

    Симлинки tar (bin/python3 -> python3.13, версионные dylib llama.cpp)
    раскрываются в обычные файлы внутри dest: без этого не было бы ни
    интерпретатора pinned Python (install.command падает на --print-python),
    ни версионных библиотек движка. Выход за пределы dest запрещён (архивы
    и так сверяются по SHA256, но путь ссылки не доверенный); устройства и
    прочие специальные члены пропускаем.
    """
    os.makedirs(dest, exist_ok=True)
    lower = str(src).lower()
    if lower.endswith(".zip"):
        with zipfile.ZipFile(src) as zf:
            for info_ in zf.infolist():
                parts = _parts(info_.filename)
                if not parts:
                    continue
                target = os.path.join(dest, *parts)
                if info_.is_dir():
                    os.makedirs(target, exist_ok=True)
                    continue
                os.makedirs(os.path.dirname(target) or dest, exist_ok=True)
                with zf.open(info_) as rf, open(target, "wb") as wf:
                    shutil.copyfileobj(rf, wf)
                _chmod_like(target, info_.external_attr >> 16)
        return dest
    if lower.endswith((".tar.gz", ".tgz", ".tar")):
        links = []
        with tarfile.open(src, "r:*") as tf:
            for member in tf.getmembers():
                parts = _parts(member.name)
                if not parts:
                    continue
                target = os.path.join(dest, *parts)
                if member.isdir():
                    os.makedirs(target, exist_ok=True)
                    continue
                if member.issym():
                    links.append((target, member.linkname))
                    continue
                if not member.isfile():
                    continue                  # hardlink/устройства не распаковываем
                os.makedirs(os.path.dirname(target) or dest, exist_ok=True)
                src_file = tf.extractfile(member)
                if src_file is None:
                    continue
                with src_file, open(target, "wb") as wf:
                    shutil.copyfileobj(src_file, wf)
                _chmod_like(target, member.mode)
        _materialize_tar_links(dest, links)
        return dest
    raise RuntimeError("неизвестный формат архива: %s" % os.path.basename(src))


def _inside(root, path):
    """path лежит внутри root (после normpath; без выхода через ..)."""
    try:
        root_abs = os.path.normcase(os.path.abspath(root))
        path_abs = os.path.normcase(os.path.abspath(path))
        return os.path.commonpath([root_abs, path_abs]) == root_abs
    except ValueError:                         # разные диски на Windows
        return False


def _materialize_tar_links(dest, links):
    """Раскрыть tar-симлинки в обычные файлы-копии внутри dest.

    Ссылка может указывать на другой симлинк (python -> python3 -> python3.13)
    и идти в архиве раньше цели: повторяем проходы, пока есть прогресс.
    """
    pending = list(links)
    for _ in range(8):
        if not pending:
            break
        rest, progress = [], False
        for target, link in pending:
            if os.path.lexists(target):
                continue                       # реальный файл уже распакован
            if not link or os.path.isabs(link) or re.match(r"^[A-Za-z]:", link):
                continue
            candidate = os.path.normpath(os.path.join(os.path.dirname(target), link))
            if not _inside(dest, candidate):
                continue                       # выход за пределы каталога распаковки
            if os.path.isdir(candidate):
                continue                       # ссылки на каталоги не нужны
            if os.path.isfile(candidate):
                os.makedirs(os.path.dirname(target) or dest, exist_ok=True)
                shutil.copy2(candidate, target)
                progress = True
                continue
            rest.append((target, link))
        pending = rest
        if not progress:
            break


def payload_root(directory):
    """Единственная верхняя папка архива -> она; иначе сам каталог распаковки.

    Спускаемся только в «корень дистрибутива» (llama-prism-b12368-cefef7c/, python/,
    strata-control-.../). Каталоги-разделы (bin/, lib/, share/) — уже корень:
    иначе bin/strata превратился бы в tools/strata/strata.
    """
    keep = {"bin", "lib", "share", "include", "runtime", "resources"}
    try:
        names = os.listdir(directory)
    except OSError:
        return directory
    files = [n for n in names if os.path.isfile(os.path.join(directory, n))]
    dirs = [n for n in names if os.path.isdir(os.path.join(directory, n))]
    if not files and len(dirs) == 1 and dirs[0].lower() not in keep:
        return os.path.join(directory, dirs[0])
    return directory


def copy_tree(src, dest):
    os.makedirs(dest, exist_ok=True)
    for name in os.listdir(src):
        source = os.path.join(src, name)
        target = os.path.join(dest, name)
        if os.path.isdir(source):
            shutil.copytree(source, target, dirs_exist_ok=True)
        else:
            shutil.copy2(source, target)


def urllib_https_supported():
    """Умеет ли этот Python-установщик HTTPS через urllib.

    На macOS штатный python3 бывает сборкой без рабочего ssl (или с битой
    привязкой OpenSSL у сторонней поставки): тогда urllib регистрирует только
    UnknownHandler и urlopen(https://...) падает с 'unknown url type: https'.
    """
    try:
        import ssl  # noqa: F401
        import http.client
        return hasattr(http.client, "HTTPSConnection")
    except Exception:
        return False


def _curl_download(url, tmp):
    """Запасная загрузка через системный curl (macOS/Windows 10+/Linux).

    Нужна, когда python-установщик не может HTTPS (нет ssl) или не доверяет
    корневым сертификатам (python.org без Install Certificates): curl берёт
    системное хранилище. Целостность всё равно проверяется SHA256 в
    fetch_verified. Возвращает (ok, причина).
    """
    curl = shutil.which("curl")
    if not curl:
        return False, "curl не найден"
    _unlink(tmp)
    cmd = [curl, "-fL", "--silent", "--show-error", "--retry", "2",
           "--connect-timeout", "30", "--output", tmp, url]
    try:
        cp = subprocess.run(cmd, capture_output=True, text=True, timeout=HTTP_TIMEOUT * 30)
    except (OSError, subprocess.SubprocessError) as exc:
        _unlink(tmp)
        return False, str(exc)
    if cp.returncode != 0 or not os.path.isfile(tmp):
        _unlink(tmp)
        detail = (cp.stderr or cp.stdout or "").strip() or ("curl exit %s" % cp.returncode)
        return False, detail
    return True, ""


def _https_hint(exc):
    text = str(exc).lower()
    if "unknown url type" in text or "ssl" in text or "certificate" in text:
        return (". Python-установщик без рабочего HTTPS/ssl (проверьте "
                "`python3 -c \"import ssl\"`); поставьте Python с OpenSSL "
                "(python.org или: xcode-select --install)")
    return ""


def download(url, dest):
    tmp = dest + ".part"
    _unlink(tmp)
    https = str(url).lower().startswith("https://")
    if https and not urllib_https_supported():
        info("в этом Python нет HTTPS (ssl недоступен) — качаю через curl")
        ok, reason = _curl_download(url, tmp)
        if ok:
            os.replace(tmp, dest)
            return
        _unlink(tmp)
        raise RuntimeError(
            "не удалось скачать %s: python без поддержки HTTPS (ssl не "
            "импортируется: проверьте `python3 -c \"import ssl\"`), запасной "
            "curl не сработал: %s (поставьте Python с OpenSSL или Xcode CLT: "
            "xcode-select --install; либо --offline-dir)"
            % (url, reason))
    request = urllib.request.Request(url, headers={"User-Agent": AGENT})
    try:
        with urllib.request.urlopen(request, timeout=HTTP_TIMEOUT) as resp, \
                open(tmp, "wb") as fh:
            while True:
                chunk = resp.read(262144)
                if not chunk:
                    break
                fh.write(chunk)
        os.replace(tmp, dest)
    except urllib.error.HTTPError as exc:
        _unlink(tmp)
        raise RuntimeError("HTTP %s при скачивании %s" % (exc.code, url))
    except (urllib.error.URLError, OSError) as exc:
        _unlink(tmp)
        # urllib мог упасть на отсутствии ssl/недоверии CA — пробуем curl
        ok, reason = _curl_download(url, tmp)
        if ok:
            info("urllib не скачал (%s) — скачано через curl" % exc)
            os.replace(tmp, dest)
            return
        _unlink(tmp)
        raise RuntimeError("не удалось скачать %s: %s%s; запасной curl: %s "
                           "(проверьте сеть или --offline-dir)"
                           % (url, exc, _https_hint(exc), reason or "ошибка"))


def _unlink(path):
    try:
        os.remove(path)
    except OSError:
        pass


def fetch_verified(artifact, cache_dir, offline_dir="", force=False):
    """Скачать/взять из offline/кэша и сверить SHA256; вернуть путь к архиву."""
    name = artifact["file"]
    want = str(artifact.get("sha256") or "").strip().lower()
    if not re.fullmatch(r"[0-9a-f]{64}", want):
        raise RuntimeError("пин %s без корректного sha256" % name)
    os.makedirs(cache_dir, exist_ok=True)
    path = os.path.join(cache_dir, name)
    if os.path.isfile(path) and not force:
        if sha256_file(path) == want:
            info("кэш: %s" % name)
            return path
        info("кэш повреждён, перекачиваю: %s" % name)
        _unlink(path)
    offline = os.path.join(offline_dir, name) if offline_dir else ""
    if offline and os.path.isfile(offline):
        info("offline: %s" % offline)
        shutil.copy2(offline, path)
    else:
        info("скачивание: %s" % artifact["url"])
        download(artifact["url"], path)
    got = sha256_file(path)
    if got != want:
        _unlink(path)
        raise RuntimeError("sha256 не совпал: %s (ожидается %s, получен %s)"
                           % (name, want, got))
    info("sha256 ok: %s" % name)
    return path


def select_artifact(spec, arch, component):
    artifacts = [a for a in (spec.get("artifacts") or []) if isinstance(a, dict)]
    if not artifacts:
        raise RuntimeError("в пине %s нет артефактов" % component)
    chosen = [a for a in artifacts if not a.get("arch") or a.get("arch") == arch]
    if not chosen:
        raise RuntimeError("в пине %s нет артефакта под arch=%s (есть: %s)"
                           % (component, arch,
                              ", ".join(sorted({str(a.get("arch")) for a in artifacts}))))
    return chosen[0]


def _strata_entry(root):
    candidates = []
    for base, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d.lower() not in ("python", "lib", "__pycache__")]
        for name in files:
            if name.lower() in STRATA_ENTRY_NAMES:
                rel = os.path.relpath(os.path.join(base, name), root)
                parts = [p.lower() for p in rel.replace("\\", "/").split("/")[:-1]]
                rank = (0 if "bin" in parts else 1, len(parts),
                        STRATA_ENTRY_NAMES.index(name.lower()), rel.lower())
                candidates.append((rank, os.path.join(base, name)))
    return sorted(candidates)[0][1] if candidates else ""


def install_component(component, spec, artifact, install_dir, platform_name,
                      registry=None):
    """Распаковать артефакт в каталог компонента; вернуть {install info}.

    Каталог движка — из реестра (HOME/bin, HOME/engines/upstream, HOME/tools/strata),
    а не из произвольного extract пина; extract остаётся запасным путём для
    старых пинов и python.
    """
    if registry is not None and registry.get(component) is not None:
        target = registry.dir_path(registry.get(component), install_dir)
    else:
        rel = str(artifact.get("extract") or "").strip("/")
        if not rel:
            rel = "/".join(default_extract(component))
        target = os.path.join(install_dir, *[p for p in rel.split("/") if p])
    stage = tempfile.mkdtemp(prefix="slate-rt-%s-" % component, dir=install_dir)
    try:
        extracted = os.path.join(stage, "out")
        try:
            extract_archive(artifact["_path"], extracted)
        except Exception as exc:
            raise RuntimeError("распаковка %s: %s" % (artifact["file"], exc))
        root = payload_root(extracted)
        if component == "python":
            # astral: python/bin/python3 (POSIX) или python/python.exe (nt).
            # В runtime/python кладём СОДЕРЖИМОЕ верхней папки.
            os.makedirs(target, exist_ok=True)
            copy_tree(root, target)
            exe = os.path.join(target, *python_rel_path(platform_name))
            if not os.path.isfile(exe):
                raise RuntimeError("после распаковки нет интерпретатора: %s" % exe)
            if os.name != "nt":
                os.chmod(exe, os.stat(exe).st_mode | 0o755)
            entry = exe
        elif component == "strata":
            os.makedirs(target, exist_ok=True)
            copy_tree(root, target)
            entry = _strata_entry(target)
            if not entry:
                raise RuntimeError(
                    "после распаковки Strata не найдена точка входа: искали %s в %s"
                    % (", ".join(["bin/" + n for n in STRATA_ENTRY_NAMES[:1]]
                                 + list(STRATA_ENTRY_NAMES)), target))
            if os.name != "nt":
                os.chmod(entry, os.stat(entry).st_mode | 0o755)
                bin_dir = os.path.join(target, "bin")
                if os.path.isdir(bin_dir):
                    for name in os.listdir(bin_dir):
                        path = os.path.join(bin_dir, name)
                        if os.path.isfile(path):
                            os.chmod(path, os.stat(path).st_mode | 0o755)
        else:
            # llama.cpp: tar распаковывается плоско/в одну подпапку -> bin/
            os.makedirs(target, exist_ok=True)
            copy_tree(root, target)
            exe_name = "llama-server.exe" if platform_name == "nt" else "llama-server"
            exe = os.path.join(target, exe_name)
            if os.name != "nt" and os.path.isfile(exe):
                os.chmod(exe, os.stat(exe).st_mode | 0o755)
            entry = exe if os.path.isfile(exe) else ""
        return {"component": component, "entry": entry, "target": target,
                "file": artifact["file"]}
    finally:
        shutil.rmtree(stage, ignore_errors=True)


def read_marker(install_dir):
    path = os.path.join(install_dir, "runtime", MARKER_NAME)
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return {"components": {}}
    if not isinstance(data, dict) or not isinstance(data.get("components"), dict):
        return {"components": {}}
    return data


def write_marker(install_dir, marker):
    path = os.path.join(install_dir, "runtime", MARKER_NAME)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(marker, fh, ensure_ascii=False, indent=1)
    os.replace(tmp, path)
    return path


def append_runtime_log(install_dir, records):
    if not records:
        return
    logs = os.path.join(install_dir, "logs")
    os.makedirs(logs, exist_ok=True)
    path = os.path.join(logs, "runtime.json")
    data = {}
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        data = {}
    installed = list(data.get("installed") or []) if isinstance(data, dict) else []
    installed.extend(records)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump({"installed": installed, "ts": time.strftime("%Y-%m-%dT%H:%M:%S")},
                  fh, ensure_ascii=False, indent=1)


def component_installed(component, spec, artifact, install_dir, platform_name,
                        registry=None):
    """Уже стоит эта версия и файлы на месте? (skip без --force)."""
    marker = read_marker(install_dir)
    prev = (marker.get("components") or {}).get(component) or {}
    if str(prev.get("version") or "") != str(spec.get("version") or ""):
        return False
    if registry is not None and registry.get(component) is not None:
        target = registry.dir_path(registry.get(component), install_dir)
    else:
        target = os.path.join(install_dir, *[p for p in str(
            artifact.get("extract") or "").strip("/").split("/") if p])
    if component == "python":
        return os.path.isfile(os.path.join(target, *python_rel_path(platform_name)))
    if component == "strata":
        return bool(_strata_entry(target)) if os.path.isdir(target) else False
    exe_name = "llama-server.exe" if platform_name == "nt" else "llama-server"
    return os.path.isfile(os.path.join(target, exe_name))


def parse_args(argv=None):
    parser = argparse.ArgumentParser(
        description="Установка рантайма Slate по пинам (SHA256-проверка).")
    parser.add_argument("--install-dir", default="", help="каталог Slate (по умолчанию ~/Applications/Slate)")
    parser.add_argument("--pins", default="", help="pins-mac.json (по умолчанию installer/pins-mac.json)")
    parser.add_argument("--components", default=",".join(COMPONENT_ORDER),
                        help="llama,python,strata (по умолчанию все)")
    parser.add_argument("--platform", default="", help="nt|darwin|linux (по умолчанию текущая)")
    parser.add_argument("--arch", default="", help="arm64|x64 (по умолчанию текущая)")
    parser.add_argument("--offline-dir", default="", help="каталог с готовыми архивами")
    parser.add_argument("--force", action="store_true", help="переустановить даже при совпадении версии")
    parser.add_argument("--dry-run", action="store_true", help="только показать план")
    parser.add_argument("--print-python", action="store_true",
                        help="напечатать путь интерпретатора установленного рантайма")
    return parser.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)
    platform_name = normalize_platform(args.platform) or current_platform()
    install_dir = os.path.abspath(args.install_dir or default_install_dir(platform_name))
    if args.print_python:
        exe = os.path.join(install_dir, "runtime", "python",
                           *python_rel_path(platform_name))
        if not os.path.isfile(exe):
            fail("Python-рантайм не установлен: нет %s (сначала запустите "
                 "fetch-runtime.py без --print-python)" % exe)
        sys.stdout.write(exe + "\n")
        return 0
    arch = str(args.arch or "").strip().lower() or detect_arch()
    if arch not in ("arm64", "x64"):
        fail("неизвестная архитектура %r: arm64|x64" % arch)
    pins_path = args.pins or default_pins_path()
    pins = load_pins(pins_path)
    registry = registry_module()
    wanted, unknown = [], []
    for raw in str(args.components or "").split(","):
        if not raw.strip():
            continue
        component = canonical_component(raw)
        if component not in COMPONENT_ORDER or pin_key(component, pins) not in pins:
            unknown.append(raw.strip())
            continue
        wanted.append(component)
    if unknown:
        fail("неизвестные компоненты: %s" % ", ".join(unknown))
    os.makedirs(install_dir, exist_ok=True)
    os.makedirs(os.path.join(install_dir, "logs"), exist_ok=True)
    info("платформа=%s arch=%s install=%s" % (platform_name, arch, install_dir))
    marker = read_marker(install_dir)
    records = []
    for component in wanted:
        spec = pins.get(pin_key(component, pins)) or {}
        if not isinstance(spec, dict):
            fail("в пинах нет компонента %s" % component)
        version = str(spec.get("version") or "")
        eng = registry.get(component) if registry is not None else None
        if eng is not None and not registry.supported(eng, platform_name, arch):
            # движок без сборки под эту платформу/архитектуру (upstream x64,
            # Strata x64, ik_llama): честно пропускаем, остальное ставим
            info("пропуск %s: нет сборки под %s/%s (реестр)" % (component, platform_name, arch))
            continue
        try:
            artifact = select_artifact(spec, arch, component)
        except RuntimeError as exc:
            if spec.get("optional"):
                info("пропуск %s: %s" % (component, exc))
                continue
            fail(str(exc))
        if args.dry_run:
            if eng is not None:
                target = registry.dir_path(eng, install_dir)
            else:
                target = artifact.get("extract")
            info("ПЛАН %s %s -> %s" % (component, version, target))
            continue
        if not args.force and component_installed(component, spec, artifact,
                                                 install_dir, platform_name, registry):
            info("%s %s уже установлен (skip; --force для переустановки)"
                 % (component, version))
            continue
        try:
            artifact = dict(artifact)
            artifact["_path"] = fetch_verified(
                artifact,
                os.path.join(install_dir, "tools", "downloads", component),
                offline_dir=args.offline_dir, force=args.force)
            result = install_component(component, spec, artifact, install_dir,
                                       platform_name, registry)
        except RuntimeError as exc:
            fail("%s: %s" % (component, exc))
        marker.setdefault("components", {})[component] = {
            "version": version, "file": artifact["file"],
            "sha256": str(artifact.get("sha256") or "").lower(),
            "bytes": int(artifact.get("bytes") or 0),
            "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
        }
        if result.get("entry"):
            marker["components"][component]["entry"] = os.path.relpath(
                result["entry"], install_dir)
        write_marker(install_dir, marker)
        records.append({"component": component, "version": version,
                        "file": artifact["file"],
                        "sha256": str(artifact.get("sha256") or "").lower(),
                        "bytes": int(artifact.get("bytes") or 0),
                        "extract": artifact.get("extract") or ""})
        info("установлено: %s %s" % (component, version))
    if not args.dry_run:
        append_runtime_log(install_dir, records)
        write_marker(install_dir, marker)
        info("готово: %s" % install_dir)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        fail("прервано пользователем")