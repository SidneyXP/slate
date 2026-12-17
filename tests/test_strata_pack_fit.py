# tests/test_strata_pack_fit.py
"""Регрессия: влезание Strata-пака считается по ПОЛНОМУ составу пака, а не по dense-файлу.

Баг (item 37, решение владельца): Maximilian228/Qwen3.8-Flash-Next-NVFP4-GPTQ-Strata —
NVFP4-пак форка strata-nvfp4 (эксперты + PLE + MTP + dense + embd, ~129 ГиБ).
detail() видел только dense-GGUF (~6 ГиБ) и fit-вердикт мастера «влезает в VRAM»
даже на машине с 8 ГиБ VRAM: пак показывался как выбираемый и скачиваемый.
Теперь detail() отдаёт strata_pack_total = сумма ВСЕХ файлов репозитория, а
_fit_verdict при непустом pack_size считает по нему: пак из пака целиком не
влезает (big), паки с ple/mtp-компонентами считаются тем же правилом; обычные
GGUF-репозитории (llama.cpp и полные qwen4exp-сборки мейнстрим Strata) — по-прежнему
по группе, поведение не меняется.

Сеть не нужна: catalog._get_json/machine_info подменены.
Запуск: python tests\test_strata_pack_fit.py
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "monitor"))
import slate_catalog as catalog  # noqa: E402
import slate  # noqa: E402

VRAM = 8 * 1024 ** 3            # RTX 3070 Laptop 8 ГиБ
RAM = 32 * 1024 ** 3            # ~31.6 ГиБ на этом ПК

REPO = "Maximilian228/Qwen3.8-Flash-Next-NVFP4-GPTQ-Strata"

# реальный состав репозитория (сумма 128 899 811 107 байт)
SIBLINGS = [
    ("pack/experts.bin", 67948118016),
    ("ple-fp8.gguf", 51200246176),
    ("qwen-nvfp4-gptq-dense.gguf", 5991569472),
    ("pack/dense.bin", 1538035200),
    ("token-embd-bf16.gguf", 1271398656),
    ("mtp/experts.bin", 707788800),
    ("mtp/dense.bin", 116099072),
    ("mtp/rt-tuned/dense.bin", 116099072),
    ("pack/tokenizer/vocab.json", 5737005),
    ("pack/tokenizer/merges.txt", 3600844),
    ("mtp/draft_vocab.bin", 235852),
    ("pack/index.txt", 93663),
    ("pack/tokenizer/token_type.json", 744960),
    ("README.md", 21824),
    ("pack/tokenizer/chat_template.jinja", 8952),
    ("LICENSE", 3235),
    ("mtp/dense.txt", 1880),
    ("mtp/rt-tuned/dense.txt", 1880),
    (".gitattributes", 1688),
    ("SHA256SUMS", 1652),
    ("pack/native_experts.txt", 1599),
    ("SIZES.txt", 1055),
    ("pack/tokenizer/tokenizer.json", 554),
]
PACK_TOTAL = sum(sz for _, sz in SIBLINGS)
assert PACK_TOTAL == 128899811107, PACK_TOTAL

DENSE_SIZE = 5991569472        # 5.6 ГиБ: сам по себе «влезает» (mmap на 8 ГиБ)

# метаданные HF репозитория: architecture=strata-ple (форк), dense-файл qwen4exp
PACK_META = {"id": REPO, "gguf": {"architecture": "strata-ple"},
             "siblings": [{"rfilename": n, "size": sz} for n, sz in SIBLINGS]}

# control: обычный llama.cpp-репозиторий (7B Q4, ~4.4 ГиБ, влезает в 8 ГиБ VRAM)
NORMAL = "Qwen/Qwen3-7B-GGUF"
NORMAL_META = {"id": NORMAL, "gguf": {"architecture": "LLAMA"},
               "siblings": [{"rfilename": "qwen3-7b-q4.gguf", "size": 4400000000}]}


def fake_hf(maps):
    """catalog._get_json на поданных метаданных; неизвестный id -> 404."""
    def get_json(url, timeout=30):
        for repo, meta in maps.items():
            if url.endswith("/models/" + repo + "?blobs=true"):
                return meta, {}
        return None, {"X-Error-Code": "401 Not Found"}
    return get_json


def detail(repo):
    return catalog.detail(repo)


# --------------------------------------------------------------- detail()


def test_detail_pack_total_and_groups():
    orig = catalog._get_json
    catalog._get_json = fake_hf({REPO: PACK_META, NORMAL: NORMAL_META})
    try:
        d = detail(REPO)
        # пак — Strata: runnable=False, движок strata
        assert d["runnable"] is False
        assert d["engine"] == "strata"
        # полный состав пака виден для оценки влезания
        assert d["strata_pack_total"] == PACK_TOTAL
        # GGUF-компоненты пака остались группами (их размеры обманчивы по отдельности):
        # ple-fp8 51.2 ГиБ, dense 6 ГиБ, token-embd 1.27 ГиБ - все strata, не runnable
        sizes = {tuple(f["name"] for f in g["files"]) for g in d["groups"]}
        assert sizes == {("ple-fp8.gguf",), ("qwen-nvfp4-gptq-dense.gguf",),
                         ("token-embd-bf16.gguf",)}, sizes
        for g in d["groups"]:
            assert g["engine"] == "strata" and g["runnable"] is False, g
        dense = [g for g in d["groups"]
                 if g["files"][0]["name"] == "qwen-nvfp4-gptq-dense.gguf"][0]
        assert dense["total_size"] == DENSE_SIZE

        # control: обычный репозиторий — strata_pack_total нет, поведение не меняется
        dn = detail(NORMAL)
        assert dn["strata_pack_total"] == 0
        assert dn["engine"] == "llama.cpp"
        assert dn["runnable"] is True
        assert dn["groups"][0]["total_size"] == 4400000000
    finally:
        catalog._get_json = orig


# --------------------------------------------------------------- _fit_verdict


def test_fit_verdict_by_pack_total():
    dense_group = {"series": "qwen-nvfp4-gptq-dense.gguf", "quant": "NVFP4",
                   "total_size": DENSE_SIZE}
    verdict, best = slate._fit_verdict([dict(dense_group)], VRAM, RAM, pack_size=PACK_TOTAL)
    assert verdict == "big", verdict
    assert best is not None and best["total_size"] == PACK_TOTAL
    # без pack_size (обычный репозиторий) — прежнее поведение: dense 5.6 ГиБ в VRAM 8 ГиБ
    verdict2, best2 = slate._fit_verdict([dict(dense_group)], VRAM, RAM, pack_size=0)
    assert verdict2 != "big", verdict2
    assert best2 is not None and best2["total_size"] == DENSE_SIZE


# --------------------------------------------------------------- end-to-end (annotate/window/model)

PACK_DETAIL = {
    "id": REPO, "engines": ["strata"], "gguf_total": PACK_TOTAL,
    "groups": [
        {"series": "ple-fp8.gguf", "quant": "FP8", "engine": "strata", "kind": "strata",
         "runnable": False, "total_size": 51200246176,
         "files": [{"name": "ple-fp8.gguf", "size": 51200246176}]},
        {"series": "qwen-nvfp4-gptq-dense.gguf", "quant": "NVFP4", "engine": "strata",
         "kind": "strata", "runnable": False, "total_size": DENSE_SIZE,
         "files": [{"name": "qwen-nvfp4-gptq-dense.gguf", "size": DENSE_SIZE}]},
        {"series": "token-embd-bf16.gguf", "quant": "BF16", "engine": "strata",
         "kind": "strata", "runnable": False, "total_size": 1271398656,
         "files": [{"name": "token-embd-bf16.gguf", "size": 1271398656}]},
    ],
    "strata_pack_total": PACK_TOTAL,
    "downloads": 500, "created_at": "2026-01-01T00:00:00.000Z",
    "pipeline": "text-generation", "license": "", "gated": False,
    "arch": "qwen4exp", "context_length": 0, "gguf_groups": [],
}
NORMAL_DETAIL = {
    "id": NORMAL, "engines": ["llama.cpp"], "gguf_total": 4400000000,
    "groups": [{"series": "Qwen3-7B", "quant": "Q4_K_M", "engine": "llama.cpp",
                "kind": "llama.cpp", "runnable": True, "total_size": 4400000000,
                "files": [{"name": "qwen3-7b-q4.gguf", "size": 4400000000}]}],
    "strata_pack_total": 0,
    "downloads": 900, "created_at": "2026-01-01T00:00:00.000Z",
    "pipeline": "text-generation", "license": "mit", "gated": False,
    "arch": "qwen3", "context_length": 32768, "gguf_groups": [],
}
DETAILS = {REPO: PACK_DETAIL, NORMAL: NORMAL_DETAIL}


def _fake_detail(repo):
    return dict(DETAILS[repo])


def _fake_search(repos):
    def search(q="", pipeline="", sort="downloads", cursor="", limit=24, gguf_only=True,
               engine=""):
        start = int(cursor or 0)
        part = repos[start:start + max(1, int(limit))]
        nxt = str(start + len(part)) if start + len(part) < len(repos) else ""
        return {"items": [{"id": r, "downloads": 1000 - repos.index(r),
                           "created_at": "2026-01-01T00:00:00.000Z",
                           "pipeline": "text-generation", "license": "mit", "likes": 0}
                          for r in part],
                "next_cursor": nxt}
    return search


class _Handler(object):
    """Заглушка Handler: endpoint'ы каталога нужны только self._json/_body_json."""

    def __init__(self):
        self.out = None

    def _json(self, obj, status=200):
        self.out = (status, obj)
        return obj

    def _body_json(self, body):
        import json as _json
        try:
            return _json.loads(body.decode("utf-8")) if body else None
        except Exception:
            return None


def _patched(fn, repos=(REPO, NORMAL)):
    orig = (catalog.search, catalog.detail, slate.machine_info,
            dict(slate._ANNOT_CACHE), dict(slate._HF_BUDGET))
    catalog.search = _fake_search(list(repos))
    catalog.detail = _fake_detail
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


def _window(query, repos=(REPO, NORMAL)):
    def run():
        h = _Handler()
        slate.Handler.api_catalog_window(h, {k: [v] for k, v in query.items()})
        status, obj = h.out
        assert status == 200, (status, obj)
        return obj
    return _patched(run, repos)


def test_annotate_verdict_by_pack_total():
    def run():
        import json as _json
        body = _json.dumps({"repos": [REPO, NORMAL]}).encode("utf-8")
        h = _Handler()
        slate.Handler.api_catalog_annotate(h, body)
        status, obj = h.out
        assert status == 200, (status, obj)
        rows = {r["id"]: r for r in obj["items"]}
        pack = rows[REPO]
        # баг: dense-группа 5.6 ГиБ давала вердикт «влезает»; пак целиком - «не влезает»
        assert pack["verdict"] == "big", pack
        assert pack["best"]["size"] == PACK_TOTAL, pack["best"]
        normal = rows[NORMAL]
        # control: обычный репозиторий считается по группе, как раньше
        assert normal["verdict"] == "vram", normal
        assert normal["best"]["size"] == 4400000000, normal["best"]
    _patched(run)


def test_window_fit_filter_hides_strata_pack():
    # фильтр «влезает в VRAM»: пак (129 ГиБ) скрыт, обычная модель показана
    d = _window({"q": "", "limit": "10", "page": "0", "sort": "downloads", "fit": "vram"})
    ids = [i["id"] for i in d["items"]]
    assert REPO not in ids, ids
    assert NORMAL in ids, ids
    # фильтр «не влезает»: пак виден, обычная модель скрыта
    d = _window({"q": "", "limit": "10", "page": "0", "sort": "downloads", "fit": "big"})
    ids = [i["id"] for i in d["items"]]
    assert REPO in ids, ids
    assert NORMAL not in ids, ids
    # без фильтра поведение прежнее: оба репозитория
    d = _window({"q": "", "limit": "10", "page": "0", "sort": "downloads"})
    ids = [i["id"] for i in d["items"]]
    assert set(ids) == {REPO, NORMAL}, ids


def test_model_page_fit_uses_pack_total():
    def run():
        h = _Handler()
        slate.Handler.api_catalog_model(h, {"repo": [REPO]})
        status, obj = h.out
        assert status == 200, (status, obj)
        # бейджи квант-блока на странице модели: все группы пака - «не влезает»
        for g in obj["groups"]:
            assert g["fit"][0] == "big", (g["series"], g["fit"])
            assert g["kv_est"] == catalog.kv_estimate(PACK_TOTAL), g
        h = _Handler()
        slate.Handler.api_catalog_model(h, {"repo": [NORMAL]})
        status, obj = h.out
        assert status == 200, (status, obj)
        # control: обычная модель - fit по группе
        assert obj["groups"][0]["fit"][0] == "vram", obj["groups"][0]["fit"]
    _patched(run)


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
    print("OK")