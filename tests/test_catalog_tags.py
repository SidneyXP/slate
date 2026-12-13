"""Регрессии Task 5: классификация по ПОЛНОМУ списку тегов + нет дублей определений.

Баг: _row обрезал теги до 12, и тег gguf/strata на 13-й позиции терялся —
репозиторий исчезал из поиска, хотя HF вернул его через filter=gguf.
Дубли: scan_local/root_same/delete_model_files были определены дважды (артефакт merge).

Запуск: python tests\test_catalog_tags.py
"""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "monitor"))
import slate_catalog as catalog  # noqa: E402

# 12 «шумовых» тегов, как у популярных репозиториев HF
FILLERS = ["text-generation", "pytorch", "transformers", "safetensors", "en", "zh",
           "ru", "arxiv:1234.5678", "chat", "instruct", "quantized", "community"]
assert len(FILLERS) == 12


def _search_with_fake(items):
    old = catalog._get_json
    catalog._get_json = lambda url, timeout=20: (items, {})
    try:
        return catalog.search("popular")
    finally:
        catalog._get_json = old


def test_gguf_tag_at_position_13_survives_search_filter():
    res = _search_with_fake([{"id": "acme/Popular-GGUF", "tags": FILLERS + ["gguf"]}])
    assert [x["id"] for x in res["items"]] == ["acme/Popular-GGUF"], res
    assert res["items"][0]["downloadable_kind"] == "llama.cpp"


def test_strata_tag_at_position_13_survives_search_filter():
    res = _search_with_fake([{"id": "acme/Popular-Strata", "tags": FILLERS + ["strata"]}])
    assert [x["id"] for x in res["items"]] == ["acme/Popular-Strata"], res
    assert res["items"][0]["downloadable_kind"] == "strata"


def test_row_display_tags_still_truncated_to_12():
    row = catalog._row({"id": "acme/Popular-GGUF", "tags": FILLERS + ["gguf", "extra1", "extra2"]})
    assert len(row["tags"]) == 12, row["tags"]
    assert row["tags"] == FILLERS


def test_noise_repo_with_many_tags_still_filtered_out():
    res = _search_with_fake([{"id": "acme/Noise", "tags": FILLERS + ["onnx", "coreml"]}])
    assert res["items"] == [], res


def test_strata_beyond_12_wins_over_gguf_within_12():
    # порядок сигналов downloadable_kind не меняется: strata проверяется раньше gguf
    res = _search_with_fake([{"id": "acme/Mixed", "tags": ["gguf"] + FILLERS + ["strata"]}])
    assert [x["id"] for x in res["items"]] == ["acme/Mixed"], res
    assert res["items"][0]["downloadable_kind"] == "strata"


def test_filter_still_classifies_plain_items_without_precomputed_kind():
    items = [{"id": "a/llama", "tags": ["gguf"]}, {"id": "a/noise", "tags": ["text-generation"]}]
    got = catalog.filter_downloadable_search_items(items)
    assert [x["id"] for x in got] == ["a/llama"]
    assert got[0]["downloadable_kind"] == "llama.cpp"


def test_no_duplicate_definitions_in_catalog_source():
    src = (Path(__file__).resolve().parents[1] / "monitor" / "slate_catalog.py").read_text(encoding="utf-8")
    for fn in ("scan_local", "root_same", "delete_model_files"):
        assert src.count("def %s(" % fn) == 1, "дубликат определения: %s" % fn


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
    print("OK")
