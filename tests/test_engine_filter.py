# tests/test_engine_filter.py
"""Фильтр моделей по движку: эвристика по тегам/квантам, точный только у Strata.

Запуск: python tests\\test_engine_filter.py
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "monitor"))
import slate_catalog as catalog  # noqa: E402


def _model(repo, tags, files, downloads=100):
    return {"id": repo, "author": repo.split("/")[0], "downloads": downloads, "likes": 1,
            "lastModified": "2026-12-01T00:00:00Z", "createdAt": "2026-11-01T00:00:00Z",
            "pipeline_tag": "text-generation", "gated": False, "private": False,
            "library_name": "gguf", "tags": tags,
            "siblings": [{"rfilename": f} for f in files]}


BONSAI = _model("PrismML-Eng/Ternary-Bonsai-2.5-27B-GGUF",
                ["gguf", "prismml", "llama.cpp", "text-generation"],
                ["Ternary-Bonsai-2.5-27B-PQ2_0.gguf", "README.md"])
GPTOSS = _model("ggml-org/gpt-oss-20b-GGUF", ["gguf", "llama.cpp", "text-generation"],
                ["gpt-oss-20b-Q4_K_M.gguf"])
STRATA_PACK = _model("Niko1221/Bonsai-Strata", ["strata", "text-generation"],
                     ["Bonsai-27B.strata", "Bonsai-27B-vision.strata"])


def _fake_get_json(items):
    def got(url, timeout=20):
        return list(items), {}
    return got


def _search(items, **kw):
    saved = catalog._get_json
    catalog._get_json = _fake_get_json(items)
    try:
        return catalog.search(q="", **kw)
    finally:
        catalog._get_json = saved


def test_ternary_bonsai_is_prismml_not_upstream():
    got = _search([BONSAI, GPTOSS], engine="llama")
    ids = [x["id"] for x in got["items"]]
    assert ids == ["PrismML-Eng/Ternary-Bonsai-2.5-27B-GGUF"], ids
    item = got["items"][0]
    assert item["engine_hint"] == "llama" and item["engine_basis"] == "metadata", item


def test_q4_gguf_goes_to_upstream_llama():
    got = _search([BONSAI, GPTOSS], engine="llama-upstream")
    assert [x["id"] for x in got["items"]] == ["ggml-org/gpt-oss-20b-GGUF"], got["items"]


def test_strata_is_exact_by_extension():
    hint = catalog.engine_hint({"tags": ["strata"], "siblings": [{"rfilename": "m.strata"}]})
    assert hint == ("strata", "exact"), hint
    got = _search([STRATA_PACK], engine="strata")
    assert got["items"] and got["items"][0]["engine_basis"] == "exact", got


def test_no_filter_keeps_everything_and_reports_engine():
    got = _search([BONSAI, GPTOSS, STRATA_PACK])
    assert len(got["items"]) == 3, got["items"]
    assert {x["id"]: x["engine_hint"] for x in got["items"]} == {
        "PrismML-Eng/Ternary-Bonsai-2.5-27B-GGUF": "llama",
        "ggml-org/gpt-oss-20b-GGUF": "llama-upstream",
        "Niko1221/Bonsai-Strata": "strata",
    }, got["items"]


def test_unknown_engine_is_rejected():
    try:
        _search([BONSAI], engine="vulkan")
    except ValueError as exc:
        assert "неизвестный движок" in str(exc), exc
    else:
        raise AssertionError("неизвестный движок принят молча")


def test_detail_marks_group_engine_by_quant():
    detail = {"id": "PrismML-Eng/Ternary-Bonsai-2.5-27B-GGUF",
              "author": "PrismML-Eng", "tags": ["gguf", "prismml"],
              "siblings": [{"rfilename": "Ternary-Bonsai-2.5-27B-PQ2_0.gguf"},
                           {"rfilename": "Ternary-Bonsai-2.5-27B-Q2_0.gguf"}],
              "gguf": {"architecture": "bonsai", "total": 1}, "downloads": 5}
    saved = catalog._get_json
    catalog._get_json = lambda url, timeout=20: (detail, {})
    try:
        row = catalog.detail("PrismML-Eng/Ternary-Bonsai-2.5-27B-GGUF")
    finally:
        catalog._get_json = saved
    hint = row["engine_hint"]
    assert hint == "llama", hint
    by_series = {g["series"]: g for g in row["groups"]}
    assert by_series["Ternary-Bonsai-2.5-27B-PQ2_0.gguf"]["engine_hint"] == "llama"
    assert by_series["Ternary-Bonsai-2.5-27B-Q2_0.gguf"]["engine_hint"] == "llama-upstream"


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
    print("ENGINE FILTER TESTS OK")
