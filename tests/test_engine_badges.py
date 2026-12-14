"""Task 18: бейджи движка (llama.cpp / Strata / компаньон) на карточках моделей.

- сервер отдаёт engines/gguf_packs/strata_packs у строки поиска и
  engines/companions у детали репозитория, классификацию это не меняет;
- models.js/setup.js рендерят бейдж для каждого вида (карточка, кванты,
  локальный список), CSS-классы и i18n-ключи на месте.

Запуск: python tests\test_engine_badges.py
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "monitor"))
import slate_catalog as catalog  # noqa: E402

WEB = ROOT / "monitor" / "web"


def _fake_json(payload, fn):
    old = catalog._get_json
    catalog._get_json = lambda url, timeout=20: (payload, {})
    try:
        return fn()
    finally:
        catalog._get_json = old


SEARCH_FAKE = [
    {"id": "acme/Pure-GGUF", "tags": ["gguf"],
     "siblings": [{"rfilename": "Model-Q4_K_M.gguf"}]},
    {"id": "acme/Pure-Strata", "tags": ["strata"],
     "siblings": [{"rfilename": "Model-Compact.strata"}]},
    {"id": "acme/Mixed", "tags": ["gguf", "strata"],
     "siblings": [{"rfilename": "Model-Q4_K_M.gguf"}, {"rfilename": "Model.strata"}]},
    {"id": "strata-engine/Qwen4-35B-A3B-Strata", "tags": ["gguf", "strata"],
     "siblings": [{"rfilename": "Qwen4-35B-A3B-PLE-Q4.gguf"},
                  {"rfilename": "Qwen4-35B-A3B-Compact.strata"}]},
]


def test_search_rows_expose_engines_without_changing_kind():
    res = _fake_json(SEARCH_FAKE, lambda: catalog.search("popular"))
    by = {x["id"]: x for x in res["items"]}
    assert by["acme/Pure-GGUF"]["engines"] == ["llama.cpp"], by["acme/Pure-GGUF"]
    assert by["acme/Pure-Strata"]["engines"] == ["strata"], by["acme/Pure-Strata"]
    # смешанный: оба движка; downloadable_kind остаётся прежним (strata - первый сигнал)
    assert by["acme/Mixed"]["engines"] == ["llama.cpp", "strata"], by["acme/Mixed"]
    assert by["acme/Mixed"]["downloadable_kind"] == "strata"
    # PLE-компаньон не делает Strata-репозиторий llama.cpp
    q = by["strata-engine/Qwen4-35B-A3B-Strata"]
    assert q["engines"] == ["strata"], q
    assert q["gguf_packs"] == 0 and q["strata_packs"] == 1, q


def test_detail_exposes_engines_and_companions():
    fake = {"id": "acme/Mixed", "siblings": [
        {"rfilename": "Model-Q4_K_M.gguf", "size": 400},
        {"rfilename": "Model.strata", "size": 100},
        {"rfilename": "Model-PLE-Q4.gguf", "size": 20},
        {"rfilename": "mmproj-Model-f16.gguf", "size": 10},
    ], "gguf": {"architecture": "llama"}}
    d = _fake_json(fake, lambda: catalog.detail("acme/Mixed"))
    assert d["engines"] == ["llama.cpp", "strata"], d["engines"]
    assert d["runnable"] is True
    assert [g["engine"] for g in d["groups"]] == ["llama.cpp", "strata"], d["groups"]
    assert [c["name"] for c in d["companions"]] == ["Model-PLE-Q4.gguf"], d["companions"]


def test_detail_companion_only_repo_has_no_engine_but_companions():
    fake = {"id": "acme/Aux-Only",
            "siblings": [{"rfilename": "Model-PLE-Q4.gguf", "size": 20}]}
    d = _fake_json(fake, lambda: catalog.detail("acme/Aux-Only"))
    assert d["engines"] == [] and d["groups"] == [], d
    assert d["downloadable_kind"] == "" and d["runnable"] is False, d
    assert [c["name"] for c in d["companions"]] == ["Model-PLE-Q4.gguf"]


def test_models_js_renders_engine_badge_for_each_kind():
    js = (WEB / "models.js").read_text(encoding="utf-8")
    for frag in ("function engineBadge(", "function groupEngineKind(",
                 "function localEngineKind(", "function repoEngineKinds(",
                 "engine-llama", "engine-strata", "engine-aux", '"компаньон"'):
        assert frag in js, frag
    assert "engineBadge(groupEngineKind(g))" in js, "кванты/Strata-паки без бейджа движка"
    assert "engineBadge(localEngineKind(m)" in js, "локальные строки без бейджа движка"
    assert "repoEngineKinds(m, d).map" in js, "карточка репозитория без бейджа движка"
    assert "d.companions || []" in js, "компаньоны в детали не показываются"


def test_setup_js_engine_badges_on_cards_and_quants():
    js = (WEB / "setup.js").read_text(encoding="utf-8")
    for frag in ("function engineBadge(", "function engineBadges(",
                 "function groupEngineKind(", "engine-llama", "engine-strata",
                 "engine-aux", "engineBadge(groupEngineKind(g))"):
        assert frag in js, frag
    assert 'engineBadges(a.engines.length ? a.engines : ["aux"])' in js, \
        "карточка репозитория в мастере без бейджа движка"


def test_css_engine_badge_styles():
    css = (WEB / "slate-pages.css").read_text(encoding="utf-8")
    for frag in ("--engine-strata", ".badge.engine-llama", ".badge.engine-strata",
                 ".badge.engine-aux", ".ebadges {"):
        assert frag in css, frag
    block = css.split(".ebadges {", 1)[1].split("}", 1)[0]
    assert "flex-wrap: wrap" in block, "бейджи не переносятся на узких экранах"
    narrow = css.split("@media (max-width: 620px)", 1)[1].split("}", 1)[0]
    assert ".mrow, .qrow" in narrow and "minmax(0, 1fr)" in narrow, \
        "на 320px имя модели и бейджи не получают всю ширину"


def test_i18n_keys_for_engine_badges():
    i18n = (WEB / "i18n.js").read_text(encoding="utf-8")
    assert '"компаньон": "companion"' in i18n
    for key in ("Запускается движком llama.cpp", "Запускается движком Strata",
                "Вспомогательный файл или репозиторий без самостоятельной модели"):
        assert ('"%s"' % key) in i18n, "нет i18n-ключа: " + key


def test_annotate_passes_engines_to_setup():
    src = (ROOT / "monitor" / "slate.py").read_text(encoding="utf-8")
    assert 'row["engines"] = list(d.get("engines") or [])' in src, \
        "annotate не отдаёт движки карточкам мастера"


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
    print("OK")