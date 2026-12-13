from pathlib import Path
import sys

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
    assert catalog.downloadable_kind({"name": "mmproj-f16.gguf", "arch": ""}) == ""
    assert catalog.downloadable_kind({"name": "mmproj-f16.gguf", "siblings": [{"rfilename": "mmproj-f16.gguf"}]}) == ""
    assert catalog.downloadable_kind({"name": "tokenizer.gguf", "siblings": [{"rfilename": "tokenizer.gguf"}]}) == ""
    # non-aux gguf metadata remains downloadable as llama.cpp
    assert catalog.downloadable_kind({"name": "Model-Q4_K_M.gguf", "arch": "qwen35moe"}) == "llama.cpp"
    assert catalog.downloadable_kind({"siblings": [{"rfilename": "Model-Q4_K_M.gguf"}]}) == "llama.cpp"
    # strata stays strata
    assert catalog.downloadable_kind({"name": "x.strata"}) == "strata"
    assert catalog.downloadable_kind({"arch": "strata-ple"}) == "strata"


def test_downloadable_kind_preserves_positive_signals():
    assert catalog.downloadable_kind({"engine": "llama.cpp", "repo": "org/model"}) == "llama.cpp"
    assert catalog.downloadable_kind({"tags": ["gguf"], "repo": "org/model"}) == "llama.cpp"
    assert catalog.downloadable_kind({"tags": ["GGUF", "text-generation"], "id": "org/model"}) == "llama.cpp"
    # id fallback
    assert catalog.downloadable_kind({"id": "org/model-Q4_K_M.gguf"}) == "llama.cpp"
    # aux rejection still holds
    assert catalog.downloadable_kind({"name": "mmproj-f16.gguf", "tags": ["gguf"]}) == ""
    assert catalog.downloadable_kind({"siblings": [{"rfilename": "mmproj-f16.gguf"}], "tags": ["gguf"]}) == ""


def test_downloadable_kind_groups_and_runnable_fallback():
    assert catalog.downloadable_kind({"groups": [{"series": "m"}], "repo": "org/model"}) == "llama.cpp"
    assert catalog.downloadable_kind({"gguf_groups": [{"series": "m"}], "repo": "org/model"}) == "llama.cpp"
    assert catalog.downloadable_kind({"gguf_total": 123, "runnable": False, "repo": "org/model"}) == ""


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
    print("OK")
