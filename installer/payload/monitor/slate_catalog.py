#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""slate_catalog.py - каталог моделей для раздела Models в Slate.

Источники:
  * локально: скан models_dir (*.gguf, сплиты группируются в одну модель);
  * удалённо: Hugging Face Hub API - самый большой открытый реестр GGUF-моделей
    (официальные ggml-org и сообщества unsloth / bartowski / MaziyarPanahi и др.
    публикуют здесь квантованные варианты почти каждой открытой модели).
    Поиск идёт с filter=gguf, страница отдаётся курсорной пагинацией Link rel=next.

Загрузки идут серверным воркером в models_dir/<author>__<model>/ через .part3
файл с переименованием по завершении; сплит-шард качается всей серией.
"""

import json
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

import slate_engines as engine_registry

HF_API = "https://huggingface.co/api"
HF_WEB = "https://huggingface.co"
UA = {"User-Agent": "slate-catalog/0.1 (llama.cpp dashboard; python urllib)"}

REPO_RE = re.compile(r"^[A-Za-z0-9_][\w.\-]*/[A-Za-z0-9_][\w.\-]*$")

# 429 от HF: запоминаем, до какого времени нас тормозят, чтобы не долбить сервер
COOLDOWN = {"until": 0.0}


def cooldown_left():
    return max(0.0, COOLDOWN["until"] - time.time())


def valid_repo(repo):
    if not repo or not REPO_RE.match(repo):
        return False
    return all(seg not in (".", "..") for seg in repo.split("/"))
SHARD_RE = re.compile(r"-(\d+)-of-(\d+)\.gguf$", re.I)
QUANT_RE = re.compile(r"(IQ\d(?:_[A-Z0-9]+)*XXS|IQ\d(?:_[A-Z0-9]+)*_XS|IQ\d(?:_[A-Z0-9]+)*|Q\d(?:_[A-Z0-9]+)*|MXFP\d+|NVFP4|F16|BF16|F32)", re.I)


def _headers():
    h = dict(UA)
    tok = os.environ.get("HF_TOKEN")
    if tok:
        h["Authorization"] = "Bearer " + tok.strip()
    return h


def _get_json(url, timeout=20):
    left = cooldown_left()
    if left > 0:
        raise RuntimeError("Hugging Face ограничил запросы: подождите ещё %d с." % int(left + 0.9))
    req = urllib.request.Request(url, headers=_headers())
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            hdrs = {k.lower(): v for k, v in resp.headers.items()}
            return json.load(resp), hdrs
    except urllib.error.HTTPError as exc:
        if exc.code == 429:
            # HF: 500 запросов за 5 минут на анонимного клиента; Retry-After говорит, сколько ждать
            wait = exc.headers.get("Retry-After") or "300"
            try:
                COOLDOWN["until"] = time.time() + float(wait)
            except ValueError:
                COOLDOWN["until"] = time.time() + 300.0
            raise RuntimeError("Hugging Face ограничил запросы (500 за 5 минут). "
                               "Повторите через ~%s с." % wait) from None
        raise


def _link_next(hdrs):
    link = hdrs.get("link") or ""
    m = re.search(r'<([^>]+)>;\s*rel="next"', link)
    if not m:
        return ""
    q = urllib.parse.parse_qs(urllib.parse.urlsplit(m.group(1)).query)
    return (q.get("cursor") or [""])[0]


def _license(tags):
    for t in tags or []:
        if t.startswith("license:"):
            return t[8:]
    return ""


def _row(m):
    tags = [t for t in (m.get("tags") or []) if not t.startswith(("license:", "base_model", "region:"))]
    row = {"id": m.get("id") or m.get("modelId") or "", "author": m.get("author") or "",
           "downloads": m.get("downloads") or 0, "likes": m.get("likes") or 0,
           "trending": m.get("trendingScore") or 0,
           "last_modified": m.get("lastModified") or "", "created_at": m.get("createdAt") or "",
           "pipeline": m.get("pipeline_tag") or "", "license": _license(m.get("tags")),
           "gated": bool(m.get("gated")), "private": bool(m.get("private")),
           "library": m.get("library_name") or "",
           "tags": tags[:12]}
    # Классифицируем по ПОЛНОМУ списку тегов до обрезки для UI: иначе gguf/strata
    # на 13-й позиции теряются и репозиторий исчезает из поиска (filter=gguf).
    # Siblings передаём в классификацию, но не в саму строку (payload): по
    # именам файлов видно чистый control-vector-репозиторий (все GGUF - cvec,
    # весов модели нет) - такие репозитории не цель скачивания.
    row["downloadable_kind"] = downloadable_kind(dict(row, tags=tags,
                                                      siblings=m.get("siblings") or []))
    # Бейджи движка на карточке: сколько в репозитории GGUF-квантов и .strata-паков.
    # Только экспозиция сигналов — downloadable_kind выше считается как раньше.
    row["gguf_packs"], row["strata_packs"] = pack_counts(m)
    row["engines"] = engine_labels(row["gguf_packs"], row["strata_packs"], row["downloadable_kind"])
    return row


def search(q="", pipeline="", sort="downloads", cursor="", limit=24, gguf_only=True,
           engine=""):
    want = str(engine or "").strip()
    if want and not engine_registry.is_engine(want):
        raise ValueError("неизвестный движок: %s (есть: %s)"
                         % (want, ", ".join(engine_registry.ids())))
    params = {"limit": str(int(limit)), "sort": sort or "downloads", "direction": "-1", "full": "false"}
    if q:
        params["search"] = q
    if pipeline:
        params["pipeline_tag"] = pipeline
    # Паки Strata не несут тега gguf (Inkling/Hy4/Ling): фильтр gguf отрезал бы их
    # целиком. Для Strata просим у HF её тег strata — он есть у всех паков.
    if want == "strata":
        params["filter"] = "strata"
    elif want == "prism":
        # Паки PrismML — длинный хвост по загрузкам: в топ-100 популярных GGUF их
        # единицы, и окно скана видело бы один-два. Тег prismml есть у всех
        # репозиториев PrismML; пост-фильтр engine_hint=="prism" ниже отбросит
        # паки со стандартными квантами (движок по таблице квантов — upstream).
        params["filter"] = "prismml"
    elif gguf_only:
        params["filter"] = "gguf"
    if cursor:
        params["cursor"] = cursor
    url = HF_API + "/models?" + urllib.parse.urlencode(params)
    data, hdrs = _get_json(url)
    rows = []
    for raw in data:
        item = _row(raw)
        # движок считаем по сырому ответу HF: в нём есть siblings с именами квантов
        item["engine_hint"], item["engine_basis"] = engine_hint(raw)
        rows.append(item)
    items = filter_downloadable_search_items(rows)
    if want:
        items = [x for x in items if x.get("engine_hint") == want]
    notice = ""
    if want and not items:
        eng = engine_registry.get(want) or {}
        if eng.get("build") == "none" or not eng.get("quants"):
            notice = ("Фильтр по «%s»: у движка нет закреплённых квантов в реестре%s, "
                      "поэтому модели для него в выдаче Hugging Face не определить. "
                      "Слот отмечен «нет сборки» в «Компонентах»."
                      % (eng.get("title") or want,
                         " и нет официальной сборки" if eng.get("build") == "none" else ""))
        else:
            notice = ("Фильтр по «%s»: в этой выдаче нет моделей с таким движком — "
                      "измените запрос или страницу." % (eng.get("title") or want))
    return {"items": items, "next_cursor": _link_next(hdrs), "engine": want,
            "notice": notice}


def engine_hint(meta):
    """Движок репозитория и основание: ("llama", "metadata") или ("strata", "exact").

    Точный признак есть только у Strata (.strata-файлы / Strata-архитектура);
    для llama.cpp-семейства это эвристика по тегам HF и именам квантов, и UI
    обязан пометить её как «по метаданным»: типы тензоров в GGUF HF не отдаёт.
    """
    meta = meta or {}
    names = [str((s or {}).get("rfilename") or (s or {}).get("name") or "")
             for s in (meta.get("siblings") or [])]
    if not names:
        names = [str(meta.get("id") or meta.get("name") or meta.get("series") or "")]
    quants = [quant_of(n) for n in names if str(n).lower().endswith(".gguf")]
    kind = str(meta.get("downloadable_kind") or meta.get("kind") or "")
    if not kind and any(str(n).lower().endswith(".strata") for n in names):
        kind = "strata"
    low_names = [str(n or "").lower().replace("\\", "/") for n in names]
    tags_low = {str(t).lower() for t in (meta.get("tags") or ())}
    components, normal = pack_file_evidence(names)
    # Пак по составу (только компоненты) или тег самого движка (trellis TQ2_T):
    # движок Strata, даже если HF отдал gguf.architecture=qwen4exp.
    if (STRATA_TAGS & tags_low) or (components and not normal):
        return ("strata", "exact")
    hint = engine_registry.meta_engine(tags=meta.get("tags") or (), quants=quants,
                                       names=names, kind=kind)
    has_pack = any(n.endswith(".strata") and not STRATA_COMPANION_RE.search(n.rsplit("/", 1)[-1])
                   for n in low_names)
    if hint[0] == "strata" and normal and not has_pack:
        # Тег strata у обычной GGUF-модели (автор пометил репозиторий из-за
        # strata/output-head, expert-profile или драфта): бейдж detail() скажет
        # llama.cpp, значит и пул движка считает её upstream - фильтр и
        # карточка не спорят.
        return ("upstream", "metadata")
    return hint


# Кванты форка PrismML: PQ2_0 (ggml type 142) — своё имя, иначе общий QUANT_RE
# ловит внутри него «Q2_0» и модель помечается как совместимая с upstream.
PRISM_QUANT_RE = re.compile(r"(PQ2_0M|PQ2_0|PTQ1_0)", re.I)


def quant_of(filename):
    m = PRISM_QUANT_RE.search(filename or "")
    if m:
        return m.group(1).upper()
    m = QUANT_RE.search(filename or "")
    return m.group(1).upper() if m else ""


def series_of(filename):
    """Имя серии сплита: X-00001-of-00003.gguf -> X-of-N.gguf; обычный файл -> как есть."""
    return SHARD_RE.sub("-of-N.gguf", filename or "")


DRAFT_RE = re.compile(r"(dflash|-mtp|mtp[-_.]|eagle|[-_/]draft[-_.]|[._-]draft$)")


def is_draft(name):
    """Draft-голова для speculative decoding (не основная модель: нет токенайзера).

    Детект по полному пути/имени: подпапка DFlash2/ тоже ловится.
    """
    low = str(name or "").lower().replace("\\", "/")
    return bool(DRAFT_RE.search(low))


AUX_RE = re.compile(r"(mmproj|vocab|refusal|tokenizer|projector|imatrix|[-_.]ple[-_.]|cvec|control-vector|\.strata$)")
LORA_RE = re.compile(r"(?:^|[-_.])lora(?:[-_.]|$)")
# Strata Vision-пак - проектор изображений (аналог mmproj), а не модель: доли ГиБ.
STRATA_COMPANION_RE = re.compile(r"[-_.]vision[-_.]")


def is_aux(name):
    """Компаньон: mmproj/vocab/tokenizer/PLE/imatrix и LoRA-адаптеры.

    LoRA ловим и по маркеру в имени (-LoRA.gguf), и по подпапке lora/:
    имя адаптера внутри неё может маркера не содержать. Адаптер и imatrix-
    калибровка весят доли ГиБ и не являются квантами модели.
    """
    low = str(name or "").lower().replace("\\", "/")
    base = low.rsplit("/", 1)[-1]
    if AUX_RE.search(base) or LORA_RE.search(base):
        return True
    return any(LORA_RE.search(seg) for seg in low.split("/")[:-1])


# Архитектуры, которые llama.cpp не грузит вообще.
FOREIGN_ARCH = {"strata-ple", "strata"}

# Архитектура Strata dense-экспортов: qwen4exp GGUF без тензора
# per_layer_token_embd.weight (Maximilian228/Qwen3.8-Flash-Next-NVFP4-GPTQ-Strata).
STRATA_EXPORT_ARCH = "qwen4exp"

# GGUF-компоненты Strata-пака: PLE-таблица, таблица эмбеддингов, trunk пака,
# эксперты, собранные iq_pack/assemble из пака и файлы с "strata" в имени.
PACK_PART_RE = re.compile(r"(?:^|[-_./])(?:ple[-_]|token[-_]?embd|trunk\d*|experts?(?:[-_.]|$))", re.I)
PACK_DENSE_RE = re.compile(r"(?:^|[-_.])dense\.gguf$", re.I)
PACK_ASSEMBLED_RE = re.compile(r"[-_.]assembled\.gguf$", re.I)

# Теги HF, которые ставит сам движок (trellis TQ2_T читает только Strata/agention).
STRATA_TAGS = {"trellis"}


def _pack_component(name):
    """GGUF-компонент Strata-пака (ple/token-embd/trunk/experts/dense/assembled/strata)."""
    low = str(name or "").replace("\\", "/").lower()
    base = low.rsplit("/", 1)[-1]
    if not (low.endswith(".gguf") or low.endswith(".bin")):
        return False
    if is_aux(low) or is_draft(low):
        return False
    return bool(PACK_PART_RE.search(low) or PACK_DENSE_RE.search(low)
                or PACK_ASSEMBLED_RE.search(low) or "strata" in base)


def pack_file_evidence(names):
    """Состав файлов репозитория: (components, normal).

    components - GGUF-компоненты Strata-пака: ple-*.gguf, token-embd-*.gguf,
    *dense.gguf, trunk40*.gguf, experts-*.gguf, *-assembled.gguf и файлы с
    "strata" в имени (kennuardo/lethalbeats). Это не самостоятельные модели:
    llama.cpp их либо не открывает, либо они собраны инструментами Strata.
    normal - GGUF-файлы обычной модели (кандидаты llama.cpp).

    HF в gguf.architecture показывает только ОДИН файл, и у паков он бывает
    qwen4exp: по arch нельзя решать, чей это репозиторий (OrcaRouter-пак так и
    получал бейдж llama.cpp). Состав файлов сильнее тега и arch, но и он не
    всесилен: у Strata-ready моделей рядом с обычными квантами лежат
    expert-profile.bin/PLE для Strata - такие остаются llama.cpp, пока нет
    самостоятельной Strata-модели.
    """
    low = [str(n or "").replace("\\", "/").lower() for n in (names or ())]
    components = [n for n in low if _pack_component(n)]
    normal = [n for n in low if n.endswith(".gguf") and not is_aux(n)
              and not is_draft(n) and n not in components]
    return components, normal


def is_strata_export(arch="", has_per_layer_token_embd=None):
    """Strata dense-экспорт: qwen4exp GGUF без тензора per_layer_token_embd.weight.

    llama.cpp открывает qwen4exp только с per_layer_token_embd.weight - без него
    падает на check_tensor_dims (tensor not found), т.е. файл без этого тензора
    llama.cpp не откроет в принципе: это артефакт движка Strata (полные GGUF
    формата llama.cpp содержат его всегда). None - заголовок не разобран:
    не судим, статус-кво.
    """
    return str(arch or "").lower() == STRATA_EXPORT_ARCH and has_per_layer_token_embd is False


def engine_of(name="", arch="", path="", has_per_layer_token_embd=None):
    """Какой движок умеет открыть файл: llama.cpp, strata или unknown.

    AUX/companion артефакты (mmproj/vocab/tokenizer/projector/refusal/...) не являются
    runnable/downloadable target'ами — возвращаем unknown. Strata-артефакты
    (.strata / strata-ple arch / PLE в имени / qwen4exp dense-экспорт без
    per_layer_token_embd.weight) классифицируются как strata.
    """
    ref = str(name or path or "")
    low = ref.lower().replace("\\", "/").rsplit("/", 1)[-1]
    arch_low = str(arch or "").lower()
    if (low.endswith(".strata") or arch_low in FOREIGN_ARCH or "-ple-" in low
            or is_strata_export(arch=arch_low, has_per_layer_token_embd=has_per_layer_token_embd)):
        return "strata"
    if is_aux(low):
        return "unknown"
    if low.endswith(".gguf"):
        return "llama.cpp"
    return "unknown"


def is_runnable_local(path="", arch=""):
    """Локальный артефакт можно запускать через llama.cpp (не AUX, не Strata)."""
    name = str(path or "").replace("\\", "/").rsplit("/", 1)[-1]
    if not name:
        return False
    if is_aux(name):
        return False
    return engine_of(name=name, arch=arch, path=path) == "llama.cpp"


CVEC_RE = re.compile(r"(^|[-_.])(cvec|control-vector|control[-_.]vector)($|[-_.0-9])")


def _is_pure_cvec_repo(siblings):
    """Все GGUF-файлы репозитория - control-vector (cvec), весов модели нет.

    Такие репозитории (cjxzdzh/*-cvec и т.п.) нечего скачивать и запускать:
    cvec - служебный steer-файл движка Strata (сотни КБ), а не квант модели.
    Обычные «векторные» дообучения (Vector/12G/262K) под фильтр не попадают:
    в их именах нет явного токена cvec/control-vector.
    """
    names = [str((s or {}).get("rfilename") or (s or {}).get("name") or "")
             for s in (siblings or [])]
    gguf = [n for n in names if n.lower().endswith(".gguf")]
    if not gguf:
        return False
    return all(CVEC_RE.search(n.lower()) for n in gguf)


def downloadable_kind(meta):
    """Классифицирует метаданные каталога: llama.cpp, strata или '' (не цель скачивания/запуска)."""
    meta = meta or {}
    arch = str(meta.get("arch") or meta.get("architecture") or "").lower()
    engine = str(meta.get("engine") or "").lower()
    kind = str(meta.get("kind") or "").lower()
    tags = [str(t).lower() for t in (meta.get("tags") or [])]

    # Явные имена файлов (не repo id): для AUX-отсечения.
    file_name = str(meta.get("name") or meta.get("filename") or meta.get("file") or meta.get("rfilename") or meta.get("path") or "")
    file_low = file_name.lower()
    file_base = os.path.basename(file_low)

    def _looks_like_filename(v):
        v = str(v or "")
        b = os.path.basename(v.lower())
        return b.endswith(".gguf") or b.endswith(".strata") or ("/" not in v and "\\" not in v and "." in b)

    # AUX-имя файла никогда не является целью скачивания/запуска.
    if file_base and _looks_like_filename(file_name) and is_aux(file_name) and not file_base.endswith(".strata"):
        return ""

    siblings = meta.get("siblings") or []
    has_strata_pack = bool(meta.get("strata_packs")) or any(str((s or {}).get("rfilename") or "").lower().endswith(".strata") for s in siblings)
    ident = str(meta.get("name") or meta.get("id") or meta.get("repo") or "")
    ident_low = ident.lower()
    ident_base = os.path.basename(ident_low)

    # Чистый control-vector-репозиторий: все GGUF - cvec-стэиринги, весов нет.
    # Раньше тег strata на such-репозиториях давал kind=strata и они попадали
    # в выдачу как скачиваемые, хотя качать/запускать нечего.
    if not has_strata_pack and _is_pure_cvec_repo(siblings):
        return ""

    if file_low.endswith(".strata") or ident_low.endswith(".strata") or arch in FOREIGN_ARCH or engine == "strata" or kind == "strata" or has_strata_pack or ("-ple-" in ident_low) or ("strata" in tags):
        return "strata"

    # Явный положительный сигнал движка.
    if engine == "llama.cpp":
        return "llama.cpp"

    if file_low.endswith(".gguf") or ident_low.endswith(".gguf") or kind == "gguf":
        return "llama.cpp"

    if siblings:
        sib_names = [str((s or {}).get("rfilename") or (s or {}).get("name") or "") for s in siblings]
        non_aux_gguf = [n for n in sib_names if n.lower().endswith(".gguf") and not is_aux(n)]
        aux_gguf = [n for n in sib_names if n.lower().endswith(".gguf") and is_aux(n)]
        if non_aux_gguf:
            return "llama.cpp"
        if aux_gguf and not non_aux_gguf:
            return ""

    # Тег gguf — положительный сигнал (как раньше), если нет AUX-файлового доказательства.
    if "gguf" in tags:
        return "llama.cpp"

    # метаданные с GGUF-группами/размером (старый позитивный сигнал)
    if (meta.get("groups") or meta.get("gguf_groups") or meta.get("gguf_total") or meta.get("total_size")) and engine != "strata" and meta.get("runnable") is not False:
        return "llama.cpp"
    return ""



def pack_counts(meta):
    """Сколько в репозитории .strata-паков и GGUF-файлов без компаньонов.

    Нужно только для бейджей движка на карточке каталога: это те же
    положительные сигналы, что у downloadable_kind (siblings + тег strata),
    классификацию они не меняют. HF отдаёт siblings и в поиске, поэтому
    смешанный репозиторий (GGUF-кванты + Strata-паки) виден до раскрытия.
    """
    meta = meta or {}
    names = [str((s or {}).get("rfilename") or (s or {}).get("name") or "")
             for s in (meta.get("siblings") or [])]
    low = [n.lower() for n in names]
    gguf = sum(1 for n in low if n.endswith(".gguf") and not is_aux(n))
    strata = sum(1 for n in low if n.endswith(".strata")
                 and not STRATA_COMPANION_RE.search(n.rsplit("/", 1)[-1]))
    if not strata and "strata" in [str(t).lower() for t in (meta.get("tags") or [])]:
        strata = 1                      # тег — тот же сигнал, что у downloadable_kind
    return gguf, strata


def engine_labels(gguf_packs=0, strata_packs=0, kind=""):
    """Движки для бейджей: ["llama.cpp"], ["strata"], оба или [] (компаньон)."""
    out = []
    if gguf_packs or kind == "llama.cpp":
        out.append("llama.cpp")
    if strata_packs or kind == "strata":
        out.append("strata")
    return out


def is_downloadable_file(name):
    """True for a file selectable as model target (llama.cpp GGUF non-aux or Strata pack)."""
    rel = str(name or "").replace("\\", "/")
    base = os.path.basename(rel).lower()
    if not base:
        return False
    if base.endswith(".strata"):
        return not STRATA_COMPANION_RE.search(base)
    if base.endswith(".gguf") and not is_aux(rel):
        return True
    return False


def pick_downloadable_files(files):
    """Filter file list/names to downloadable targets (GGUF non-aux, .strata)."""
    out = []
    for f in (files or []):
        name = f.get("name") or f.get("rfilename") or "" if isinstance(f, dict) else str(f)
        if is_downloadable_file(name):
            out.append(f)
    return out


def filter_downloadable_search_items(items):
    """Keep only repos suitable for llama.cpp or Strata."""
    out = []
    for item in (items or []):
        # _row уже классифицировал по полным тегам — не пересчитываем по обрезанным
        kind = item["downloadable_kind"] if "downloadable_kind" in item else downloadable_kind(item)
        if kind in ("llama.cpp", "strata"):
            x = dict(item)
            x["downloadable_kind"] = kind
            out.append(x)
    return out

def detail(repo):
    if not valid_repo(repo):
        raise ValueError("Неверный id репозитория: %r" % (repo,))
    url = HF_API + "/models/" + repo + "?blobs=true"   # repo уже провалидирован: только [\w.\-/]
    m, _hdrs = _get_json(url, timeout=30)
    files = []
    packs = []
    strata_companions = []
    other = []
    for s in m.get("siblings") or []:
        name = s.get("rfilename") or ""
        low = name.lower()
        if low.endswith(".strata"):
            if STRATA_COMPANION_RE.search(low.rsplit("/", 1)[-1]):
                strata_companions.append({"name": name, "size": s.get("size") or 0})
            else:
                packs.append({"name": name, "size": s.get("size") or 0})
            continue
        if not low.endswith(".gguf"):
            # не-модельные файлы репозитория (tokenizer/*, README, config): UI
            # может предложить их позже отдельным списком, не смешивая с квантами
            other.append({"name": name, "size": s.get("size") or 0})
            continue
        files.append({"name": name, "size": s.get("size") or 0, "quant": quant_of(name),
                      "series": series_of(name), "mmproj": "mmproj" in low,
                      "draft": is_draft(name), "aux": is_aux(name),
                      "companion": is_aux(name), "engine": engine_of(name)})
    groups = {}
    for f in files:
        if f["mmproj"] or f["aux"] or f["draft"] or f["companion"]:
            continue
        g = groups.setdefault(f["series"], {"series": f["series"], "quant": f["quant"],
                                             "files": [], "total_size": 0, "draft": False})
        if f["quant"] and not g["quant"]:
            g["quant"] = f["quant"]
        g["draft"] = g["draft"] or f["draft"]
        if f["quant"] and not g["quant"]:
            g["quant"] = f["quant"]
        g["files"].append({"name": f["name"], "size": f["size"]})
        g["total_size"] += f["size"]
    for g in groups.values():
        g["files"].sort(key=lambda f: f["name"])   # первый файл группы = шард 00001
    gg = m.get("gguf") or {}
    row = _row(m)
    arch = str(gg.get("architecture") or "").lower()
    gguf_groups = sorted(groups.values(), key=lambda g: -g["total_size"])
    # Репозиторий — Strata-пак: объявил Strata-архитектуру (strata-ple/strata),
    # собран из компонентов пака (только ple/token-embd/trunk/dense/assembled,
    # без самостоятельных моделей) или помечен тегом самого движка (trellis).
    # Признак состава нужен потому, что HF в gguf.architecture отдаёт один файл:
    # у OrcaRouter-пака там qwen4exp, и все GGUF-компоненты получали бейдж
    # llama.cpp, споря с фильтром движка (item 37). Компоненты пака - не кванты
    # llama.cpp; таблица «квант -> движки» здесь неприменима - она давала бы
    # «upstream» на файлах, которые llama.cpp не грузит, и «рекомендуемый» мог
    # выбрать такой файл.
    pack_components, normal_gguf = pack_file_evidence(
        [str(s.get("rfilename") or "") for s in (m.get("siblings") or [])])
    tags_low = {str(t).lower() for t in (m.get("tags") or ())}
    # Пак: самостоятельных моделей нет, только компоненты (ple/trunk/dense/...),
    # или на репозитории тег самого движка (trellis - TQ2_T читает только Strata).
    pack_repo = bool(STRATA_TAGS & tags_low) or (bool(pack_components) and not normal_gguf)
    strata_arch = arch in FOREIGN_ARCH
    for g in gguf_groups:
        # отдельная группа-компонент (PLE/trunk) внутри Strata-ready репозитория:
        # обычные кванты рядом остаются llama.cpp
        component_group = bool(pack_components) and all(
            _pack_component(f["name"]) for f in g["files"])
        if strata_arch or pack_repo or component_group:
            g["engine"] = "strata"
            g["kind"] = "strata"
            g["runnable"] = False
        else:
            g["engine"] = "llama.cpp"
            g["kind"] = "llama.cpp"
            g["runnable"] = True
    strata_groups = []
    draft_packs = []
    for p in packs:
        if is_draft(p["name"]):
            draft_packs.append(p)   # MTP/draft-голова Strata: не модель, как и GGUF draft
            continue
        strata_groups.append({
            "series": p["name"], "quant": "STRATA",
            "files": [{"name": p["name"], "size": p["size"]}],
            "total_size": p["size"], "draft": False,
            "engine": "strata", "kind": "strata", "runnable": False,
        })
    downloadable_groups = list(gguf_groups) + strata_groups
    has_runnable_gguf = any(g["runnable"] for g in gguf_groups)
    has_strata = bool(packs) or arch in FOREIGN_ARCH or pack_repo
    if has_runnable_gguf:
        engine = "llama.cpp"
    elif has_strata:
        engine = "strata"
    else:
        engine = ""
    runnable = has_runnable_gguf
    reason = ""
    if has_strata and not has_runnable_gguf and not downloadable_groups:
        reason = "No downloadable files for llama.cpp or Strata found"
    elif has_strata and not has_runnable_gguf:
        reason = "This model is a Strata release, not runnable by llama.cpp"
    elif not downloadable_groups:
        reason = "No downloadable files for llama.cpp or Strata found (only auxiliary files)"
    row.update({"sha": m.get("sha") or "", "arch": gg.get("architecture") or "",
                "context_length": gg.get("context_length") or 0,
                "gguf_total": gg.get("total") or 0,
                "groups": downloadable_groups,
                "gguf_groups": gguf_groups,
                "engine": engine, "runnable": runnable, "reason": reason,
                "strata_packs": packs,
                "mmproj_files": [{"name": f["name"], "size": f["size"]} for f in files if f["mmproj"]],
                "draft_files": ([{"name": f["name"], "size": f["size"]} for f in files if f["draft"]]
                                + draft_packs),
                "companions": ([{"name": f["name"], "size": f["size"]} for f in files
                                if f["aux"] and not f["mmproj"] and not f["draft"]]
                               + strata_companions),
                "other_files": sorted(other, key=lambda f: f["name"]),
                "url": HF_WEB + "/" + repo})
    # Оценка влезания по всему репозиторию: Strata-репозиторий - это пак (experts + PLE +
    # MTP + dense + embd + tokenizer), а его GGUF лишь компонент пака: один dense-GGUF
    # (6 ГиБ) «влезает» куда угодно, а пак целиком - десятки-сотни ГиБ и требует 12+ ГиБ
    # VRAM. Фильтр влезания и бейджи должны считать по полному составу пака (сумма всех
    # файлов репозитория). Только у Strata-репозиториев без запускаемого llama.cpp GGUF;
    # обычные квант-репозитории и смешанные (есть runnable GGUF) не затрагиваются.
    row["strata_pack_total"] = (sum((s.get("size") or 0) for s in m.get("siblings") or [])
                                if engine == "strata" else 0)
    # какие движки реально есть в репозитории: список для бейджей на карточке
    engines = []
    for g in downloadable_groups:
        e = g.get("engine") or ("strata" if str(g.get("series") or "").lower().endswith(".strata")
                                else "llama.cpp")
        if e not in engines:
            engines.append(e)
    row["engines"] = engines
    row["downloadable_kind"] = "llama.cpp" if has_runnable_gguf else ("strata" if bool(packs) or has_strata else "")
    # keep deterministic: strata packs are downloadable as strata; gguf groups as llama.cpp
    row["downloadable"] = bool(downloadable_groups)
    # движок репозитория: точный только у Strata, остальное — «по метаданным»
    hint, basis = engine_hint(dict(m, downloadable_kind=row["downloadable_kind"]))
    row["engine_hint"] = hint
    row["engine_basis"] = basis
    for g in downloadable_groups:
        if g.get("kind") == "strata":
            g["engine_hint"], g["engine_basis"] = "strata", "exact"
        else:
            # имя кванта сильнее тегов репозитория: Q2_0 читает и upstream,
            # а PQ2_0/PTQ1_0 — только PrismML
            q_engine = engine_registry.quant_engine(g.get("quant"))
            if q_engine:
                g["engine_hint"] = q_engine
            elif g.get("quant"):
                g["engine_hint"] = "upstream"
            else:
                g["engine_hint"] = hint or "upstream"
            g["engine_basis"] = "metadata"
    return row


def fit_hint(size, vram, ram, kv_est=0):
    """Оценка «влезет ли квант на эту машину». Возвращает (ключ, подпись, тон).

    kv_est - оценка KV-кэша на целевом контексте (для локальных считается по
    заголовку GGUF в slate.py; для удалённых - эвристика в api_catalog_model)."""
    size = size or 0
    need = size + (kv_est or 0)
    if vram and size and need <= vram * 0.92:
        return ("vram", "Полностью в VRAM", "ok")
    if ram and size and need <= ram * 0.80:
        return ("ram", "Частично на GPU, остальное - RAM", "warn")
    if ram and size and need <= ram * 1.6:
        return ("mmap", "Больше RAM: только mmap-стриминг, медленно", "warn")
    return ("big", "Слишком велика для этой машины", "err")


def kv_estimate(size, ctx=32768):
    """Грубая оценка KV (q8_0) по размеру весов для удалённых моделей: ~1.8e-6 байт/токен/байт."""
    return (size or 0) * 1.8e-6 * (ctx or 0)


# ---------------------------------------------------------------- локальные

def scan_local(models_dir, weights_cls=None, active_path=""):
    """Сканирование models_dir: *.gguf группируются по серии, сплит считается одной моделью.

    weights_cls - класс Weights из slate.py (разбор заголовка GGUF), чтобы не дублировать парсер.
    Компаньоны (mmproj, PLE, токенизатор) не образуют группу, а попадают в companions
    ближайшей модели; .strata-паки показываются отдельной группой с engine="strata".
    """
    out = {}
    companions = {}
    active_series = series_of(os.path.basename(active_path)) if active_path else ""
    active_dir = os.path.dirname(active_path) if active_path else ""
    for root, dirs, names in os.walk(models_dir or ""):
        dirs[:] = [d for d in dirs if d != ".cache"]
        for name in names:
            low = name.lower()
            if not low.endswith((".gguf", ".strata")):
                continue
            path = os.path.join(root, name)
            try:
                size = os.path.getsize(path)
            except OSError:
                continue
            rel = os.path.relpath(path, models_dir) if models_dir else name
            if (low.endswith(".gguf") and ("mmproj" in low or is_aux(name))) \
                    or (low.endswith(".strata") and STRATA_COMPANION_RE.search(low)):
                companions.setdefault(root, []).append({"name": name, "path": path, "size": size})
                continue
            series = series_of(name)
            if low.endswith(".strata") and series.lower().endswith(".strata"):
                series = series[:-len(".strata")]
            key = (root.lower(), series.lower(), low.rsplit(".", 1)[-1])
            g = out.setdefault(key, {"series": series, "dir": root, "files": [],
                                     "total_size": 0, "quant": quant_of(name), "header": None,
                                     "draft": is_draft(rel), "aux": is_aux(rel)})
            g["draft"] = g["draft"] or is_draft(rel)
            g["files"].append({"name": name, "path": path, "size": size})
            g["total_size"] += size
            if not g["quant"]:
                g["quant"] = quant_of(name)
    rows = []
    seen_dirs = {os.path.normpath(g["dir"]).lower() for g in out.values()}
    for root, clist in sorted(companions.items()):
        if root.lower() in seen_dirs:
            continue
        ple = any(engine_of(c["name"]) == "strata" for c in clist)
        row = {"series": clist[0]["name"], "dir": root,
               "files": clist,
               "total_size": sum(f["size"] for f in clist), "quant": "",
               "header": None, "draft": False, "aux": True,
               "engine": "strata" if ple else "unknown",
               "runnable": False,
               "reason": "PLE-файл — модель собрана движком Strata, llama.cpp её не открывает"
                         if ple else "Вспомогательный файл (LoRA-адаптер/компаньон) — не самостоятельная модель",
               "active": False}
        rows.append(row)
    for g in out.values():
        g["files"].sort(key=lambda f: f["name"])
        g["shards"] = len(g["files"])
        g["first_path"] = g["files"][0]["path"]
        g["active"] = bool(active_path) and (g["first_path"].lower() == active_path.lower()
                                             or (root_same(g["dir"], active_dir) and active_series
                                                 and g["series"].lower() == active_series.lower()))
        arch = ""
        has_ple_embd = None
        if weights_cls is not None and g["first_path"].lower().endswith(".gguf"):
            try:
                w = weights_cls(g["first_path"])
                if w.ok:
                    arch = w.arch if w.arch not in ("quantize", "") else ""
                    has_ple_embd = getattr(w, "has_per_layer_token_embd", None)
                    g["header"] = {"name": w.name, "arch": arch, "n_layer": w.n_layer,
                                   "expert_count": w.expert_count, "moe_layers": w.moe_layers,
                                   "has_mtp": bool(getattr(w, "has_mtp", False)),
                                   "reasoning_template": bool(getattr(w, "reasoning_template", False))}
            except Exception:
                pass
        g["engine"] = engine_of(g["first_path"], arch, has_per_layer_token_embd=has_ple_embd)
        g["runnable"] = g["engine"] == "llama.cpp"
        g["reason"] = "" if g["runnable"] else (
            "Модель запускается движком Strata, llama.cpp её не открывает"
            if g["engine"] == "strata" else "Формат файла не поддерживается llama.cpp")
        g["companions"] = companions.get(g["dir"], [])
        rows.append(g)
    return sorted(rows, key=lambda r: -r["total_size"])


def root_same(a, b):
    return bool(a) and bool(b) and os.path.normpath(a).lower() == os.path.normpath(b).lower()


def delete_model_files(models_dir, paths, active=""):
    """Удалить файлы моделей внутри models_dir.

    Активный файл и остальные части его серии не трогаем. Любой другой файл
    (gguf, strata, mmproj) удаляем; занятый — сообщаем, что он занят.
    """
    base = os.path.normpath(models_dir)
    act = os.path.normpath(active).lower() if active else ""
    res = {"deleted": [], "freed_bytes": 0, "errors": [], "blocked": []}
    targets = []
    for raw in paths or []:
        path = os.path.normpath(str(raw))
        low = path.lower()
        if not low.startswith(base.lower() + os.sep):
            res["errors"].append({"path": str(raw), "error": "путь вне models_dir"})
            continue
        if not os.path.isfile(path):
            res["errors"].append({"path": str(raw), "error": "файл не найден"})
            continue
        if act and low == act:
            res["blocked"].append({"path": path, "error": "модель сейчас загружена в движок"})
            continue
        if act and os.path.dirname(low) == os.path.dirname(act) \
                and series_of(os.path.basename(low)) == series_of(os.path.basename(act)):
            res["blocked"].append({"path": path, "error": "часть серии активной модели"})
            continue
        targets.append(path)
    for path in targets:
        try:
            size = os.path.getsize(path)
            os.remove(path)
        except PermissionError:
            res["errors"].append({"path": path, "error": "Файл занят процессом — остановите движок"})
            continue
        except OSError as exc:
            res["errors"].append({"path": path, "error": str(exc)})
            continue
        res["deleted"].append(path)
        res["freed_bytes"] += size
        parent = os.path.dirname(path)
        while parent.lower().startswith(base.lower() + os.sep):
            try:
                os.rmdir(parent)           # только пустой
            except OSError:
                break
            parent = os.path.dirname(parent)
    return res


def disk_free(path):
    try:
        import shutil
        u = shutil.disk_usage(path or ".")
        return {"total": u.total, "free": u.free}
    except Exception:
        return {"total": 0, "free": 0}


# ----------------------------------------------------------------- загрузки

def _dest_dir(models_dir, repo):
    safe = re.sub(r"[^\w.\-]+", "_", repo.replace("/", "__"))
    return os.path.join(models_dir, safe)


_BAD_SEG = set('<>:"|?*')
_DRAFT_RE = re.compile(r"(dflash|-mtp|mtp[-_.]|eagle|[-_/]draft[-_.]|[._-]draft$)")


def _looks_draft(name):
    """Draft-голова (DFlash/MTP/EAGLE): не основная модель, токенайзера в файле нет."""
    return bool(_DRAFT_RE.search(str(name or "").lower().replace("\\", "/")))


def _safe_rel(name):
    """Безопасный относительный путь внутри HF-репозитория (файл или подпапка).

    Подпапки (tokenizer/chat_template.jinja, DFlash2/x.gguf) разрешены. Отбиваем
    абсолютные пути, '..', пустые сегменты, ADS/двоеточия, служебные устройства
    Windows и ведущие/хвостовые точки-пробелы в КАЖДОМ сегменте. Возвращает путь
    через '/' или '' - если имя недопустимо. Отбор model/aux-файлов делает
    вызывающий код (is_downloadable_file), здесь только безопасность пути.
    """
    rel = str(name or "").replace("\\", "/")
    if not rel or rel.startswith("/") or ":" in rel:
        return ""
    parts = []
    for seg in rel.split("/"):
        if seg in ("", ".", "..") or seg != seg.strip(" ."):
            return ""
        if any(ch in _BAD_SEG or ord(ch) < 32 for ch in seg):
            return ""
        if re.match(r"^(con|prn|aux|nul|com[1-9]|lpt[1-9])(\.|$)", seg, re.I):
            return ""
        parts.append(seg)
    return "/".join(parts)


def companion_file_names(d):
    """Имена компаньонов/не-модельных файлов из detail(): other_files + aux-списки.

    Только по этим именам API может вывести разрешение компаньона без явного
    companions=true: other_files (tokenizer/*, README, config.json) и
    собственные списки detail() - companions (aux GGUF), mmproj_files,
    draft_files. Небезопасные/пустые имена отбрасывает тот же _safe_rel.
    """
    names = set()
    for key in ("other_files", "companions", "mmproj_files", "draft_files"):
        for f in ((d or {}).get(key) or []):
            name = (f.get("name") if isinstance(f, dict) else f) or ""
            rel = _safe_rel(name)
            if rel:
                names.add(rel)
    return names


def _request_names(files):
    """Нормализованные имена из payload files; None, если есть недопустимое имя."""
    out = []
    for f in files or []:
        name = (f.get("name") if isinstance(f, dict) else f) or ""
        rel = _safe_rel(name)
        if not rel:
            return None
        out.append(rel)
    return out


def has_companion_files(files):
    """True, если среди запрошенных имён есть не-модельный файл (компаньон/aux)."""
    names = _request_names(files)
    if not names:
        return False
    return any(not is_downloadable_file(n) for n in names)


def companions_listed(repo, files):
    """True, если КАЖДОЕ запрошенное имя есть в other_files/aux-наборе detail(repo).

    Послабление только для запросов целиком из известных компаньонов: смешанный
    запрос (модель + компаньон) требует явного companions=true. Ходит в HF
    (detail) - вызывающий код сам решает, когда этот запрос допустим.
    """
    names = _request_names(files)
    if not names:
        return False
    return set(names) <= companion_file_names(detail(repo))


class Downloads:
    """Очередь загрузок GGUF с Hugging Face: один воркер, .part3 -> rename, отмена по чанкам."""

    def __init__(self, models_dir):
        self.models_dir = models_dir
        self.lock = threading.Lock()
        self.jobs = {}
        self.queue = []
        self.seq = 0
        self.worker = None

    def start(self, repo, files, allow_companions=False):
        """files: [{'name': 'x.gguf', 'size': 123}] или список имён. Возвращает job.

        allow_companions=True разрешает только явно перечисленные компаньоны
        (tokenizer/*, PLE/MTP/mmproj GGUF, README и т.п.): воркер качает их как
        обычные файлы в папку репозитория (подпапки, .part-slate, размер,
        отмена), но они не становятся моделью и не меняют классификацию
        каталога. Без флага поведение прежнее: не-модельный файл - ValueError.
        """
        if not valid_repo(repo):
            raise ValueError("Неверный id репозитория: %r" % (repo,))
        norm = []
        for f in files or []:
            if isinstance(f, dict):
                name, size = f.get("name") or "", int(f.get("size") or 0)
            else:
                name, size = str(f), 0
            clean = _safe_rel(name)
            if not clean:
                raise ValueError("Недопустимое имя файла: %r" % (name,))
            companion = not is_downloadable_file(clean)
            if companion and not allow_companions:
                raise ValueError("Файл-компаньон %r требует явного разрешения (allow_companions)"
                                 % (name,))
            norm.append({"name": clean, "size": size, "companion": companion})
        if not norm:
            raise ValueError("Не выбран ни одного файла")
        need = sum(f["size"] for f in norm)
        free = disk_free(self.models_dir)["free"]
        if need and free and need > free * 0.95:
            raise ValueError("Не хватает места на диске: нужно %.1f ГиБ, свободно %.1f ГиБ"
                             % (need / 1024 ** 3, free / 1024 ** 3))
        with self.lock:
            self.seq += 1
            job = {"id": "dl_%03d" % self.seq, "repo": repo, "files": norm,
                   "companions": [f["name"] for f in norm if f["companion"]],
                   "dest_dir": _dest_dir(self.models_dir, repo),
                   "total": sum(f["size"] for f in norm), "done": 0,
                   "status": "queued", "current": "", "error": "",
                   "started": time.time(), "finished": None, "_cancel": False}
            self.jobs[job["id"]] = job
            self.queue.append(job["id"])
            if self.worker is None or not self.worker.is_alive():
                self.worker = threading.Thread(target=self._run, daemon=True, name="slate-dl")
                self.worker.start()
            return self._pub(job)

    def list(self):
        with self.lock:
            jobs = sorted(self.jobs.values(), key=lambda j: -j["started"])[:12]
            return [self._pub(j) for j in jobs]

    def cancel(self, job_id):
        with self.lock:
            job = self.jobs.get(job_id or "")
            if job and job["status"] in ("queued", "running"):
                job["_cancel"] = True
                if job["status"] == "queued":
                    job["status"] = "cancelled"
                    job["finished"] = time.time()
                return True
            return False

    @staticmethod
    def _pub(job):
        total, done = job["total"], job["done"]
        return {"id": job["id"], "repo": job["repo"], "status": job["status"],
                "files": [f["name"] for f in job["files"]], "dest_dir": job["dest_dir"],
                "companions": [f["name"] for f in job["files"] if f.get("companion")],
                "total": total, "done": done,
                "percent": round(done * 100.0 / total, 1) if total else None,
                "current": job["current"], "error": job["error"],
                "started": job["started"], "finished": job["finished"]}

    def _run(self):
        while True:
            with self.lock:
                if not self.queue:
                    # снимаем ссылку на себя ПОД тем же локом, под которым start()
                    # решает поднимать нового воркера: иначе задание могло попасть
                    # в очередь уже умирающему потоку и зависнуть в queued
                    self.worker = None
                    return
                job = self.jobs.get(self.queue.pop(0))
            if job is None or job["status"] == "cancelled":
                continue
            self._fetch(job)

    def _fetch(self, job):
        os.makedirs(job["dest_dir"], exist_ok=True)
        with self.lock:
            job["status"] = "running"
        try:
            for f in job["files"]:
                if job.get("_cancel"):
                    raise InterruptedError("отменено пользователем")
                name = f["name"]
                with self.lock:
                    job["current"] = name
                url = (HF_WEB + "/" + job["repo"] + "/resolve/main/"
                       + urllib.parse.quote(name))
                rel_path = name.replace("/", os.sep)
                part_path = os.path.join(job["dest_dir"], rel_path + ".part-slate")
                final_path = os.path.join(job["dest_dir"], rel_path)
                os.makedirs(os.path.dirname(part_path), exist_ok=True)
                expected = f["size"] or 0
                have = os.path.getsize(part_path) if os.path.isfile(part_path) else 0
                if expected and have == expected:
                    os.replace(part_path, final_path)
                    with self.lock:
                        job["done"] += have
                    continue
                resume_from = have if (expected and 0 < have < expected) else 0
                hdrs = _headers()
                if resume_from:
                    hdrs["Range"] = "bytes=%d-" % resume_from
                req = urllib.request.Request(url, headers=hdrs)
                resp = urllib.request.urlopen(req, timeout=60)
                append = bool(resume_from) and resp.getcode() == 206
                if append:
                    with self.lock:
                        job["done"] += resume_from
                with resp, open(part_path, "ab" if append else "wb") as fh:
                    while True:
                        if job.get("_cancel"):
                            raise InterruptedError("отменено пользователем")
                        chunk = resp.read(262144)
                        if not chunk:
                            break
                        fh.write(chunk)
                        with self.lock:
                            job["done"] += len(chunk)
                got = os.path.getsize(part_path)
                if f["size"] and got != f["size"]:
                    raise IOError("%s: ожидалось %d байт, получено %d (обрыв?)"
                                  % (name, f["size"], got))
                os.replace(part_path, final_path)
            with self.lock:
                job["status"] = "done"
                job["finished"] = time.time()
                job["current"] = ""
        except InterruptedError as exc:
            with self.lock:
                job["status"] = "cancelled"
                job["error"] = str(exc)
                job["finished"] = time.time()
                job["current"] = ""
        except Exception as exc:
            with self.lock:
                job["status"] = "error"
                job["error"] = "%s: %s" % (exc.__class__.__name__, exc)
                job["finished"] = time.time()
                job["current"] = ""