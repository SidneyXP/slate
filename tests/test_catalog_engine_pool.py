#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Регрессия: фильтр движка в мастере и бейдж на карточке говорят одно и то же.

Баг (item 37, сборка 194c465): в шаге 2 мастер выбран движок «Strata (.strata)»,
а в выдаче репозитории с бейджем llama.cpp:
  * Maximilian228/OrcaRouter-...-NVFP4-GPTQ-Strata — такой же Strata-пак, как
    исходный (pack/experts.bin 63 ГиБ, ple-fp8, token-embd, mtp), но HF отдал
    gguf.architecture=qwen4exp (а не strata-ple), и detail() штамповал все GGUF
    группы llama.cpp → бейдж «llama.cpp NVFP4 5.6 ГиБ»;
  * mattyatea/...-GGUF — обычная llama.cpp-модель; тег strata повешен из-за
    strata/output-head-ja.gguf;
  * hotocooo/...-DFlash — драфт-репозиторий с тегом strata.

Пул Strata по-прежнему ищется по HF-тегу strata (паки без тега gguf иначе не
видны), но пул обязан содержать только то, что detail() считает strata:
состав файлов сильнее тега (pack/experts.bin рядом с ple-fp8/token-embd,
trunk40.gguf, experts-*.gguf, *-assembled.gguf, "strata" в имени GGUF, тег
trellis TQ2_T). Наоборот, тег strata у обычной GGUF-модели (кванты llama.cpp
плюс expert-profile/output-head/PLE для Strata) не делает её паком: она остаётся
llama.cpp и живёт в пуле upstream, чтобы фильтр движка и бейдж карточки не
спорили. Смешанные репозитории (.strata-пак + обычные кванты) остаются в пуле
Strata, их пак выбирается по коммиту 5258f8a.

Сеть не нужна: catalog._get_json подменён фикстурами реальных репозиториев
(OrcaRouter, mattyatea, hotocooo, SHINO369, lte-ai, kennuardo, BoxyFit).
Запуск: python tests\\test_catalog_engine_pool.py
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "monitor"))
import slate_catalog as catalog  # noqa: E402

PACK = "Maximilian228/OrcaRouter-Qwen3.8-Flash-Next-Uncensored-NVFP4-GPTQ-Strata"
PLAIN = "mattyatea/Qwen4-35B-A3B-UD-IQ4_XS-JA-NoZhLeak-GGUF"
DRAFT = ("hotocooo/Qwen3.8-Flash-Next-Abliterated-Uncensored-Turbo-Brilliance-"
         "50x-Reasoning-Instruct-GSQ-RCO-DFlash")
STRATA_PACK = "strata-engine/Qwen4-35B-A3B-Strata"

# реальный состав OrcaRouter-пака (HF, 17.12.2026): нативная раскладка pack/
# плюс GGUF-компоненты. Ни один GGUF llama.cpp не открывает.
PACK_SIBLINGS = [
    ("pack/experts.bin", 67_948_118_016),
    ("pack/dense.bin", 1_538_625_024),
    ("pack/index.txt", 117_515),
    ("pack/native_experts.txt", 1_599),
    ("ple-fp8.gguf", 51_200_246_144),
    ("orca-nvfp4-dense.gguf", 5_992_177_344),
    ("token-embd-bf16.gguf", 1_271_398_688),
    ("mtp/experts.bin", 707_788_800),
    ("README.md", 17_236),
]
PACK_TOTAL = sum(size for _name, size in PACK_SIBLINGS)


def _raw(repo, tags, siblings, arch=""):
    item = {"id": repo, "tags": list(tags), "pipeline_tag": "text-generation",
            "downloads": 100, "likes": 1, "created_at": "2026-12-10T00:00:00.000Z",
            "lastModified": "2026-12-15T00:00:00.000Z",
            "siblings": [{"rfilename": name, "size": size} for name, size in siblings]}
    if arch:
        item["gguf"] = {"architecture": arch}
    return item


def _pack_raw():
    return _raw(PACK, ["strata", "gguf", "nvfp4", "gptq", "moe"], PACK_SIBLINGS,
                arch="qwen4exp")


def _plain_raw():
    # llama.cpp-модель: сплит IQ4_XS + страта-output-head, из-за которого автор
    # и повесил тег strata
    return _raw(PLAIN, ["gguf", "strata", "llama.cpp", "iq4_xs"], [
        ("Qwen4-35B-A3B-UD-IQ4_XS-JA-NoZhLeak-00001-of-00002.gguf", 16_000_000_000),
        ("Qwen4-35B-A3B-UD-IQ4_XS-JA-NoZhLeak-00002-of-00002.gguf", 16_036_540_704),
        ("strata/output-head-ja.gguf", 428_125_632),
        ("README.md", 4_000),
    ])


def _draft_raw():
    # драфт-репозиторий (DFlash2) с тегом strata: GGUF - драфты, не модель пака
    return _raw(DRAFT, ["gguf", "strata", "dflash2", "draft-model"], [
        ("gguf/DFlash2-v2-Q8_0.gguf", 1_101_554_912),
        ("gguf/DFlash2-v2-Q4_0.gguf", 774_694_112),
        ("t3000-q8-dv.gguf", 1_100_368_064),
        ("safetensors/model.safetensors", 1_206_140_008),
    ])


def _strata_raw():
    # настоящий Strata-пак: .strata, ни одного GGUF
    return _raw(STRATA_PACK, ["strata", "gguf", "qwen4", "moe"], [
        ("Qwen4-35B-A3B-Compact.strata", 11_489_329_152),
        ("Qwen4-35B-A3B-Balanced.strata", 22_636_199_936),
    ])


def _with_fake_json(payload, fn):
    old = catalog._get_json
    catalog._get_json = lambda url, timeout=20: (payload, {})
    try:
        return fn()
    finally:
        catalog._get_json = old


def _with_fake_search(items, fn):
    def fake_get(url, timeout=20):
        return list(items), {}
    old = catalog._get_json
    catalog._get_json = fake_get
    try:
        return fn()
    finally:
        catalog._get_json = old


def _ids(res):
    return [it["id"] for it in res.get("items") or []]


def test_detail_pack_layout_is_strata():
    """Пак с раскладкой pack/ — Strata, даже когда HF отдал arch=qwen4exp."""
    d = _with_fake_json(_pack_raw(), lambda: catalog.detail(PACK))
    assert d["engine"] == "strata", d["engine"]
    assert d["runnable"] is False, d
    assert d["engines"] == ["strata"], d["engines"]
    assert d["strata_pack_total"] == PACK_TOTAL, d["strata_pack_total"]
    # все GGUF-группы — компоненты пака, а не кванты llama.cpp
    for g in d["groups"]:
        assert g["engine"] == "strata", g
        assert g["runnable"] is False, g
    # правило влезания считает пак целиком, а не dense-компонент 5.6 ГиБ
    assert d["strata_pack_total"] > 100 * 1000 ** 3


def test_engine_hint_pack_layout_is_strata():
    """Поиск: тег strata + раскладка pack/ — точный Strata."""
    assert catalog.engine_hint(_pack_raw()) == ("strata", "exact")


def test_engine_hint_plain_gguf_tagged_strata_is_upstream():
    """Тег strata у обычной GGUF-модели не делает её паком (бейдж — llama.cpp)."""
    assert catalog.engine_hint(_plain_raw()) == ("upstream", "metadata")


def test_engine_hint_draft_repo_tagged_strata_is_upstream():
    """Драфт-репозиторий с тегом strata — не пак: его GGUF открывает llama.cpp."""
    assert catalog.engine_hint(_draft_raw()) == ("upstream", "metadata")


def test_detail_pack_without_layout_is_strata():
    """Пак без папки pack/: ple + token-embd + dense — компоненты, не модель."""
    raw = _raw("somebody/Pack-GGUF", ["strata", "gguf"], [
        ("pack-ple-fp8.gguf", 51_200_246_176),
        ("token-embd-bf16.gguf", 1_271_398_656),
        ("model-nvfp4-dense.gguf", 5_991_569_472),
    ])
    assert catalog.engine_hint(raw) == ("strata", "exact")
    d = _with_fake_json(raw, lambda: catalog.detail("somebody/Pack-GGUF"))
    assert d["engine"] == "strata", d["engine"]
    assert d["runnable"] is False, d
    for g in d["groups"]:
        assert g["engine"] == "strata", g
        assert g["runnable"] is False, g
    assert d["strata_pack_total"] == sum(s for _n, s in [
        ("pack-ple-fp8.gguf", 51_200_246_176),
        ("token-embd-bf16.gguf", 1_271_398_656),
        ("model-nvfp4-dense.gguf", 5_991_569_472),
    ])


def test_strata_search_pool_drops_llama_cpp_repos():
    """Пул engine=strata: только паки; теговые ложные срабатывания отброшены."""
    raws = [_plain_raw(), _draft_raw(), _pack_raw(), _strata_raw()]
    res = _with_fake_search(raws, lambda: catalog.search(engine="strata", limit=10))
    assert _ids(res) == [PACK, STRATA_PACK], _ids(res)
    assert res.get("engine") == "strata"


def test_upstream_search_pool_keeps_plain_models():
    """Пул llama.cpp: обычные модели остаются, паки в него не попадают."""
    raws = [_plain_raw(), _draft_raw(), _pack_raw(), _strata_raw()]
    res = _with_fake_search(raws, lambda: catalog.search(engine="upstream", limit=10))
    ids = _ids(res)
    assert PLAIN in ids, ids
    assert PACK not in ids, ids
    assert STRATA_PACK not in ids, ids


def test_detail_plain_model_stays_llama_cpp():
    """Control: обычная модель с тегом strata — llama.cpp, как и бейдж."""
    d = _with_fake_json(_plain_raw(), lambda: catalog.detail(PLAIN))
    assert d["engine"] == "llama.cpp", d["engine"]
    assert d["runnable"] is True, d
    assert d["engines"] == ["llama.cpp"], d["engines"]
    assert d["strata_pack_total"] == 0, d["strata_pack_total"]


def test_detail_mixed_repo_unchanged():
    """Control: смешанный (.strata + runnable GGUF) остаётся llama.cpp."""
    raw = _raw("acme/Mixed", ["gguf", "strata"], [
        ("Model-Q4_K_M.gguf", 4_000_000_000),
        ("Model.strata", 1_000_000_000),
    ])
    d = _with_fake_json(raw, lambda: catalog.detail("acme/Mixed"))
    assert d["runnable"] is True, d
    assert d["engine"] == "llama.cpp", d["engine"]
    kinds = {(g["series"], g["engine"], g["runnable"]) for g in d["groups"]}
    assert ("Model-Q4_K_M.gguf", "llama.cpp", True) in kinds, kinds
    assert ("Model.strata", "strata", False) in kinds, kinds


def test_detail_trunk_and_pack_dir_is_strata():
    """SHINO369/APEX: trunk40.gguf + pack-каталог — Strata-пак, не модель."""
    raw = _raw("somebody/Qwen4-Strata-Ready", ["gguf", "strata", "q4_k_m"], [
        ("pack-q4km/dense.bin", 849_000_000),
        ("pack-q4km/tokenizer/tokenizer.json", 9_000_000),
        ("trunk40.gguf", 21_440_000_000),
    ])
    assert catalog.engine_hint(raw) == ("strata", "exact")
    d = _with_fake_json(raw, lambda: catalog.detail("somebody/Qwen4-Strata-Ready"))
    assert d["engine"] == "strata", d["engine"]
    assert d["runnable"] is False, d
    for g in d["groups"]:
        assert g["engine"] == "strata", g
        assert g["runnable"] is False, g


def test_engine_hint_assembled_experts_is_strata():
    """lte-ai GLM: experts-*.gguf и *-assembled.gguf — Strata-пак форка."""
    raw = _raw("lte-ai/GLM-Strata-Experts", ["gguf", "strata", "quantization"], [
        ("experts-q23.gguf", 20_000_000_000),
        ("experts-q23-fp8.gguf", 28_000_000_000),
        ("glm-5.3-flash-q23-assembled.gguf", 90_000_000_000),
    ])
    assert catalog.engine_hint(raw) == ("strata", "exact")
    d = _with_fake_json(raw, lambda: catalog.detail("lte-ai/GLM-Strata-Experts"))
    assert d["engine"] == "strata", d["engine"]
    assert d["runnable"] is False, d


def test_engine_hint_strata_in_filename_is_strata():
    """kennuardo/lethalbeats: GGUF с 'strata' в имени — артефакт Strata."""
    raw = _raw("kennuardo/Qwen4-NVFP4-Strata-GGUF", ["gguf", "nvfp4", "strata"], [
        ("Qwen4-35B-A3B-NVFP4-Strata.gguf", 21_500_000_000),
        ("Qwen4-35B-A3B-PLE-Q4.gguf", 11_520_000_000),
        ("mtp/Qwen4-35B-A3B-MTP-Q8_0.gguf", 960_000_000),
        ("tokenizer/vocab.json", 5_000_000),
    ])
    assert catalog.engine_hint(raw) == ("strata", "exact")
    d = _with_fake_json(raw, lambda: catalog.detail("kennuardo/Qwen4-NVFP4-Strata-GGUF"))
    assert d["engine"] == "strata", d["engine"]
    assert d["runnable"] is False, d


def test_engine_hint_trellis_tag_is_strata():
    """BoxyFit Groot: тег trellis (TQ2_T) — upstream llama.cpp такой тип не читает."""
    raw = _raw("BoxyFit/Groot-GyroM", ["trellis", "gguf", "strata", "MoE"], [
        ("groot-65b-a6b-gyrom-q2_0.gguf", 54_500_000_000),
    ])
    assert catalog.engine_hint(raw) == ("strata", "exact")
    d = _with_fake_json(raw, lambda: catalog.detail("BoxyFit/Groot-GyroM"))
    assert d["engine"] == "strata", d["engine"]
    assert d["runnable"] is False, d


def test_strata_ready_llama_model_stays_llama_cpp():
    """Strata-ready (кванты + expert-profile.bin): модель — llama.cpp, пул upstream."""
    raw = _raw("acme/Qwen4-Strata-Ready-GGUF", ["gguf", "strata", "llama.cpp"], [
        ("Qwen4-IQ3_S-00001-of-00002.gguf", 8_000_000_000),
        ("Qwen4-IQ3_S-00002-of-00002.gguf", 8_000_000_000),
        ("expert-profile-40x256.bin", 81_944),
        ("strata-l4/mtp-rt/experts.bin", 452_988_928),
    ])
    assert catalog.engine_hint(raw) == ("upstream", "metadata")
    d = _with_fake_json(raw, lambda: catalog.detail("acme/Qwen4-Strata-Ready-GGUF"))
    assert d["engine"] == "llama.cpp", d["engine"]
    assert d["runnable"] is True, d
    assert d["engines"] == ["llama.cpp"], d["engines"]


def test_mixed_repo_component_group_is_strata():
    """Смешанный: trunk-группа — Strata, обычные кванты рядом — llama.cpp."""
    raw = _raw("acme/Model-Plus-Trunk", ["gguf", "strata"], [
        ("Model-Q4_K_M.gguf", 20_000_000_000),
        ("trunk40.gguf", 21_440_000_000),
    ])
    d = _with_fake_json(raw, lambda: catalog.detail("acme/Model-Plus-Trunk"))
    assert d["runnable"] is True, d
    kinds = {(g["series"], g["engine"], g["runnable"]) for g in d["groups"]}
    assert ("Model-Q4_K_M.gguf", "llama.cpp", True) in kinds, kinds
    assert ("trunk40.gguf", "strata", False) in kinds, kinds
    assert set(d["engines"]) == {"llama.cpp", "strata"}, d["engines"]


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
    print("OK")