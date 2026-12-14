# -*- coding: utf-8 -*-
"""Реестр движков Slate: один источник правды для страницы компонентов.

Движков четыре, у каждого свой каталог установки и свой пин:

  * ``llama``          — рабочий слот ``bin/``; сейчас это форк PrismML
                         (prism-b12368-cefef7c), он один читает PQ2_0/PTQ1_0/PQ2_0M.
  * ``llama-upstream`` — официальная сборка ggml-org, отдельный каталог
                         ``engines/upstream/``: типов PrismML не знает.
  * ``ik_llama``       — ikawrakow/ik_llama.cpp, каталог ``engines/ik_llama/``.
                         Официальных Windows-сборок нет (единственный релиз
                         t0002 без ассетов), движок остаётся слотом без сборки.
  * ``strata``         — внешний движок Strata, каталог ``tools/strata/``.

Правила, которые проверяют тесты:
  * id уникальны, каталоги не пересекаются (никто не делит dir с другим движком);
  * у каждого движка есть пин (ключ в installer/pins.json) или явная пометка
    ``build: none`` — «нет сборки»;
  * общие CUDA DLL (cudart*/cublas*) живут в ``bin/`` и принадлежат слоту, а не
    движку: удаление движка не трогает ни их, ни ``models/``;
  * активный движок (тот, которым Slate запустит текущую модель) удалить нельзя.

Модуль намеренно не импортирует slate.py/slate_components.py: его зовут и
компоненты, и каталог моделей, и сами тесты.
"""
import os

import slate_platform

# build: "pinned" — ставится из пина; "none" — сборки нет (слот без установки).
ENGINES = [
    {
        "id": "llama",
        "flavor": "prismml",
        "title": "llama.cpp · PrismML",
        "desc": "форк PrismML: читает PQ2_0/PTQ1_0/PQ2_0M (Ternary-Bonsai)",
        "dir": ("bin",),
        "pin": "llama",
        "repo": "PrismML-Eng/llama.cpp",
        "exe": ("llama-server",),
        "serve": True,
        "build": "pinned",
        "platforms": ("nt", "darwin"),
        "formats": ("gguf",),
        "ggml_types": (142, 143, 145),
        "tags": ("prismml", "prism"),
        "quants": ("PQ2_0", "PTQ1_0", "PQ2_0M"),
        "shared_cuda": True,
    },
    {
        "id": "llama-upstream",
        "flavor": "upstream",
        "title": "llama.cpp · upstream",
        "desc": "официальная сборка ggml-org; типов PrismML (PQ2_0) не знает",
        "dir": ("engines", "upstream"),
        "pin": "upstream",
        "repo": "ggml-org/llama.cpp",
        "exe": ("llama-server",),
        "serve": False,
        "build": "pinned",
        "platforms": ("nt",),
        "formats": ("gguf",),
        "ggml_types": (),
        "tags": ("ggml-org", "llama.cpp", "llama-cpp"),
        "quants": (),
        "shared_cuda": True,
    },
    {
        "id": "ik_llama",
        "flavor": "ik",
        "title": "ik_llama.cpp",
        "desc": "ikawrakow/ik_llama.cpp: официальных Windows-сборок нет",
        "dir": ("engines", "ik_llama"),
        "pin": "",
        "repo": "ikawrakow/ik_llama.cpp",
        "exe": ("llama-server",),
        "serve": False,
        "build": "none",
        "platforms": (),
        "formats": ("gguf",),
        "ggml_types": (),
        "tags": ("ik_llama", "ik-llama", "ikawrakow"),
        "quants": (),
        "shared_cuda": True,
    },
    {
        "id": "strata",
        "flavor": "strata",
        "title": "Strata",
        "desc": "внешний движок (stock CLI, паки .strata)",
        "dir": ("tools", "strata"),
        "pin": "strata",
        "repo": "Niko1221/Strata",
        "exe": ("strata",),
        "serve": False,
        "build": "pinned",
        "platforms": ("nt", "darwin", "linux"),
        "formats": ("strata",),
        "ggml_types": (),
        "tags": ("strata",),
        "quants": (),
        "shared_cuda": False,
    },
]

ENGINE_IDS = tuple(e["id"] for e in ENGINES)
ENGINE_BY_ID = {e["id"]: e for e in ENGINES}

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
    """Движок рабочего слота bin/ (сейчас PrismML) — им Slate запускает GGUF."""
    for eng in ENGINES:
        if eng.get("serve"):
            return eng
    return None


def serve_engine_id():
    eng = serve_engine()
    return eng["id"] if eng else ""


def supported(engine):
    """Есть ли у движка сборка под текущую платформу (пометка «нет сборки»)."""
    if (engine or {}).get("build") == "none":
        return False
    return slate_platform.platform_name() in tuple((engine or {}).get("platforms") or ())


def dir_path(engine, home):
    """Абсолютный каталог установки движка (внутри HOME)."""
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
    """Установленный исполняемый файл движка ("", если не найден).

    У Strata бандл кладёт точку входа в bin/ (strata.cmd / strata), поэтому
    проверяем и вложенные пути, а не только корень каталога.
    """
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
    """Ключ в installer/pins.json ('' — сборки нет)."""
    return str((engine or {}).get("pin") or "")


def repo(engine):
    return str((engine or {}).get("repo") or "")


def engine_for_ggml_types(types):
    """Движок, который читает ВСЕ указанные ggml-типы ('' — ни один не читает).

    Нужно для подсказки при загрузке: тип 142 (PQ2_0) есть только у PrismML.
    Если типы обычные (в реестре они ни за кем не закреплены), предложения нет.
    """
    want = {int(t) for t in (types or ()) if str(t).strip().isdigit()}
    if not want:
        return ""
    for eng in ENGINES:
        known = {int(t) for t in (eng.get("ggml_types") or ())}
        if known and want <= known:
            return eng["id"]
    return ""


def quant_engine(quant):
    """Движок по имени кванта: PQ2_0/PTQ1_0/PQ2_0M -> PrismML, иначе ''."""
    value = str(quant or "").upper()
    if not value:
        return ""
    for eng in ENGINES:
        for name in eng.get("quants") or ():
            if name and name.upper() == value:
                return eng["id"]
    return ""


def meta_engine(tags=(), quants=(), names=(), kind=""):
    """Движок репозитория каталога и основание: ("llama", "metadata").

    Точный признак есть только у Strata (.strata-файлы, Strata-архитектура):
    остальное — эвристика по тегам HF и именам квантов, и UI обязан пометить
    её как «по метаданным». Ternary-Bonsai (PQ2_0, теги prismml + llama.cpp)
    попадает к PrismML, а не к upstream: квант сильнее тега.
    """
    tag_list = [str(t).lower() for t in (tags or ())]
    name_list = [str(n).lower() for n in (names or ())]
    if (str(kind or "").lower() == "strata"
            or any(n.endswith(".strata") for n in name_list)
            or "strata" in tag_list):
        return ("strata", "exact")
    low_quants = [str(q or "").upper() for q in (quants or ())]
    for eng in ENGINES:
        own = {str(q).upper() for q in (eng.get("quants") or ())}
        if own and any(q in own for q in low_quants):
            return (eng["id"], "metadata")
    for eng in ENGINES:
        own = [str(t).lower() for t in (eng.get("tags") or ())]
        if own and any(t in tag_list for t in own if t not in ("llama.cpp", "gguf")):
            return (eng["id"], "metadata")
    if (str(kind or "").lower() in ("gguf", "llama.cpp")
            or any(n.endswith(".gguf") for n in name_list)
            or "gguf" in tag_list):
        upstream = get("llama-upstream")
        return ((upstream or {}).get("id") or "", "metadata")
    return ("", "")


def _inside(path, root):
    """Строго внутри каталога root (сам root не считается)."""
    try:
        path = os.path.normcase(os.path.abspath(path))
        root = os.path.normcase(os.path.abspath(root))
    except (TypeError, ValueError):
        return False
    return path.startswith(root.rstrip("\\/") + os.sep)


def delete_engine(engine_id, home, active=""):
    """Удалить каталог движка: только движок — не модели и не общие CUDA DLL.

    Отказы: неизвестный движок, рабочий слот bin/ (активный), движок, которым
    Slate запустит текущую модель (active), неустановленный движок.
    """
    eng = get(engine_id)
    if not eng:
        raise EngineError("неизвестный движок: %s" % (engine_id or "(пусто)"))
    if eng_id_active(eng, active):
        raise EngineError("активный движок удалять нельзя: %s" % eng["title"], 409)
    if eng.get("serve"):
        raise EngineError("рабочий слот bin/ удалять нельзя: из него Slate запускает "
                          "модели, там же общие CUDA DLL", 409)
    path = dir_path(eng, home)
    if not _inside(path, home):
        raise EngineError("каталог движка вне HOME: %s" % path)
    if os.path.normcase(os.path.abspath(path)) == os.path.normcase(
            os.path.abspath(os.path.join(home, "models"))):
        raise EngineError("каталог движка совпал с models/: удаление отменено")
    if not os.path.isdir(path):
        raise EngineError("движок не установлен: %s" % eng["title"])
    import shutil
    shutil.rmtree(path)
    return {"engine": eng["id"], "title": eng["title"], "dir": path}


def eng_id_active(engine, active):
    """Движок и есть активный?"""
    ids_now = {str(x).strip() for x in str(active or "").split(",") if str(x).strip()}
    return str((engine or {}).get("id") or "") in ids_now
