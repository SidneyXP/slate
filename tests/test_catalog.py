from pathlib import Path
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "monitor"))
import slate_catalog as catalog


def test_engine_of_llama_gguf():
    assert catalog.engine_of(name="Model-Q4_K_M.gguf", arch="qwen35moe") == "llama.cpp"


def test_engine_of_strata_pack():
    assert catalog.engine_of(name="Qwen4-35B-A3B-Compact.strata", arch="") == "strata"
    assert catalog.engine_of(name="Qwen4-35B-A3B-PLE-Q4.gguf", arch="strata-ple") == "strata"


def test_aux_not_runnable():
    assert catalog.is_aux("mmproj-model-f16.gguf") is True
    assert catalog.is_runnable_local("C:/m/mmproj-model-f16.gguf") is False
    assert catalog.is_runnable_local("C:/m/model-Q4_K_M.gguf") is True


def test_aux_engine_of_is_unknown():
    assert catalog.engine_of(name="mmproj-model-f16.gguf") == "unknown"
    assert catalog.engine_of(name="tokenizer.gguf") == "unknown"
    assert catalog.engine_of(name="model-vocab.gguf") == "unknown"


def test_downloadable_kind_rejects_aux():
    assert catalog.downloadable_kind({"filename": "mmproj-model-f16.gguf"}) == ""
    assert catalog.downloadable_kind({"name": "mmproj-model-f16.gguf"}) == ""
    assert catalog.downloadable_kind({"path": "C:/m/mmproj-model-f16.gguf"}) == ""
    assert catalog.downloadable_kind({"rfilename": "tokenizer.gguf"}) == ""
    assert catalog.downloadable_kind({"filename": "model-vocab.gguf"}) == ""
    assert catalog.downloadable_kind({"filename": "model-projector.gguf"}) == ""


def test_downloadable_kind_accepts_real_gguf():
    assert catalog.downloadable_kind({"filename": "model-Q4_K_M.gguf"}) == "llama.cpp"
    assert catalog.downloadable_kind({"name": "model-Q4_K_M.gguf", "arch": "qwen35moe"}) == "llama.cpp"
    assert catalog.downloadable_kind({"tags": ["gguf"], "repo": "org/model"}) == "llama.cpp"


def test_downloadable_kind_rejects_aux_even_with_positive_signals():
    assert catalog.downloadable_kind({"filename": "mmproj-model-f16.gguf", "tags": ["gguf"], "arch": "qwen35moe"}) == ""
    assert catalog.downloadable_kind({"name": "tokenizer.gguf", "pipeline_tag": "text-generation"}) == ""
    assert catalog.downloadable_kind({"rfilename": "model-vocab.gguf", "groups": [{"series": "m"}]}) == ""


def test_downloadable_kind_group_fallback_still_works():
    assert catalog.downloadable_kind({"groups": [{"series": "m"}], "repo": "org/model"}) == "llama.cpp"
    assert catalog.downloadable_kind({"gguf_groups": [{"series": "m"}], "repo": "org/model"}) == "llama.cpp"
    assert catalog.downloadable_kind({"gguf_total": 123, "runnable": False, "repo": "org/model"}) == ""


def test_downloadable_kind_filters_noise():
    assert catalog.downloadable_kind({"name": "model-Q4_K_M.gguf", "arch": "llama"}) == "llama.cpp"
    assert catalog.downloadable_kind({"name": "mmproj-f16.gguf", "arch": ""}) == ""
    assert catalog.downloadable_kind({"name": "pack.strata", "arch": ""}) == "strata"


def test_is_downloadable_file():
    assert catalog.is_downloadable_file("model-Q4_K_M.gguf") is True
    assert catalog.is_downloadable_file("mmproj-model-f16.gguf") is False
    assert catalog.is_downloadable_file("tokenizer.gguf") is False
    assert catalog.is_downloadable_file("pack.strata") is True
    assert catalog.is_downloadable_file("README.md") is False
    assert catalog.is_downloadable_file("notes.txt") is False


def test_pick_downloadable_files_filters_aux():
    files = [
        {"name": "model-Q4_K_M.gguf", "size": 1},
        {"name": "mmproj-f16.gguf", "size": 2},
        {"name": "pack.strata", "size": 3},
        {"name": "README.md", "size": 4},
    ]
    got = catalog.pick_downloadable_files(files)
    assert [f["name"] for f in got] == ["model-Q4_K_M.gguf", "pack.strata"]


def test_filter_search_items_keeps_llama_and_strata():
    items = [
        {"id": "a/llama", "tags": ["gguf"], "pipeline": "text-generation"},
        {"id": "a/strata", "tags": ["strata"], "pipeline": "text-generation"},
        {"id": "a/noise", "tags": ["text-generation"], "pipeline": "text-generation"},
    ]
    got = catalog.filter_downloadable_search_items(items)
    ids = [x["id"] for x in got]
    assert ids == ["a/llama", "a/strata"]


def test_downloads_start_rejects_unsupported_file():
    d = tempfile.mkdtemp()
    dl = catalog.Downloads(d)
    try:
        dl.start("org/model", [{"name": "mmproj-f16.gguf", "size": 1}])
        assert False, "expected ValueError"
    except ValueError as e:
        msg = str(e)
        assert "не поддерживается" in msg.lower() or "gguf" in msg.lower() or "strata" in msg.lower()
    # nothing queued
    assert dl.list() == []


def test_downloads_start_rejects_non_model_file():
    d = tempfile.mkdtemp()
    dl = catalog.Downloads(d)
    try:
        dl.start("org/model", [{"name": "README.md", "size": 1}])
        assert False, "expected ValueError"
    except ValueError:
        pass
    assert dl.list() == []


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
    print("OK")
