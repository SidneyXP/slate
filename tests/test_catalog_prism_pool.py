#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Регрессия: пул PrismML должен быть достижим через тег HF prismml, а окно
каталога — не останавливаться на первой пустой после пост-фильтра движка странице.

Баг (шаг 2 мастера «Модель», вкладка Hugging Face):
- engine=prism искал filter=gguf: паки PrismML — длинный хвост по загрузкам,
  в топ-100 популярных GGUF всего пара Bonsai, а окно скана с fit-фильтром
  (scan_cap=60) ловила один -> «PrismML показывает 1 репозиторий».
- api_catalog_window прерывала цикл скана на первой странице, где пост-фильтр
  движка оставил 0 позиций, хотя курсор ещё остался: первая страница популярных
  GGUF целиком не-Prism -> окно пустое.

Исправление: catalog.search для engine=prism шлёт filter=prismml (тег есть у
всех репозиториев PrismML; пост-фильтр engine_hint=="prism" отбрасывает
репозитории со стандартными квантами), а цикл окна продолжает скан пустой
страницы, пока остался курсор.

Сеть не нужна: catalog._get_json/catalog.search/catalog.detail подменены.
Запуск: python tests\\test_catalog_prism_pool.py
"""
import os
import sys
import time
import urllib.parse

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "monitor"))
import slate  # noqa: E402
import slate_catalog as catalog  # noqa: E402

VRAM = 8 * 1024 ** 3
RAM = 32 * 1024 ** 3
PACK = 10 * 1024 ** 3         # ~10 ГиБ: тир fit на 8+32 ГиБ

PRISM_REPOS = ["prism-ml/Ternary-Bonsai-8B-gguf",
               "prism-ml/Ternary-Bonsai-2.5-27B-GGUF",
               "prism-ml/Bonsai-27B-gguf"]


def _params(url):
    return urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)


def test_search_prism_uses_prismml_filter():
    """T1: engine=prism должен просить у HF тег prismml, а не gguf."""
    urls = []

    def fake_get(url, timeout=20):
        urls.append(url)
        return [], {}

    orig = catalog._get_json
    catalog._get_json = fake_get
    try:
        catalog.search(engine="prism")
        assert _params(urls[-1]).get("filter") == ["prismml"], urls[-1]
        # стражи: остальные движки держат свои фильтры
        catalog.search()
        assert _params(urls[-1]).get("filter") == ["gguf"], urls[-1]
        catalog.search(engine="upstream")
        assert _params(urls[-1]).get("filter") == ["gguf"], urls[-1]
        catalog.search(engine="strata")
        assert _params(urls[-1]).get("filter") == ["strata"], urls[-1]
    finally:
        catalog._get_json = orig


def _hf_raw(repo_id, tags):
    return {"id": repo_id, "author": repo_id.split("/")[0], "downloads": 100,
            "likes": 0, "lastModified": "2026-12-01T00:00:00Z",
            "createdAt": "2026-11-01T00:00:00Z", "pipeline_tag": "text-generation",
            "gated": False, "private": False, "library_name": "gguf",
            "tags": list(tags)}


def test_mixed_page_postfilter_per_engine():
    """T2: на одной странице HF каждый движок получает только свои репозитории.

    Смешанный Strata-репозиторий (теги gguf+strata) не должен протекать в пул
    llama.cpp upstream (симптом 5), а gguf-без-prismml — в пул PrismML.
    """
    page = [_hf_raw("strata-engine/Qwen4-35B-A3B-Strata",
                    ["gguf", "strata", "text-generation"]),
            _hf_raw("prism-ml/Ternary-Bonsai-8B-gguf",
                    ["gguf", "prismml", "text-generation"]),
            _hf_raw("acme/Qwen4-GGUF", ["gguf", "text-generation"])]

    def fake_get(url, timeout=20):
        return list(page), {}

    orig = catalog._get_json
    catalog._get_json = fake_get
    try:
        d = catalog.search(engine="prism")
        assert [i["id"] for i in d["items"]] == ["prism-ml/Ternary-Bonsai-8B-gguf"], d["items"]
        d = catalog.search(engine="upstream")
        assert [i["id"] for i in d["items"]] == ["acme/Qwen4-GGUF"], d["items"]
        d = catalog.search(engine="strata")
        assert [i["id"] for i in d["items"]] == ["strata-engine/Qwen4-35B-A3B-Strata"], d["items"]
    finally:
        catalog._get_json = orig


# Пул HF: популярные GGUF в начале, паки PrismML — длинным хвостом (как в жизни:
# у Bonsai мало загрузок рядом с топ-100 GGUF).
POPULAR = ["acme/Popular-%02d" % i for i in range(10)]
POOL = POPULAR + PRISM_REPOS
ENGINE_OF = {r: "prism" for r in PRISM_REPOS}


def _detail(repo):
    """Фейковые детали HF: один PQ2_0-пак ~10 ГиБ (тир fit на 8+32 ГиБ)."""
    return {"id": repo, "siblings": [], "pipeline": "text-generation", "license": "mit",
            "downloads": 100, "created_at": "2026-12-01T00:00:00.000Z", "gated": False,
            "arch": "moe", "context_length": 32768, "engines": ["prism"],
            "engine_hint": "prism", "engine_basis": "metadata",
            "groups": [{"series": "Bonsai-PQ2_0.gguf", "quant": "PQ2_0",
                        "files": [{"name": "Bonsai-PQ2_0.gguf", "size": PACK}],
                        "total_size": PACK, "draft": False}]}


class _Handler(object):
    def __init__(self):
        self.out = None

    def _json(self, obj, status=200):
        self.out = (status, obj)
        return obj


def _window(query):
    h = _Handler()
    slate.Handler.api_catalog_window(h, {k: [v] for k, v in query.items()})
    return h.out


def test_window_continues_past_engine_empty_page():
    """T3: первая страница целиком не-Prism (пост-фильтр -> 0 позиций) не конец скана."""
    calls = []

    def fake_search(q="", pipeline="", sort="downloads", cursor="", limit=24,
                    gguf_only=True, engine=""):
        calls.append({"engine": engine, "cursor": cursor})
        start = int(cursor or 0)
        part = POOL[start:start + max(1, int(limit))]
        nxt = str(start + len(part)) if start + len(part) < len(POOL) else ""
        now = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime())
        rows = [{"id": r, "downloads": 100, "created_at": now,
                 "pipeline": "text-generation", "license": "mit", "likes": 0}
                for r in part]
        if engine:                     # эмулируем пост-фильтр движка в catalog.search
            rows = [x for x in rows if ENGINE_OF.get(x["id"]) == engine]
        return {"items": rows, "next_cursor": nxt, "engine": engine, "notice": ""}

    orig = (catalog.search, catalog.detail, slate.machine_info,
            dict(slate._ANNOT_CACHE), dict(slate._HF_BUDGET))
    catalog.search = fake_search
    catalog.detail = _detail
    slate.machine_info = lambda: {"vram_bytes": float(VRAM), "ram_bytes": float(RAM)}
    slate._ANNOT_CACHE.clear()
    slate._HF_BUDGET.update({"start": 0.0, "used": 0})
    try:
        status, d = _window({"q": "", "pipeline": "", "limit": "10", "page": "0",
                             "sort": "downloads", "fit": "vram,fit,mmap", "engine": "prism"})
        assert status == 200, d
        ids = [i["id"] for i in d["items"]]
        assert ids == PRISM_REPOS, ("паки PrismML не попали в окно", ids)
        assert len(calls) >= 2, ("скан остановился на первой пустой странице", calls)
    finally:
        (catalog.search, catalog.detail, slate.machine_info,
         cache, budget) = orig
        slate._ANNOT_CACHE.clear()
        slate._ANNOT_CACHE.update(cache)
        slate._HF_BUDGET.update(budget)


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
    print("OK")
