# -*- coding: utf-8 -*-
"""Реестр движков Slate: один источник правды для компонентов, каталога и UI.

Движков четыре, у каждого свой каталог установки и свой ключ пина (= id):

  * ``prism``    — форк PrismML, рабочий слот ``bin/`` (prism-b12368-cefef7c):
                   только он читает PQ2_0/PTQ1_0/PQ2_0M (Ternary-Bonsai).
  * ``upstream`` — официальная сборка ggml-org в ``engines/upstream/`` (b13265).
  * ``ik_llama`` — ikawrakow/ik_llama.cpp в ``engines/ik_llama/``; официальных
                   Windows-сборок нет (единственный релиз t0002 без ассетов),
                   слот остаётся с пометкой «нет сборки».
  * ``strata``   — внешний движок Strata в ``tools/strata/``.

Здесь же живёт таблица «квант -> движки» и ggml-типы: критерий
«PQ2_0 читает только PrismML» задан один раз, а не размазан по UI и парсеру.
HF-теги — только fallback, когда квант незнаком таблице.

Всё, что нужно снаружи: ENGINES, get/ids, dir_path/dirs, exe_names/find_exe,
installed, pin_key/repo, engines_for_quant/engines_for_ggml_types/quant_engine,
quant_for_ggml_type, meta_engine, engine_for_exe, delete_engine.
"""
import os
import re
import shutil
import time

import slate_platform

# Таблица «квант -> движки» и ggml-типы — данные реестра: критерий
# «PQ2_0 читает только PrismML» задан один раз и здесь же попадает в записи
# движков (ggml_types+quants идут парами) и в фильтр каталога.
_PRISM_ONLY_TYPES = ((142, "PQ2_0"), (143, "PTQ1_0"), (145, "PQ2_0M"))
STANDARD_GGML_TYPE_NAMES = {41: "Q1_0", 42: "Q2_0", 43: "Q3_0"}
GGML_TYPES = dict(STANDARD_GGML_TYPE_NAMES)
GGML_TYPES.update(dict(_PRISM_ONLY_TYPES))
STANDARD_QUANTS = (
    "Q1_0", "Q2_0", "Q2_K", "Q2_K_S", "Q3_0", "Q3_K", "Q3_K_S", "Q3_K_M", "Q3_K_L",
    "Q4_0", "Q4_1", "Q4_K", "Q4_K_S", "Q4_K_M", "Q5_0", "Q5_1", "Q5_K", "Q5_K_S",
    "Q5_K_M", "Q6_K", "Q8_0", "Q8_K",
    "IQ1_S", "IQ1_M", "IQ2_XXS", "IQ2_XS", "IQ2_S", "IQ2_M", "IQ3_XXS", "IQ3_XS",
    "IQ3_S", "IQ3_M", "IQ4_NL", "IQ4_XS", "MXFP4", "MXFP8", "NVFP4", "F16", "BF16",
    "F32", "TQ1_0", "TQ2_0",
)
QUANT_ENGINES = {q: ("upstream", "prism") for q in STANDARD_QUANTS}
QUANT_ENGINES.update({q: ("prism",) for _tid, q in _PRISM_ONLY_TYPES})

# build: "pinned" — ставится из installer/pins.json; "none" — сборки нет.
# enabled False: слот виден, но установка недоступна (нет официальных сборок).
ENGINES = [
    {
        "id": "prism",
        "flavor": "prismml",
        "title": "llama.cpp · PrismML",
        "desc": "форк PrismML: читает PQ2_0/PTQ1_0/PQ2_0M (Ternary-Bonsai)",
        "dir": ("bin",),
        "repo": "PrismML-Eng/llama.cpp",
        "exe": ("llama-server",),
        "serve": True,
        "build": "pinned",
        "enabled": True,
        "platforms": ("nt", "darwin"),
        "arches": {"nt": ("x64",), "darwin": ("arm64", "x64")},
        "formats": ("gguf",),
        "ggml_types": tuple(t for t, _q in _PRISM_ONLY_TYPES),
        "quants": tuple(q for _t, q in _PRISM_ONLY_TYPES),
        "shared_cuda": True,
    },
    {
        "id": "upstream",
        "flavor": "upstream",
        "title": "llama.cpp · upstream",
        "desc": "официальная сборка ggml-org; типов PrismML (PQ2_0) не знает",
        "dir": ("engines", "upstream"),
        "repo": "ggml-org/llama.cpp",
        "exe": ("llama-server",),
        "serve": False,
        "build": "pinned",
        "enabled": True,
        "platforms": ("nt", "darwin"),
        "arches": {"nt": ("x64",), "darwin": ("arm64",)},
        "formats": ("gguf",),
        "ggml_types": (),
        "quants": (),
        "shared_cuda": False,
    },
    {
        "id": "ik_llama",
        "flavor": "ik",
        "title": "ik_llama.cpp",
        "desc": "ikawrakow/ik_llama.cpp: официальных Windows-сборок нет",
        "dir": ("engines", "ik_llama"),
        "repo": "ikawrakow/ik_llama.cpp",
        "exe": ("llama-server",),
        "serve": False,
        "build": "none",
        "enabled": False,
        "platforms": (),
        "arches": {},
        "formats": ("gguf",),
        "ggml_types": (),
        "quants": (),
        "shared_cuda": False,
    },
    {
        "id": "strata",
        "flavor": "strata",
        "title": "Strata",
        "desc": "внешний движок (stock CLI, паки .strata)",
        "dir": ("tools", "strata"),
        "repo": "Niko1221/Strata",
        "exe": ("strata",),
        "serve": False,
        "build": "pinned",
        "enabled": True,
        "platforms": ("nt", "darwin", "linux"),
        "arches": {"nt": ("x64",), "darwin": ("arm64",)},
        "formats": ("strata",),
        "ggml_types": (),
        "quants": (),
        "shared_cuda": False,
    },
]

ENGINE_IDS = tuple(e["id"] for e in ENGINES)
ENGINE_BY_ID = {e["id"]: e for e in ENGINES}

# Общие CUDA DLL: принадлежат зипу cudart, а не движку, — удаление их не трогает.
SHARED_DLL_RE = re.compile(r"^(?:cudart|cublas)[^\\/]*\.dll$", re.I)

# Точки входа Strata в бандле (bin/strata.cmd и т.п.): порядок — платформенный.
_STRATA_ENTRIES = ("bin/strata.cmd", "bin/strata.exe", "bin/strata",
                   "strata.cmd", "strata.exe", "strata", "bin/strata.bat")


class EngineError(RuntimeError):
    """Понятный отказ операции с движком (код уходит в HTTP-ответ)."""

    def __init__(self, message, code=400):
        RuntimeError.__init__(self, message)
        self.code = int(code)


def get(engine_id):
    """Запись реестра по id (None — если это не движок)."""
    return ENGINE_BY_ID.get(str(engine_id or "").strip())


def is_engine(engine_id):
    return get(engine_id) is not None


def ids():
    return list(ENGINE_IDS)


def serve_engine():
    """Движок рабочего слота bin/ (сейчас PrismML): из него стартует GGUF."""
    for eng in ENGINES:
        if eng.get("serve"):
            return eng
    return None


def serve_engine_id():
    eng = serve_engine()
    return eng["id"] if eng else ""


def supported(engine, platform_name=None, arch=""):
    """Есть ли у движка сборка под платформу (и архитектуру) и разрешена ли установка.

    platform_name None — текущая платформа. arch пустой — архитектуру не
    проверяем (страница компонентов на Windows); fetch-runtime.py передаёт
    arm64/x64, поэтому upstream на Intel Mac и Strata на Intel Mac честно
    считаются неподдерживаемыми.
    """
    if not engine or not engine.get("enabled", True):
        return False
    if (engine or {}).get("build") == "none":
        return False
    name = platform_name or slate_platform.platform_name()
    if name not in tuple((engine or {}).get("platforms") or ()):
        return False
    if arch:
        allowed = ((engine or {}).get("arches") or {}).get(name)
        if allowed is not None and str(arch).lower() not in tuple(allowed):
            return False
    return True


def dir_path(engine, home):
    """Абсолютный каталог установки движка (части пути — из реестра, корень — HOME)."""
    home = str(home or "")
    return os.path.normpath(os.path.join(home, *tuple((engine or {}).get("dir") or ())))


def dirs(home):
    """id -> каталог: реестр в готовом для страницы компонентов виде."""
    return {eng["id"]: dir_path(eng, home) for eng in ENGINES}


def exe_names(engine):
    """Имена исполняемых файлов движка для текущей платформы."""
    if (engine or {}).get("flavor") == "strata":
        return tuple(slate_platform.strata_entry_names())
    return tuple(slate_platform.exe_name(base) for base in
                 ((engine or {}).get("exe") or ()))


def exe_path(engine, home):
    """Ожидаемый путь главного исполняемого файла (даже если его нет)."""
    names = exe_names(engine)
    return os.path.join(dir_path(engine, home), names[0]) if names else ""


def find_exe(engine, home):
    """Установленный исполняемый файл движка ("", если не найден)."""
    root = dir_path(engine, home)
    if (engine or {}).get("flavor") == "strata":
        for rel in _STRATA_ENTRIES:
            cand = os.path.join(root, *rel.replace("/", os.sep).split(os.sep))
            if os.path.isfile(cand):
                return cand
        return ""
    for name in exe_names(engine):
        cand = os.path.join(root, name)
        if os.path.isfile(cand):
            return cand
    return ""


def installed(engine, home):
    """Движок установлен в свой каталог?"""
    return bool(find_exe(engine, home))


def pin_key(engine):
    """Ключ в installer/pins.json (он же id движка)."""
    return str((engine or {}).get("id") or "")


def repo(engine):
    return str((engine or {}).get("repo") or "")


def engine_for_exe(exe, home):
    """Движок по пути исполняемого файла из конфигурации сервера ('' — чужой)."""
    raw = str(exe or "").strip().strip('"')
    if not raw:
        return ""
    target = os.path.normcase(os.path.abspath(raw))
    for eng in ENGINES:
        root = os.path.normcase(os.path.abspath(dir_path(eng, home)))
        if target.startswith(root + os.sep):
            return eng["id"]
    return ""


def quant_for_ggml_type(tid):
    return GGML_TYPES.get(int(tid)) if str(tid).strip().isdigit() else ""


def engines_for_quant(quant):
    """Движки, читающие квант, по предпочтению (()); квант неизвестен таблице."""
    key = str(quant or "").strip().upper()
    return tuple(QUANT_ENGINES.get(key) or ())


def is_prism_only(quant):
    """Квант читает только PrismML (PQ2_0/PTQ1_0/PQ2_0M)."""
    return engines_for_quant(quant) == ("prism",)


def quant_engine(quant):
    """Первый движок таблицы для кванта ('' — кванта нет в таблице)."""
    eng = engines_for_quant(quant)
    return eng[0] if eng else ""


def engines_for_ggml_types(types):
    """Движки, которые прочтут ВСЕ указанные ggml-типы, в порядке реестра.

    Типы, которых нет в GGML_TYPES, считаются обычными (их знают все сборки):
    таблица хранит только то, что отличает движки. () — не подходит ни один.
    """
    wanted = []
    for t in types or ():
        try:
            tid = int(t)
        except (TypeError, ValueError):
            continue
        quant = GGML_TYPES.get(tid)
        if quant:
            wanted.append(quant)
    allowed = [eng["id"] for eng in ENGINES if eng.get("formats") and "gguf" in eng["formats"]
               and eng.get("enabled", True)]
    if not wanted:
        return ()
    for quant in wanted:
        support = engines_for_quant(quant)
        if not support:
            continue
        allowed = [eid for eid in allowed if eid in support]
    if wanted and not allowed:
        return ()
    return tuple(allowed)


def engine_for_ggml_types(types):
    """Один (первый по реестру) движок, читающий все типы ('' — нет такого)."""
    got = engines_for_ggml_types(types)
    return got[0] if got else ""


def meta_engine(tags=(), quants=(), names=(), kind=""):
    """Движок репозитория каталога и основание: ("prism", "metadata").

    Сначала таблица квантов (данные реестра), HF-теги — только fallback для
    незнакомого кванта. Точный признак есть только у Strata (.strata-файлы).
    """
    tag_list = [str(t).lower() for t in (tags or ())]
    name_list = [str(n).lower() for n in (names or ())]
    if (str(kind or "").lower() == "strata"
            or any(n.endswith(".strata") for n in name_list)
            or "strata" in tag_list):
        return ("strata", "exact")
    for quant in quants or ():
        eid = quant_engine(quant)
        if eid:
            return (eid, "metadata")
    if any(t in tag_list for t in ("prismml", "prism")):
        return ("prism", "metadata")
    if any(t in tag_list for t in ("ik_llama", "ik-llama", "ikawrakow")):
        return ("ik_llama", "metadata")
    if (str(kind or "").lower() in ("gguf", "llama.cpp")
            or any(n.endswith(".gguf") for n in name_list)
            or "gguf" in tag_list):
        return ("upstream", "metadata")
    return ("", "")


def _inside(path, root):
    """Строго внутри каталога root (сам root не считается)."""
    try:
        path = os.path.normcase(os.path.abspath(path))
        root = os.path.normcase(os.path.abspath(root))
    except (TypeError, ValueError):
        return False
    return path.startswith(root.rstrip("\\/") + os.sep)


def _rmtree_keep_shared(root):
    """Удалить дерево, оставив общие CUDA DLL (cudart*/cublas*).

    Возвращает (удалено файлов, [имена оставленных DLL]).
    """
    removed, kept = 0, []
    for base, dirs, files in os.walk(root, topdown=False):
        for name in files:
            path = os.path.join(base, name)
            if SHARED_DLL_RE.match(name):
                kept.append(path)
                continue
            os.remove(path)
            removed += 1
        for name in dirs:
            dpath = os.path.join(base, name)
            try:
                os.rmdir(dpath)
            except OSError:
                pass
    return removed, kept


def delete_engine(engine_id, home, active="", now=None):
    """Удалить каталог движка: только движок — не модели и не общие CUDA DLL.

    Порядок: сначала переименовать каталог в ``<dir>.deleting-<ts>`` (атомарно;
    если файлы держит процесс — отказ «остановите сервер», ничего не удалено),
    потом удалить содержимое. Общие cudart/cublas DLL остаются на месте.
    Активный движок (из конфигурации сервера) удалять нельзя.
    """
    eng = get(engine_id)
    if not eng:
        raise EngineError("неизвестный движок: %s" % (engine_id or "(пусто)"))
    active_ids = {str(x).strip() for x in str(active or "").split(",") if str(x).strip()}
    if eng["id"] in active_ids:
        raise EngineError("активный движок удалять нельзя: %s" % eng["title"], 409)
    path = dir_path(eng, home)
    if not _inside(path, home):
        raise EngineError("каталог движка вне HOME: %s" % path)
    models = os.path.join(str(home), "models")
    if os.path.normcase(os.path.abspath(path)) == os.path.normcase(os.path.abspath(models)):
        raise EngineError("каталог движка совпал с models/: удаление отменено")
    if not os.path.isdir(path):
        raise EngineError("движок не установлен: %s" % eng["title"])
    tomb = "%s.deleting-%d" % (path, int(now if now is not None else time.time()))
    try:
        os.rename(path, tomb)
    except OSError as exc:
        raise EngineError("файлы движка заняты процессом: остановите сервер и повторите (%s)"
                          % exc, 409)
    removed, kept = _rmtree_keep_shared(tomb)
    if kept:
        os.makedirs(path, exist_ok=True)
        for src in kept:
            shutil.move(src, os.path.join(path, os.path.basename(src)))
    try:
        shutil.rmtree(tomb, ignore_errors=False)
    except OSError:
        shutil.rmtree(tomb, ignore_errors=True)
    return {"engine": eng["id"], "title": eng["title"], "dir": path,
            "removed": removed, "kept": [os.path.basename(x) for x in kept]}

