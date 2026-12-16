#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Регрессия: фильтр движка в мастере должен сужать ПУЛ поиска HF, а не страницу.

Баг: /api/catalog/window всегда искал pipeline=text-generation&filter=gguf, а
движок применялся только на клиенте к уже нарезанной странице. Из популярных
GGUF под Strata подходил один Qwen4-35B (у него есть тег gguf из-за PLE), а
паки Inkling/Hy4/Ling не несут тега gguf и не попадали в кандидаты вовсе.
Теперь engine= уходит на сервер, и поиск Strata идёт по тегу HF strata.

Сеть не нужна: catalog._get_json/catalog.search/catalog.detail подменены.
Запуск: python tests\\test_catalog_window_engine.py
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
PACK = 10 * 1024 ** 3         # ~10 ГиБ: не в VRAM, но влезает в VRAM+RAM -> fit

STRATA = ["strata-engine/Inkling-2-Mini-Strata", "strata-engine/Qwen4-35B-A3B-Strata",
          "strata-engine/Ling-3.2-Air-Strata", "strata-engine/Hy4-Flash-Strata"]
GGUF = ["acme/Popular-%02d" % i for i in range(12)]


def _params(url):
    return urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)


def test_search_filter_follows_engine():
    urls = []

    def fake_get(url, timeout=20):
        urls.append(url)
        return [], {}

    orig = catalog._get_json
    catalog._get_json = fake_get
    try:
        catalog.search()
        assert _params(urls[-1]).get("filter") == ["gguf"], urls[-1]
        catalog.search(engine="strata")
        assert _params(urls[-1]).get("filter") == ["strata"], urls[-1]
        catalog.search(engine="strata", gguf_only=False)
        assert _params(urls[-1]).get("filter") == ["strata"], urls[-1]
        catalog.search(engine="upstream")
        assert _params(urls[-1]).get("filter") == ["gguf"], urls[-1]
        catalog.search(gguf_only=False)
        assert "filter" not in _params(urls[-1]), urls[-1]
    finally:
        catalog._get_json = orig


def _detail(repo):
    """Фейковые детали HF: один Strata-пак ~10 ГиБ (тир fit на 8+32 ГиБ)."""
    return {"id": repo, "siblings": [], "pipeline": "image-text-to-text", "license": "apache-2.0",
            "downloads": 100, "created_at": "2026-12-01T00:00:00.000Z", "gated": False,
            "arch": "moe", "context_length": 1048576, "engines": ["strata"],
            "engine_hint": "strata", "engine_basis": "exact",
            "groups": [{"series": "Pack-SQ-10.strata", "quant": "SQ-10",
                        "files": [{"name": "Pack-SQ-10.strata", "size": PACK}],
                        "total_size": PACK, "draft": False,
                        "engine": "strata", "kind": "strata"}]}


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


def _patched(fn):
    calls = []

    def fake_search(q="", pipeline="", sort="downloads", cursor="", limit=24,
                    gguf_only=True, engine=""):
        calls.append({"engine": engine, "pipeline": pipeline, "sort": sort})
        pool = STRATA if engine == "strata" else GGUF
        start = int(cursor or 0)
        part = pool[start:start + max(1, int(limit))]
        nxt = str(start + len(part)) if start + len(part) < len(pool) else ""
        now = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime())
        return {"items": [{"id": r, "downloads": 100, "created_at": now,
                           "pipeline": "image-text-to-text" if engine == "strata"
                           else "text-generation", "license": "apache-2.0", "likes": 0}
                          for r in part],
                "next_cursor": nxt}

    orig = (catalog.search, catalog.detail, slate.machine_info,
            dict(slate._ANNOT_CACHE), dict(slate._HF_BUDGET))
    catalog.search = fake_search
    catalog.detail = _detail
    slate.machine_info = lambda: {"vram_bytes": float(VRAM), "ram_bytes": float(RAM)}
    slate._ANNOT_CACHE.clear()
    slate._HF_BUDGET.update({"start": 0.0, "used": 0})
    try:
        return fn(calls)
    finally:
        (catalog.search, catalog.detail, slate.machine_info,
         cache, budget) = orig
        slate._ANNOT_CACHE.clear()
        slate._ANNOT_CACHE.update(cache)
        slate._HF_BUDGET.update(budget)


def test_window_strata_engine_searches_strata_pool():
    def run(calls):
        status, d = _window({"q": "", "pipeline": "", "limit": "10", "page": "0",
                             "sort": "downloads", "fit": "vram,fit,mmap", "engine": "strata"})
        assert status == 200, d
        ids = [i["id"] for i in d["items"]]
        assert ids == STRATA, ("паки Strata не попали в пул", ids)
        assert all(c["engine"] == "strata" for c in calls), calls
        assert d["matched"] == len(STRATA), d
    _patched(run)


def test_window_without_engine_keeps_gguf_pool():
    def run(calls):
        status, d = _window({"q": "", "pipeline": "text-generation", "limit": "10",
                             "page": "0", "sort": "downloads", "fit": "vram,fit,mmap"})
        assert status == 200, d
        ids = [i["id"] for i in d["items"]]
        assert ids == GGUF[:10], ids
        assert all(c["engine"] == "" for c in calls), calls
    _patched(run)


def test_window_strata_trend_sort_passes_engine():
    def run(calls):
        status, d = _window({"q": "", "pipeline": "", "limit": "10", "page": "0",
                             "sort": "trend", "fit": "vram,fit,mmap", "engine": "strata"})
        assert status == 200, d
        assert [i["id"] for i in d["items"]] == STRATA, d
        assert calls and all(c["engine"] == "strata" and c["sort"] == "createdAt"
                             for c in calls), calls
    _patched(run)


def test_window_rejects_unknown_engine():
    def run(calls):
        status, d = _window({"q": "", "limit": "10", "page": "0", "engine": "bogus"})
        assert status == 400, (status, d)
        assert not calls, calls
    _patched(run)


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
    print("OK")