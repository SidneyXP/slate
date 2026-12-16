#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Регрессия: фильтр памяти мастера («влезает в VRAM» и др.) должен сужать ПУЛ,
а не популярную страницу.

Баг: /api/catalog/window отдавал первые N репозиториев по популярности, а тиры
памяти применялись уже к этой нарезке. На 8 ГиБ VRAM в первой десятке
подходили 4 модели, и выдача выглядела пустой, хотя в топ-100 подходили 50.
Теперь страница = size ПОДХОДЯЩИХ репозиториев (параметр fit=).

Сеть не нужна: catalog.search/catalog.detail/machine_info подменены.
Запуск: python tests\\test_catalog_window_fit.py
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "monitor"))
import slate  # noqa: E402
import slate_catalog as catalog  # noqa: E402

VRAM = 8 * 1024 ** 3          # 8 ГиБ: 9B-квант влезает, 27B/35B - нет
RAM = 32 * 1024 ** 3
SMALL = 5 * 1000 ** 3         # ~5 ГБ весов -> verdict vram
HUGE = 80 * 1000 ** 3         # ~80 ГБ весов -> verdict big (не влезает даже в RAM)

# популярный порядок: подходящая модель идёт третьей, остальные - крупные
LAYOUT = ["big", "big", "vram", "big", "big", "vram", "big", "big", "vram", "big",
          "vram", "big", "big", "vram", "big", "vram", "big", "big", "vram", "big",
          "vram", "big", "vram", "big", "big", "vram", "big", "vram", "big", "big",
          "vram", "big", "vram", "big", "vram", "big", "big", "vram", "big", "vram"]


def _repos():
    return ["acme/Model-%02d" % i for i in range(len(LAYOUT))]


def _detail(repo):
    """Фейковые детали HF: одна группа квантов нужного размера."""
    i = _repos().index(repo)
    size = SMALL if LAYOUT[i] == "vram" else HUGE
    return {"id": repo, "siblings": [], "pipeline": "text-generation", "license": "mit",
            "downloads": 1000 - i, "created_at": "2026-01-01T00:00:00.000Z", "gated": False,
            "arch": "qwen3", "context_length": 32768, "engines": ["llama.cpp"],
            "groups": [{"series": "Model-Q4_K_M.gguf", "quant": "Q4_K_M",
                        "files": [{"name": "Model-Q4_K_M.gguf", "size": size}],
                        "total_size": size, "draft": False}]}


def _fake_search(q="", pipeline="", sort="downloads", cursor="", limit=24, gguf_only=True,
                 engine=""):
    repos = _repos()
    start = int(cursor or 0)
    part = repos[start:start + max(1, int(limit))]
    nxt = str(start + len(part)) if start + len(part) < len(repos) else ""
    return {"items": [{"id": r, "downloads": 1000 - repos.index(r),
                       "created_at": "2026-01-01T00:00:00.000Z",
                       "pipeline": "text-generation", "license": "mit", "likes": 0}
                      for r in part],
            "next_cursor": nxt}


class _Handler(object):
    """Заглушка Handler: api_catalog_window нужен только self._json."""

    def __init__(self):
        self.out = None

    def _json(self, obj, status=200):
        self.out = (status, obj)
        return obj


def _window(query):
    h = _Handler()
    slate.Handler.api_catalog_window(h, {k: [v] for k, v in query.items()})
    status, obj = h.out
    assert status == 200, (status, obj)
    return obj


def _patched(fn):
    orig = (catalog.search, catalog.detail, slate.machine_info,
            dict(slate._ANNOT_CACHE), dict(slate._HF_BUDGET))
    catalog.search = _fake_search
    catalog.detail = _detail
    slate.machine_info = lambda: {"vram_bytes": float(VRAM), "ram_bytes": float(RAM)}
    slate._ANNOT_CACHE.clear()
    slate._HF_BUDGET.update({"start": 0.0, "used": 0})
    try:
        return fn()
    finally:
        (catalog.search, catalog.detail, slate.machine_info,
         cache, budget) = orig
        slate._ANNOT_CACHE.clear()
        slate._ANNOT_CACHE.update(cache)
        slate._HF_BUDGET.update(budget)


def test_vram_filter_fills_page_with_fitting_repos():
    def run():
        d = _window({"q": "", "pipeline": "text-generation", "limit": "10", "page": "0",
                     "sort": "downloads", "fit": "vram"})
        ids = [i["id"] for i in d["items"]]
        fitting = {_repos()[i] for i, kind in enumerate(LAYOUT) if kind == "vram"}
        assert len(ids) == 10, ("страница не добита подходящими моделями", ids)
        assert set(ids) <= fitting, ("в выдачу попали не влезающие модели", ids)
        # без фильтра в первой десятке подходили бы только 3 - баг был именно в этом
        assert len(ids) > 3, ids
        assert d["has_next"] is True, d
        assert d["scanned"] >= 10, d
    _patched(run)


def test_fit_paging_does_not_repeat_rows():
    def run():
        p0 = [i["id"] for i in _window({"q": "", "pipeline": "text-generation", "limit": "10",
                                        "page": "0", "sort": "downloads",
                                        "fit": "vram"})["items"]]
        d1 = _window({"q": "", "pipeline": "text-generation", "limit": "10",
                      "page": "1", "sort": "downloads", "fit": "vram"})
        p1 = [i["id"] for i in d1["items"]]
        fitting = [r for i, r in enumerate(_repos()) if LAYOUT[i] == "vram"]
        assert len(p0) == 10, p0
        assert len(p1) == min(10, len(fitting) - 10), p1
        assert not set(p0) & set(p1), ("страницы пересекаются", p0, p1)
        assert p0 + p1 == fitting[:20], (p0, p1)
        assert d1["has_next"] is False, d1     # пул разобран целиком
    _patched(run)


def test_without_fit_window_is_unchanged():
    """Без фильтра поведение прежнее: первые size популярных, без разбора."""
    def run():
        d = _window({"q": "", "pipeline": "text-generation", "limit": "10", "page": "0",
                     "sort": "downloads"})
        ids = [i["id"] for i in d["items"]]
        assert ids == _repos()[:10], ids
        assert "scanned" not in d, d
    _patched(run)


def test_fit_honours_all_tiers_and_skips_big():
    def run():
        d = _window({"q": "", "pipeline": "text-generation", "limit": "5", "page": "0",
                     "sort": "downloads", "fit": "vram,big"})
        ids = [i["id"] for i in d["items"]]
        # vram+big покрывают весь пул: страница идёт по популярности, без пропусков
        assert ids == _repos()[:5], ids
    _patched(run)


def test_annotate_cache_is_reused_by_window_and_client():
    """Разбор из окна попадает в _ANNOT_CACHE: клиентский annotate не ходит в HF повторно."""
    def run():
        _window({"q": "", "pipeline": "text-generation", "limit": "10", "page": "0",
                 "sort": "downloads", "fit": "vram"})
        cached = [r for r in _repos() if slate._annot_cached(r)]
        assert len(cached) >= 10, (len(cached), cached[:5])
        row = slate._annot_cached(cached[0])
        for key in ("id", "verdict", "best", "quants", "engines"):
            assert key in row, (key, row)
    _patched(run)


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
    print("OK")
