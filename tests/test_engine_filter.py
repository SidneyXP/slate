# tests/test_engine_filter.py
"""Фильтр моделей по движку: таблица квантов реестра, HF-теги — только fallback.

Ответ HF по Ternary-Bonsai зафиксирован фикстурой tests/fixtures/hf-ternary-bonsai.json:
тест не ходит в сеть. Запуск: python tests\\test_engine_filter.py
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "monitor"))
import slate_catalog as catalog  # noqa: E402

FIXTURE = ROOT / "tests" / "fixtures" / "hf_ternary_bonsai_detail.json"
BONSAI = json.loads(FIXTURE.read_text(encoding="utf-8"))

GPTOSS = {"id": "ggml-org/gpt-oss-20b-GGUF", "author": "ggml-org", "downloads": 900,
          "likes": 1, "lastModified": "2026-12-01T00:00:00Z",
          "createdAt": "2026-11-01T00:00:00Z", "pipeline_tag": "text-generation",
          "gated": False, "private": False, "library_name": "gguf",
          "tags": ["gguf", "llama.cpp", "text-generation"],
          "siblings": [{"rfilename": "gpt-oss-20b-Q4_K_M.gguf"}]}

STRATA_PACK = {"id": "Niko1221/Bonsai-Strata", "author": "Niko1221", "downloads": 10,
               "likes": 1, "lastModified": "2026-12-01T00:00:00Z",
               "createdAt": "2026-11-01T00:00:00Z", "pipeline_tag": "text-generation",
               "gated": False, "private": False, "library_name": "strata",
               "tags": ["strata", "text-generation"],
               "siblings": [{"rfilename": "Bonsai-27B.strata"}]}


def _fake_get_json(items):
    return lambda url, timeout=20: (list(items), {})


def _search(items, **kw):
    saved = catalog._get_json
    catalog._get_json = _fake_get_json(items)
    try:
        return catalog.search(q="", **kw)
    finally:
        catalog._get_json = saved


def test_ternary_bonsai_is_prism_not_upstream():
    """PQ2_0 из фикстуры HF -> prism, хотя в тегах есть llama.cpp."""
    got = _search([BONSAI, GPTOSS], engine="prism")
    ids = [x["id"] for x in got["items"]]
    assert ids == [BONSAI["id"]], ids
    item = got["items"][0]
    assert item["engine_hint"] == "prism" and item["engine_basis"] == "metadata", item


def test_q4_gguf_goes_to_upstream():
    got = _search([BONSAI, GPTOSS], engine="upstream")
    assert [x["id"] for x in got["items"]] == [GPTOSS["id"]], got["items"]


def test_strata_is_exact_by_extension():
    hint = catalog.engine_hint({"tags": ["strata"], "siblings": [{"rfilename": "m.strata"}]})
    assert hint == ("strata", "exact"), hint
    got = _search([STRATA_PACK], engine="strata")
    assert got["items"] and got["items"][0]["engine_basis"] == "exact", got


def test_no_filter_keeps_everything_and_reports_engine():
    got = _search([BONSAI, GPTOSS, STRATA_PACK])
    assert len(got["items"]) == 3, got["items"]
    assert {x["id"]: x["engine_hint"] for x in got["items"]} == {
        BONSAI["id"]: "prism",
        GPTOSS["id"]: "upstream",
        STRATA_PACK["id"]: "strata",
    }, got["items"]


def test_unknown_engine_is_rejected():
    try:
        _search([BONSAI], engine="vulkan")
    except ValueError as exc:
        assert "неизвестный движок" in str(exc), exc
    else:
        raise AssertionError("неизвестный движок принят молча")


def test_detail_marks_group_engine_by_quant():
    saved = catalog._get_json
    catalog._get_json = lambda url, timeout=20: (dict(BONSAI), {})
    try:
        row = catalog.detail(BONSAI["id"])
    finally:
        catalog._get_json = saved
    assert row["engine_hint"] == "prism", row["engine_hint"]
    by_series = {g["series"]: g for g in row["groups"]}
    assert by_series["Ternary-Bonsai-2.5-27B-PQ2_0.gguf"]["engine_hint"] == "prism"
    assert by_series["Ternary-Bonsai-2.5-27B-Q2_0.gguf"]["engine_hint"] == "upstream"


def test_ik_llama_filter_explains_empty_result():
    """Слот без сборки: пустой фильтр объяснён, а не просто «ничего нет»."""
    got = _search([BONSAI, GPTOSS], engine="ik_llama")
    assert got["items"] == [], got["items"]
    notice = str(got.get("notice") or "")
    assert "ik_llama" in notice and "нет сборки" in notice, notice


def test_quant_rows_badge_by_engine_hint():
    """Строки квантов показывают движок группы (engine_hint), не общий llama.cpp."""
    js = (ROOT / "monitor" / "web" / "setup.js").read_text(encoding="utf-8")
    assert "if (g.engine_hint) return g.engine_hint;" in js, \
        "бейдж кванта не берёт движок группы из API"
    assert '"PrismML"' in js and '"llama.cpp upstream"' in js, "нет подписей движков"
    assert "У ik_llama.cpp нет официальных сборок" in js, "нет пояснения пустого фильтра"


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
    print("ENGINE FILTER TESTS OK")
